"""Reproducible board-only native root-key hooks; never edit QcaBluetooth."""
import hashlib,json,shutil,struct,subprocess
from pathlib import Path

READ=0x10038b680
WRITE=0x10038b7f8
STATE=0x100be3f80

def install_root_keys(image):
    """Tail-hook the SHA-qualified native helpers with the same integer ABI.

    The original function entry signs LR before allocating its stack. Each
    fallback replays PACIBSP then resumes at entry+4; the callback tail branch
    sees the caller's unchanged LR/SP. All unknown types use that fallback.
    """
    import native_macos27 as native
    from native_ios27 import PACIBSP,branch,adrp,memory,cbnz
    if native.NATIVE_STATE!=STATE or native.NATIVE_STATE_BYTES!=128:
        raise ValueError('Native root-key callback storage ABI changed')
    entries={}
    for name,entry,slot,prologue in [('read',READ,80,0xd10143ff),('write',WRITE,88,0xa9bc5ff8)]:
        if image.here(entry,2)!=[PACIBSP,prologue]:
            raise ValueError('Native root-key helper prologue changed: '+name)
        fallback=image.emit('b5q_root_'+name+'_original',[PACIBSP,lambda pc,e=entry:branch(pc,e+4)])
        start=image.cursor
        shim=image.emit('b5q_root_'+name,[lambda pc:adrp(pc,16,STATE),
            memory(0xf9400000,16,16,(STATE&4095)+slot,8),
            lambda pc:cbnz(pc,16,start+16),lambda pc,f=fallback:branch(pc,f),
            0xd61f0a1f]) # BRAAZ x16: IA key, zero discriminator, tail call.
        image.put(entry,[branch(entry,shim)],[PACIBSP])
        entries[name]=fallback
    # Use new writable words only: no capability field/default is overwritten.
    segment=next(s for s in image.segments if s[0]=='__DATA')
    _,va,size,fileoff,filesize=segment
    if not va<=STATE+80<STATE+96<=va+size:
        raise ValueError('Native root-key callback slots are outside writable data')
    if STATE+80<va+filesize:
        if STATE+96>va+filesize or any(image.data[fileoff+STATE-va+80:fileoff+STATE-va+96]):
            raise ValueError('Native root-key callback slots are not zero-filled')
    image.b5q_root_trampolines=entries
    return image

def prepare_component(component,package,out):
    """Copy locked build inputs and substitute only the two exact build hooks."""
    component,package,out=map(Path,(component,package,out))
    revision=subprocess.check_output(['git','-C',str(component),'rev-parse','HEAD'],text=True).strip()
    if revision!='a47409377c4f150fa8a92e5c6199a1c9bb376e2b':
        raise ValueError('QcaBluetooth source pin changed')
    out.mkdir(parents=True,exist_ok=True)
    original={}
    for folder in ['tools','userland','include']:
        shutil.copytree(component/folder,out/folder,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
        for path in (component/folder).rglob('*'):
            if path.is_file() and '__pycache__'not in path.parts:
                original[str(path.relative_to(component))]=hashlib.sha256(path.read_bytes()).hexdigest()
    shutil.copyfile(Path(__file__),out/'tools/b5q_bt_persistence.py')
    path=out/'tools/native_macos27.py';text=path.read_text()
    begin=text.index('    def volatile_root_keys(self):');end=text.index('    def h4_shutdown(self):',begin)
    text=text[:begin]+'''    def volatile_root_keys(self):
        # Board adapter preserves the original root-key state machine.
        from b5q_bt_persistence import install_root_keys
        return install_root_keys(self)

'''+text[end:];path.write_text(text)
    path=out/'tools/build-type0.py';text=path.read_text()
    needle="(out/HEADER).write_text(layout_header())";assert text.count(needle)==1
    text=text.replace(needle,needle+'''
# Reconstruct the identical checked shims for the dylib's compile-time constants.
original_path=out/'bluetoothd.root-key-original.arm64e'
subprocess.run(['lipo',str(Path(__file__).resolve().parent/'b5q-original-bluetoothd'),
                '-thin','arm64e','-output',str(original_path)],check=True)
key_image=native.NativeImage(original_path).vendor_routing().volatile_root_keys()
tramps=key_image.b5q_root_trampolines
key_header=out/'b5q-root-key-layout.h'
key_header.write_text('#define B5Q_BT_STATE '+hex(native.NATIVE_STATE)+'ULL\\n'+
    '#define B5Q_BT_READ_TRAMP '+hex(tramps['read'])+'ULL\\n'+
    '#define B5Q_BT_WRITE_TRAMP '+hex(tramps['write'])+'ULL\\n')
original_path.unlink()
''')
    needle="+ [str(source),'-o',str(binary)]";assert text.count(needle)==1
    text=text.replace(needle,"+ ['-include',str(key_header),str(source),str(root/'userland/B5qBtRootKeys.c'),str(root/'userland/B5qBtBond.m'),'-framework','Foundation','-o',str(binary)]")
    path.write_text(text)
    path=out/'userland/Type0.c';text=path.read_text();needle='    state()->prepare = prepare;';assert text.count(needle)==1
    text=text.replace('#include <stdbool.h>','#include "B5qBtRootKeys.h"\n#include <stdbool.h>')
    text=text.replace(needle,needle+'\n    b5q_bt_root_install(slide);');path.write_text(text)
    for name in ['B5qBtRootKeys.h','B5qBtRootKeys.c','B5qBtBond.m']:shutil.copyfile(package/name,out/'userland'/name)
    (out/'b5q-source-inputs.json').write_text(json.dumps(dict(revision=revision,upstream_sha256=original,
        native_read=hex(READ),native_write=hex(WRITE),state=hex(STATE),callback_offsets=[80,88],
        key_path='/Library/Bluetooth/b5q-bt-root-keys.bin',ownership='root:wheel0600',
        device_bond_path='/Library/Bluetooth/b5q-bt-device-bonds.bin',
        device_bond_encoding='Opaque native CBNVRAMManager v5 serializer/parser; root-owned0600 atomic CRC envelope',
        upstream_modified=False,hardware_verified=False),indent=2)+'\n')
    return out
