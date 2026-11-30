"""Reproducible b5q-only display/presenter adaptation; physical GOP is unchanged."""
import hashlib,importlib.util,json,os,shutil,subprocess,tempfile
from pathlib import Path
_spec=importlib.util.spec_from_file_location('b5q_display_m2v',Path(__file__).with_name('b5q_m2v.py'))
_m2v=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_m2v)
configure_builder,runtime_patches,apply_runtime=(_m2v.configure_builder,_m2v.runtime_patches,_m2v.apply_runtime)
TRANSLATOR_COMMIT=_m2v.TRANSLATOR_COMMIT
DEVICE=Path(os.environ.get('UNIXNU_DEVICE',Path(__file__).resolve().parents[1])).resolve()
MESA_PATCHES=(
    'b5q-review25-turnip-import.patch',
    'b5q-review26-turnip-diagnostics.patch',
)

def apply_mesa(mesa,patches,revision,derived=()):
    """Accept only the pinned tree or an exact ordered patch prefix.

    The isolated index compares all tracked and nonignored source files and
    leaves the real index untouched. Verify the entire sequence before writes.
    """
    mesa=Path(mesa)
    if subprocess.check_output(['git','-C',str(mesa),'rev-parse','HEAD'],text=True).strip()!=revision:
        raise ValueError('Mesa source revision differs from its qualified pin')
    with tempfile.TemporaryDirectory(prefix='b5q-mesa-index-',dir=mesa.parent) as td:
        env=dict(os.environ,GIT_INDEX_FILE=str(Path(td)/'index'))
        def git(*args,output=False):
            result=subprocess.run(['git','-C',str(mesa),*map(str,args)],env=env,
                                  check=True,capture_output=True,text=True)
            return result.stdout.strip() if output else None
        git('read-tree','HEAD')
        states=[git('write-tree',output=True)]
        for patch in patches:
            git('apply','--cached',Path(patch).resolve())
            states.append(git('write-tree',output=True))
        git('read-tree','HEAD')
        git('add','-A','--','.',*[f':(exclude){n}' for n in derived])
        current=git('write-tree',output=True)
        if current not in states:
            raise ValueError(str(mesa)+' differs from exact qualified patch prefixes')
        for patch in patches[states.index(current):]:
            git('apply',Path(patch).resolve())
        git('add','-A','--','.',*[f':(exclude){n}' for n in derived])
        if git('write-tree',output=True)!=states[-1]:
            raise ValueError('Mesa result differs from the complete qualified source')

def prepare(tree):
    tree=Path(tree);rows=[]
    pins_path=tree/'scripts/data/adreno-compiler-inputs.json'
    if pins_path.is_file():
        pins=json.loads(pins_path.read_text())
        entries=['patches/mesa/'+name for name in MESA_PATCHES]
        current=[name for name in pins['patches'] if name in entries]
        if current!=entries[:len(current)]:
            raise ValueError('Mesa manifest has a missing or reordered board patch')
        for name in MESA_PATCHES:
            patch=DEVICE/'patches/tools'/name;target=tree/'patches/mesa'/name
            target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists() and target.read_bytes()!=patch.read_bytes():
                raise ValueError('Qualified Mesa patch changed in prepared tree: '+name)
            shutil.copyfile(patch,target)
            if 'patches/mesa/'+name not in pins['patches']:
                pins['patches'].append('patches/mesa/'+name)
            rows.append(dict(component='Mesa/Turnip',patch_sha256=hashlib.sha256(patch.read_bytes()).hexdigest(),rebuild_required=True))
        mesa=tree/'.cache/mesa-work'
        if (mesa/'.git').exists():
            apply_mesa(mesa,[tree/name for name in pins['patches']],pins['mesa']['commit'])
        if json.loads(pins_path.read_text())!=pins:
            pins_path.write_text(json.dumps(pins,indent=2)+'\n')
    components = [
        ('GopFramebuffer', 'b5q-samsung-panel-gop.patch'),
        ('AdrenoMetal', 'b5q-samsung-panel-metal.patch'),
        ('GopFramebuffer', 'b5q-review25-3-5-gop-profile.patch'),
        ('GopFramebuffer', 'b5q-display-identity.patch'),
    ]
    # Later board patches may overlap earlier context. Validate the complete
    # ordered prefix using an isolated index, rather than reversing each
    # individual patch against a tree that already contains its successors.
    for component in dict.fromkeys(c for c,n in components):
        path=tree/'drivers'/component
        revision=subprocess.check_output(['git','-C',str(path),'rev-parse','HEAD'],text=True).strip()
        derived=[]
        if component=='AdrenoMetal':
            for n in MESA_PATCHES:
                relative='bridge/'+n+'.input.patch';p=path/relative
                if p.exists() and p.read_bytes()!=(DEVICE/'patches/tools'/n).read_bytes():
                    raise ValueError('Derived Metal input differs: '+relative)
                derived.append(relative)
        apply_mesa(path,[DEVICE/'patches/tools'/n for c,n in components if c==component],revision,derived)
    for component, name in components:
        patch = DEVICE / 'patches/tools' / name
        rows.append(dict(component=component, board_scope='Samsung panel rotation and color metadata only',
                         patch_sha256=hashlib.sha256(patch.read_bytes()).hexdigest()))
    # Pair board KMD diagnostic/error-path fixes with the addon cache identity.
    for name in MESA_PATCHES:
        shutil.copyfile(DEVICE / 'patches/tools' / name,
                        tree / 'drivers/AdrenoMetal/bridge' / (name + '.input.patch'))
    builder = tree / 'scripts/build-adreno-metal-bridge.py'
    if builder.is_file():
        configure_builder(builder)  # verify upstream order, leave its source unchanged
    if (tree / 'scripts/build-boot-runtime.py').is_file():
        patch = DEVICE / 'patches/tools/b5q-review22-runtime-policy.patch'
        if subprocess.run(['git', '-C', str(tree), 'apply', '--reverse', '--check', str(patch)], capture_output=True).returncode:
            subprocess.run(['git', '-C', str(tree), 'apply', '--check', str(patch)], check=True)
            subprocess.run(['git', '-C', str(tree), 'apply', str(patch)], check=True)
        rows.append(dict(component='runtime-policy', patch_sha256=hashlib.sha256(patch.read_bytes()).hexdigest()))
    return rows

def runtime_source_id(tree):
    """Same build ID as the pinned Metal builder; never accept an old addon."""
    root=Path(tree)/'drivers/AdrenoMetal';digest=hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if (path.is_file() and '.git' not in path.parts and
            path.relative_to(root).parts[0]!='tools' and
            path.suffix in ('.h','.mm','.cpp','.rs','.patch','.ll')):
            digest.update(str(path.relative_to(root)).encode());digest.update(path.read_bytes())
    return digest.hexdigest()

def prepare_runtime(tree,source,destination):
    """Local checks use a new pinned copy and the production registered patch."""
    source,destination=Path(source),Path(destination)
    patches=runtime_patches(tree)
    # A new patch must never be layered over a previous round's modified copy.
    # Keep source identities separate while retaining the shared Cargo cache.
    identity=hashlib.sha256()
    for patch in patches:
        identity.update(patch.name.encode());identity.update(patch.read_bytes())
    destination=destination.with_name(destination.name+'-'+identity.hexdigest()[:16])
    revision=subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
    if revision!=TRANSLATOR_COMMIT:
        raise ValueError('Metal runtime source pin changed')
    if not destination.exists():
        subprocess.run(['git','clone','--quiet','--shared',str(source),str(destination)],check=True)
    apply_runtime(destination,patches)
    return destination

def runtime_reusable(tree,addon):
    """Read the source stamp sealed inside the existing owner addon."""
    import importlib.util
    spec=importlib.util.spec_from_file_location('b5q_addon_identity',Path(tree)/'scripts/addon-add-dir.py')
    codec=importlib.util.module_from_spec(spec);spec.loader.exec_module(codec)
    rows=codec.read(Path(addon))
    stamps=[json.loads(data) for name,mode,data in rows
            if name.endswith('/NativeAdrenoMetal.bundle/Contents/Resources/gpu-build.json')]
    return len(stamps)==1 and stamps[0].get('target')=='macos27' and stamps[0].get('metal_source_sha256')==runtime_source_id(tree)
