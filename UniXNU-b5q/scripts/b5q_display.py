"""Reproducible b5q-only display/presenter adaptation; physical GOP is unchanged."""
import hashlib,importlib.util,json,os,shutil,subprocess,tempfile
from pathlib import Path
_spec=importlib.util.spec_from_file_location('b5q_display_m2v',Path(__file__).with_name('b5q_m2v.py'))
_m2v=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_m2v)
configure_builder,runtime_patches,apply_runtime=(_m2v.configure_builder,_m2v.runtime_patches,_m2v.apply_runtime)
TRANSLATOR_COMMIT=_m2v.TRANSLATOR_COMMIT
OVERLAY_PATCHES=(
    'b5q-sdr-metal-formats.patch',
    'b5q-upstream-metal-main.patch',
    'b5q-ycbcr-observation.patch',
    'b5q-async-scanout.patch',
    'b5q-upstream-memory-pressure.patch',
    'b5q-metal-failure-diagnostics.patch',
)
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

import struct,sys,argparse,re
from b5q_codesign import inspect_code_directories


def sha(path):
    with Path(path).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def validate_overlay(tree, overlay):
    overlay = Path(overlay)
    report = json.loads((overlay/'overlay.json').read_text())
    if not report['passed'] or report['baseline_metal_source_sha256'] != runtime_source_id(tree):
        raise ValueError('Overlay baseline source identity differs')
    for name, row in report['files'].items():
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or path.parts[0] != 'NativeAdrenoMetal.bundle':
            raise ValueError('Invalid overlay member path')
        if sha(overlay/path) != row['sha256'] or (overlay/path).stat().st_size != row['bytes']:
            raise ValueError('Overlay file identity differs: '+name)
    bundle = overlay/'NativeAdrenoMetal.bundle'
    actual = {str(f.relative_to(overlay)) for f in bundle.rglob('*') if f.is_file()}
    if actual != set(report['files']) or any(f.is_symlink() for f in bundle.rglob('*')):
        raise ValueError('Unrecorded overlay member or symlink')
    exe = bundle/'Contents/MacOS/NativeAdrenoMetal'
    raw = exe.read_bytes()
    magic,cpu,subtype = struct.unpack_from('<III',raw)
    if (magic,cpu,subtype&0xffffff) != (0xfeedfacf,0x100000c,2):
        raise ValueError('Overlay is not arm64e')
    dirs = inspect_code_directories(raw)
    if any(raw[d['offset']+39] != 12 for d in dirs):
        raise ValueError('Overlay signature page size differs from 4 KiB')
    hashes = sorted({d['cdhash'] for d in dirs})
    if not dirs or not all(d['page_hashes_valid'] for d in dirs) or hashes != report['cdhashes']:
        raise ValueError('Overlay signature identity differs')
    libraries=report.get('library_cdhashes',[])
    if libraries or report.get('Turnip_unchanged') is False:
        library=bundle/'Contents/MacOS/libvulkan_freedreno.dylib'
        raw=library.read_bytes();ldirs=inspect_code_directories(raw)
        if (struct.unpack_from('<III',raw)[0:2]!=(0xfeedfacf,0x100000c) or
                struct.unpack_from('<I',raw,8)[0]&0xffffff!=2 or
                len(ldirs)!=1 or any(raw[d['offset']+39]!=12 or not d['page_hashes_valid'] for d in ldirs) or
                sorted({d['cdhash'] for d in ldirs})!=libraries):
            raise ValueError('Paired Turnip signature identity differs')
    return report


def pair_overlay_trust(core, tree, overlay, trust, keep_prior_plugin_cdhash=()):
    """Trust the current two-file bundle and at most one previous bundle.

    The prior argument accepts a string or list/tuple of 40-digit hex strings.
    A reserved UUID identifies our replaceable v1 module across generations;
    every other module stays byte-identical. Legacy unmarked overlays require
    a fresh verified runtime baseline: ownership is never inferred from hashes.
    ``core`` remains part of the existing caller API.
    """
    report = validate_overlay(tree, overlay)
    plugin=report['cdhashes'];libraries=report.get('library_cdhashes',[])
    if len(plugin)!=1 or len(libraries)>1:
        raise ValueError('Expected one current plugin/Turnip pair')
    paired=pair_code_trust(trust,plugin+libraries,keep_prior_plugin_cdhash,
        'org.unixnu.b5q.NativeAdrenoMetal.overlay.v1',2,2)
    return dict(report, appended_cdhashes=paired['appended_cdhashes'],
        overlay_cdhashes=paired['trusted_cdhashes'],
        kept_prior_plugin_cdhashes=paired['kept_prior_cdhashes'],
        overlay_trust_module_uuid=paired['trust_module_uuid'],
        original_trust_modules_unchanged=True)


def pair_code_trust(trust, current, prior, owner, max_current, max_prior):
    """Replace only the named board module; retain current and one transition."""
    import uuid,re,struct
    def normalized(values, label):
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, (list, tuple)):
            raise ValueError(label+' must be a CDHash string or list/tuple')
        result = set()
        for value in values:
            if not isinstance(value, str) or not re.fullmatch(r'[0-9a-fA-F]{40}', value.strip()):
                raise ValueError(label+' must contain 20-byte hexadecimal CDHashes')
            result.add(bytes.fromhex(value.strip()).hex())
        return result
    current = normalized(current, 'Current code')
    prior = normalized(prior, 'Prior code')
    if not 1 <= len(current) <= max_current or len(prior) > max_prior:
        raise ValueError('Expected current code and at most one prior generation')
    prior -= current
    wanted = current | prior
    device = Path(__file__).resolve().parents[1]
    path = device/'scripts/pair-b5q-seed-trust.py'
    spec = importlib.util.spec_from_file_location('b5q_overlay_trust', path)
    codec = importlib.util.module_from_spec(spec); spec.loader.exec_module(codec)
    trust = Path(trust)
    before, known = codec.modules(trust.read_bytes())
    ident = uuid.uuid5(uuid.NAMESPACE_URL, owner)
    owned = [i for i, module in enumerate(before) if module[4:20] == ident.bytes]
    if len(owned) > 1:
        raise ValueError('Multiple managed overlay trust modules')
    def module_hashes(module):
        stride = {0: 20, 1: 22, 2: 24}[struct.unpack_from('<I', module)[0]]
        return {module[at:at+20].hex() for at in range(24, len(module), stride)}
    def managed_module(hashes):
        return struct.pack('<I16sI', 2, ident.bytes, len(hashes)) + b''.join(
            bytes.fromhex(h) + bytes([2, 0, 0, 0]) for h in sorted(hashes))
    if owned:
        old = before[owned[0]]
        old_hashes = module_hashes(old)
        if not 1 <= len(old_hashes) <= max_current+max_prior or old != managed_module(old_hashes):
            raise ValueError('Invalid managed overlay trust module')
    base = [module for i, module in enumerate(before) if i not in owned]
    after = list(before)
    if owned:
        after[owned[0]] = managed_module(wanted)
    else:
        after.append(managed_module(wanted))
    if after != before:
        cursor, offsets = 4 + 4 * len(after), []
        for module in after:
            offsets.append(cursor)
            cursor += len(module)
        data = struct.pack(f'<{len(after)+1}I', len(after), *offsets) + b''.join(after)
        checked, actual = codec.modules(data)
        base_known = set().union(*(module_hashes(module) for module in base))
        if ([module for module in checked if module[4:20] != ident.bytes] != base or
                actual != base_known | wanted):
            raise ValueError('Original trust modules changed')
        with tempfile.TemporaryDirectory(prefix='b5q-overlay-trust-', dir=trust.parent) as td:
            augmented = Path(td)/trust.name
            augmented.write_bytes(data)
            augmented.chmod(trust.stat().st_mode & 0o777)
            os.replace(augmented, trust)
    return dict(appended_cdhashes=sorted(wanted-known), trusted_cdhashes=sorted(wanted),
                kept_prior_cdhashes=sorted(prior), trust_module_uuid=str(ident),
                original_trust_modules_unchanged=True)


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace('-', '_'), path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def overlay_frontend(tree, temporary, patch):
    """Apply the frontend patch at an independent Git root, never a parent repo."""
    tree, temporary = map(Path, (tree, temporary))
    patches=list(patch)if isinstance(patch,(list,tuple))else[patch]
    component = temporary/'drivers/AdrenoMetal'
    source=tree/'drivers/AdrenoMetal'
    root=subprocess.check_output(['git','-C',str(source),'rev-parse','--show-toplevel'],text=True).strip()
    if Path(root).resolve()==source.resolve():
        component.parent.mkdir(parents=True,exist_ok=True)
        subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(source),str(component)],check=True)
        shutil.copytree(source,component,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.git'))
    else:
        shutil.copytree(source,component,ignore=shutil.ignore_patterns('.git'))
        subprocess.run(['git','init','--quiet',str(component)],check=True)
    for item in patches:
        for flags in (['--check'], []):
            subprocess.run(['git','-C',str(component),'apply',*flags,str(Path(item).resolve())],check=True)
    identity = runtime_source_id(temporary)
    if identity == runtime_source_id(tree):
        raise ValueError('Frontend patch did not change the isolated source')
    return component, identity


def overlay_sources(tree):
    """Stage exact upstream inputs even when CI reuses an addon without GPU caches."""
    tree=Path(tree)
    upstream=load(tree/'scripts/build-boot-runtime.py')
    gpu=json.loads((tree/'scripts/data/gpu-metal-vulkan-inputs.json').read_text())
    pins=json.loads((tree/'scripts/data/adreno-compiler-inputs.json').read_text())
    translator=tree/'.cache/gpu-reference/metal2vulkan'
    upstream.checkout(translator,gpu['translator'])
    upstream.checkout(tree/'.cache/mesa-work',pins['mesa'])
    venv=tree/'.cache/mesa-venv'
    if not (venv/'bin/python').is_file():
        subprocess.run([sys.executable,'-m','venv',str(venv)],check=True)
        subprocess.run([str(venv/'bin/python'),'-m','pip','install','-r',
                        str(tree/'scripts/requirements-adreno-compiler.txt')],check=True)
    return translator


def build_overlay():
    p = argparse.ArgumentParser(description="Relink the qualified Metal frontend overlay")
    p.add_argument('--tree', type=Path, required=True)
    p.add_argument('--addon', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args(); tree, out = a.tree.resolve(), a.out.resolve()
    device = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(device/'scripts'))
    from b5q_codesign import inspect_code_directories
    # A kernel reuse must run the same board source preparation as a fresh
    # kernel build before comparing the existing addon identity.
    prepare(tree)
    if not runtime_reusable(tree, a.addon):
        raise ValueError('Installed addon does not match the baseline Metal source')
    if out.exists():
        raise ValueError('Use a new overlay output directory')
    translator_base=overlay_sources(tree)
    out.mkdir(parents=True)
    codec = load(tree/'scripts/addon-add-dir.py')
    bundle = out/'NativeAdrenoMetal.bundle'
    prefix = 'NativeAdrenoMetal.bundle/'
    for name, mode, data in codec.read(a.addon):
        if prefix not in name:
            continue
        rel = Path(name.split(prefix, 1)[1])
        if rel.is_absolute() or '..' in rel.parts:
            raise ValueError('Invalid addon member')
        target = bundle/rel; target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data); target.chmod(mode & 0o777)
    resources = bundle/'Contents/Resources'
    old = json.loads((resources/'gpu-build.json').read_text())
    code = bundle/'Contents/MacOS'; turnip = code/'libvulkan_freedreno.dylib'
    turnip_hash = sha(turnip)
    def run(*args, **kw):
        return subprocess.run(list(map(str, args)), check=True, **kw)
    sdk = subprocess.check_output(['xcrun','--sdk','macosx','--show-sdk-path'], text=True).strip()
    baseline = runtime_source_id(tree)
    with tempfile.TemporaryDirectory(prefix='b5q-metal-overlay-', dir=out) as td:
        temp = Path(td)
        # Build the observed bridge through the official builder in an isolated
        # tree. Share the Cargo cache, qualify the runtime and rebuild Turnip.
        component,new_id=overlay_frontend(tree,temp,[device/'patches/tools'/name for name in OVERLAY_PATCHES])
        shutil.copytree(tree/'scripts',temp/'scripts')
        # Keep the installed baseline cache intact: this overlay adds the
        # official worker-start ABI and rebuilds only its paired userspace.
        cache=temp/'.cache';cache.mkdir()
        for source in (tree/'.cache').iterdir():
            if source.name=='mesa-work':continue
            (cache/source.name).symlink_to(source.resolve(),target_is_directory=source.is_dir())
        mesa=cache/'mesa-work';original=tree/'.cache/mesa-work'
        revision=subprocess.check_output(['git','-C',str(original),'rev-parse','HEAD'],text=True).strip()
        run('git','clone','--quiet','--shared','--no-checkout',original,mesa)
        run('git','-C',mesa,'checkout','--quiet','--detach',revision)
        pins_path=temp/'scripts/data/adreno-compiler-inputs.json'
        pins=json.loads(pins_path.read_text())
        (temp/'patches/mesa').mkdir(parents=True)
        for name in pins['patches']:
            shutil.copyfile(tree/name,temp/name)
        qos='patches/mesa/turnip-darwin-fence-watcher-qos.patch'
        shutil.copyfile(device/'patches/tools/turnip-darwin-fence-watcher-qos.patch',temp/qos)
        pins['patches'].append(qos);pins_path.write_text(json.dumps(pins,indent=2)+'\n')
        apply_mesa(mesa,[temp/name for name in pins['patches']],revision)
        (temp/'drivers/Adreno740').symlink_to(tree/'drivers/Adreno740',target_is_directory=True)
        (temp/'kits').symlink_to(tree/'kits',target_is_directory=True)
        (temp/'build').mkdir()
        (temp/'build/m2v-target').symlink_to(tree/'build/m2v-target',target_is_directory=True)
        builder=temp/'scripts/build-adreno-metal-bridge.py'
        text=builder.read_text();anchor="    '0014-runtime-m65-compact-descriptor-pool-and-slabs.patch',"
        if text.count(anchor)!=1:raise ValueError('Cannot identify the qualified runtime patch prefix')
        text=text.replace(anchor,anchor+"\n    '0096-consumer-worker-start.patch',")
        builder.write_text(text)
        from b5q_m2v import qualified_source
        translator=qualified_source(translator_base,
            [*runtime_patches(tree),component/'bridge/patches/0096-consumer-worker-start.patch'])
        run(sys.executable,builder,'--target','macos27','--source',translator,'--reuse-current')
        # Official UniXNU#346 QoS inheritance needs the matching Turnip
        # dylib; never pair a new frontend with a stale cache identity.
        run(sys.executable,temp/'scripts/build-turnip-darwin.py','--target','macos27')
        new_turnip=temp/'build/mesa-tu-macos27/src/freedreno/vulkan/libvulkan_freedreno.dylib'
        shutil.copyfile(new_turnip,turnip)
        run('codesign','--force','--sign','-','--pagesize','4096',
            '--identifier','org.blu-sharky.NativeAdrenoMetal.Turnip',turnip)
        run('codesign','--verify','--strict',turnip)
        library_dirs=inspect_code_directories(turnip.read_bytes())
        if len(library_dirs)!=1 or not all(d['page_hashes_valid'] for d in library_dirs):
            raise ValueError('Paired Turnip signature failed')
        turnip_hash=sha(turnip)
        bridge=temp/'build/adreno-metal-bridge/macos27/libadreno_metal_bridge.a'
        bridge_record=json.loads(bridge.with_suffix('.a.json').read_text());identity=bridge_record['identity']
        if identity['component']!=old['bridge_component'] or identity['translator']!=TRANSLATOR_COMMIT:
            raise ValueError('Overlay changed the kernel-facing baseline or translator pin')
        expected_runtime=hashlib.sha256((TRANSLATOR_COMMIT+'\n'+identity['source_tree']).encode()).hexdigest()[:32]
        if identity['runtime']!=expected_runtime:raise ValueError('Invalid paired runtime identity')
        bridge_hash=sha(bridge)
        shutil.copyfile(bridge.with_suffix('.a.json'),out/'bridge-build.json')
        base = ['xcrun','clang','-target','arm64e-apple-macos27.0','-isysroot',sdk,
                '-O2','-g','-Wall','-Wextra','-Werror','-fstack-protector-strong',
                '-DNATIVE_METAL_BUILD_ID="'+new_id+'"']
        vk = tree/'.cache/mesa-work/include'
        objcopy = shutil.which('llvm-objcopy') or '/opt/homebrew/opt/llvm/bin/llvm-objcopy'
        renamed = temp/'libadreno_metal_bridge_pac.a'
        renames = {'_pthread_create':'_nmb_pac_pthread_create','__tlv_atexit':'_nmb_pac_tlv_atexit',
                   '_atexit':'_nmb_pac_atexit','___cxa_atexit':'_nmb_pac_cxa_atexit',
                   '__dyld_register_func_for_add_image':'_nmb_pac_dyld_register_func_for_add_image',
                   '__Unwind_Backtrace':'_nmb_pac_Unwind_Backtrace','_dlsym':'_nmb_pac_dlsym'}
        run(objcopy,*['--redefine-sym='+k+'='+v for k,v in renames.items()],bridge,renamed)
        boundary = temp/'RustPacBoundary.o'; pm4 = temp/'AdrenoPM4.o'
        run(*base,'-std=c11','-I',vk,'-c',component/'bridge/RustPacBoundary.c','-o',boundary)
        run(*base,'-std=c11','-c',tree/'kits/AdrenoPM4/AdrenoPM4.c','-o',pm4)
        run(sys.executable,tree/'scripts/gen-turnip-smoke-shaders.py')
        (tree/'build/turnip-smoke/TurnipReplay.h').unlink(missing_ok=True)
        exe = code/'NativeAdrenoMetal'; linkmap = out/'NativeAdrenoMetal.map'
        run(*['xcrun','clang++',*base[2:]],'-std=c++17','-fobjc-arc','-Wno-deprecated-declarations','-bundle',
            '-I',tree/'drivers/Adreno740','-I',tree/'kits/AdrenoPM4','-I',vk,'-I',tree/'build/turnip-smoke',
            '-x','objective-c++',component/'NativeAdrenoMetalPlugin.mm',component/'NativeBridgeMetalFrontend.mm',
            '-x','none',pm4,renamed,boundary,'-Wl,-map,'+str(linkmap),'-Wl,-dead_strip',
            '-lobjc','-framework','Foundation','-framework','Metal','-framework','IOSurface',
            '-F',sdk+'/System/Library/PrivateFrameworks','-framework','IOGPU','-framework','IOKit','-o',exe)
        if b'native-metal: SDR layer format' not in exe.read_bytes():
            raise ValueError('Linked frontend lacks the SDR format fallback')
        if b'YCobj c='not in exe.read_bytes() or b'SIrefs r1='not in exe.read_bytes():
            raise ValueError('Linked frontend lacks the observation counters')
        run(sys.executable,tree/'scripts/rust-pac-rewrite.py',exe,linkmap,renamed.name)
        run('strip','-x',exe)
        # Match the upstream builder: debug symbols are build evidence, not
        # executable members of the signed GPUBundle.
        symbols=code/'NativeAdrenoMetal.dSYM'
        if symbols.exists():
            shutil.move(symbols,out/'NativeAdrenoMetal.dSYM')
        assert runtime_source_id(tree) == baseline
        uuid_text=subprocess.check_output(['xcrun','dwarfdump','--uuid',str(turnip)],text=True)
        turnip_uuid=re.search(r'UUID:\s+([0-9a-fA-F-]{36})',uuid_text)
        if not turnip_uuid:raise ValueError('Paired Turnip has no Mach-O UUID')
        old.update(metal_source_sha256=new_id, baseline_metal_source_sha256=baseline,
            upstream_metal_commit='bfb49d4e7230e03898a51dea0d51c2ba79e69645',
            upstream_unixnu_commit='137740473de6ce9026484f69eb3c5d1703cf77ee',
            turnip=json.loads((temp/'build/mesa-tu-macos27/builtin-build-profile.json').read_text()),
            runtime=identity['runtime'],turnip_uuid=turnip_uuid[1].replace('-','').lower(),
            cache_build=identity['runtime']+'-'+turnip_uuid[1].replace('-','').lower())
        (resources/'gpu-build.json').write_text(json.dumps(old,indent=2)+'\n')
        run('codesign','--force','--sign','-','--pagesize','4096','--identifier','org.blu-sharky.NativeAdrenoMetal',bundle)
        run('codesign','--verify','--strict',bundle)
        detail = subprocess.run(['codesign','--display','--verbose=4',str(bundle)],capture_output=True,text=True,check=True).stderr
        assert re.search(r'^Page size=4096$',detail,re.M)
        dirs = inspect_code_directories(exe.read_bytes())
        assert dirs and all(d['page_hashes_valid'] for d in dirs)
        assert sha(turnip) == turnip_hash
    files = {str(f.relative_to(out)):dict(sha256=sha(f),bytes=f.stat().st_size)
             for f in sorted(bundle.rglob('*')) if f.is_file()}
    (out/'overlay.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,
        target='/Library/GPUBundles/NativeAdrenoMetal.bundle',files=files,
        cdhashes=sorted({d['cdhash'] for d in dirs}),CodeDirectories=dirs,
        library_cdhashes=sorted({d['cdhash'] for d in library_dirs}),
        baseline_metal_source_sha256=baseline,metal_source_sha256=new_id,
        bridge_sha256=bridge_hash,runtime=identity['runtime'],
        Turnip_unchanged=False,turnip_sha256=turnip_hash,
        upstream_metal_commit='bfb49d4e7230e03898a51dea0d51c2ba79e69645',
        upstream_unixnu_commit='137740473de6ce9026484f69eb3c5d1703cf77ee'),indent=2)+'\n')
    print('PASS signed paired Metal/runtime/Turnip overlay; kernel ABI and base addon unchanged')


if __name__ == "__main__":
    build_overlay()
