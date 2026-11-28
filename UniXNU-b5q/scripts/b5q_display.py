"""Reproducible b5q-only display/presenter adaptation; physical GOP is unchanged."""
import hashlib,json,os,shutil,subprocess,tempfile
from pathlib import Path
DEVICE=Path(os.environ.get('UNIXNU_DEVICE',Path(__file__).resolve().parents[1])).resolve()
def prepare(tree):
    tree=Path(tree);rows=[]
    # Register the board-only KMD fix in the official Mesa identity, before
    # runtime reuse is evaluated. Existing source caches receive only this
    # recorded incremental patch; no reset/recheckout or upstream edits.
    pins_path=tree/'scripts/data/adreno-compiler-inputs.json'
    if pins_path.is_file():
        patch=DEVICE/'patches/tools/b5q-review25-turnip-import.patch'
        target=tree/'patches/mesa/b5q-review25-turnip-import.patch'
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists() and target.read_bytes()!=patch.read_bytes():
            raise ValueError('Review25 Mesa patch changed in prepared tree; use a new source-qualified tree')
        shutil.copyfile(patch,target)
        pins=json.loads(pins_path.read_text());entry='patches/mesa/'+target.name
        if entry not in pins['patches']:
            pins['patches'].append(entry);pins_path.write_text(json.dumps(pins,indent=2)+'\n')
        mesa=tree/'.cache/mesa-work'
        if (mesa/'.git').exists():
            reverse=subprocess.run(['git','apply','--reverse','--check',str(target.resolve())],cwd=mesa,capture_output=True)
            if reverse.returncode:
                subprocess.run(['git','apply','--check',str(target.resolve())],cwd=mesa,check=True)
                subprocess.run(['git','apply',str(target.resolve())],cwd=mesa,check=True)
        rows.append(dict(component='Mesa/Turnip',patch_sha256=hashlib.sha256(patch.read_bytes()).hexdigest(),rebuild_required=True))
    components=[('GopFramebuffer',['b5q-review18-gop.patch','b5q-review25-gop-srgb.patch']),('AdrenoMetal',[
        'b5q-review18-presenter.patch','b5q-review21-metal-family-cache.patch',
        'b5q-review22-metal-memory.patch','b5q-review23-metal-diagnostics.patch',
        'b5q-review24-metal-memory-slim.patch','b5q-review25-metal-capabilities.patch'])]
    for component,names in components:
        path=tree/'drivers'/component;patches=[DEVICE/'patches/tools'/n for n in names]
        # A later patch can change an earlier patch's reverse-check context.
        # Qualify the complete prefix in a disposable copy, reversing newest
        # first. Never infer "already applied" from an independent early hunk.
        files=set()
        for patch in patches:
            for line in patch.read_text().splitlines():
                if line.startswith(('--- a/','+++ b/')):
                    files.add(line[6:].split('\t')[0])
        prefix=None
        for count in range(len(patches),-1,-1):
            with tempfile.TemporaryDirectory(prefix='b5q-display-state-',dir=tree.parent) as td:
                scratch=Path(td);subprocess.run(['git','init','--quiet',scratch],check=True)
                for name in files:
                    source=path/name
                    if source.is_file():
                        target=scratch/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
                for patch in reversed(patches[:count]):
                    if subprocess.run(['git','apply','--reverse',str(patch)],cwd=scratch,capture_output=True).returncode:
                        break
                else:
                    # Preflight the whole sequence before mutating build input.
                    for patch in patches:
                        subprocess.run(['git','apply',str(patch)],cwd=scratch,check=True,capture_output=True)
                    prefix=count;break
        if prefix is None:raise ValueError('Unrecognized display patch state: '+component)
        for patch in patches[prefix:]:
            subprocess.run(['git','apply',str(patch)],cwd=path,check=True)
        rows.extend(dict(component=component,patch_sha256=hashlib.sha256(p.read_bytes()).hexdigest())for p in patches)
    # The upstream Metal addon stamp hashes *.patch under its component.
    # Bind the separately built Turnip KMD into that identity too, so --reuse
    # cannot retain an addon containing an older Vulkan library.
    shutil.copyfile(DEVICE/'patches/tools/b5q-review25-turnip-import.patch',
                    tree/'drivers/AdrenoMetal/bridge/b5q-turnip-import-input.patch')
    # The runtime patch is part of the Metal component identity; also wire the
    # official builder's exact patch-state verification when its script exists.
    builder=tree/'scripts/build-adreno-metal-bridge.py'
    if builder.is_file():
        text=builder.read_text()
        needle="PATCHES = [ROOT / 'drivers/AdrenoMetal/bridge/patches' / name for name in [\n"
        entry="    'b5q-process-memory-policy.patch',\n"
        if entry not in text:
            if text.count(needle)!=1:raise ValueError('Metal bridge PATCHES ABI changed')
            builder.write_text(text.replace(needle,needle+entry))
    # Partial component fixtures omit the official runtime builder. Production
    # trees apply this board policy hook before the payload is sealed.
    if (tree/'scripts/build-boot-runtime.py').is_file():
        patch=DEVICE/'patches/tools/b5q-review22-runtime-policy.patch'
        reverse=subprocess.run(['git','apply','--reverse','--check',str(patch)],cwd=tree,capture_output=True)
        if reverse.returncode:
            subprocess.run(['git','apply','--check',str(patch)],cwd=tree,check=True)
            subprocess.run(['git','apply',str(patch)],cwd=tree,check=True)
        rows.append(dict(component='runtime-policy',patch_sha256=hashlib.sha256(patch.read_bytes()).hexdigest()))
    return rows

def runtime_source_id(tree):
    """Same build ID as the pinned Metal builder; never accept an old addon."""
    root=Path(tree)/'drivers/AdrenoMetal';digest=hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if (path.is_file() and '.git' not in path.parts and
            path.relative_to(root).parts[0]!='tools' and
            path.suffix in ('.h','.mm','.cpp','.rs','.patch')):
            digest.update(str(path.relative_to(root)).encode());digest.update(path.read_bytes())
    return digest.hexdigest()

def prepare_runtime(tree,source,destination):
    """Local checks use a new pinned copy and the production registered patch."""
    source,destination=Path(source),Path(destination)
    patch=Path(tree)/'drivers/AdrenoMetal/bridge/patches/b5q-process-memory-policy.patch'
    # A new patch must never be layered over a previous round's modified copy.
    # Keep source identities separate while retaining the shared Cargo cache.
    destination=destination.with_name(destination.name+'-'+hashlib.sha256(patch.read_bytes()).hexdigest()[:16])
    revision=subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
    if revision!='87a869f7fc4b73265d4812c40d8cccb6a83c7b17':
        raise ValueError('Metal runtime source pin changed')
    if not destination.exists():
        subprocess.run(['git','clone','--quiet','--shared',str(source),str(destination)],check=True)
    reverse=subprocess.run(['git','-C',str(destination),'apply','--reverse','--check',str(patch.resolve())],capture_output=True)
    if reverse.returncode:
        subprocess.run(['git','-C',str(destination),'apply','--check',str(patch.resolve())],check=True)
        subprocess.run(['git','-C',str(destination),'apply',str(patch.resolve())],check=True)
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
