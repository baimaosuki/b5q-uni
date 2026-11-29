#!/usr/bin/env python3
"""Real ICC validation and original AppKit/Tungsten control-flow regression.

External ColorSync/CG constructors are explicit test boundaries: this does not
prove which profile a running WindowServer selects or that Photos draws pixels.
"""
from pathlib import Path
import hashlib, io, json, os, shutil, struct, subprocess, sys, tempfile
from PIL import Image, ImageCms
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm64_const import *

R=Path(__file__).resolve().parents[2]
W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-review26-local'))
W.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
import b5q_srgb_profile as srgb
import b5q_cache_audit as cache
import b5q_display

checks=[]
def record(name,**kw):
    checks.append(dict(name=name,passed=True,**kw))
    (W/'review26-colour-tests.json').write_text(json.dumps(dict(
        passed=True,hardware_verified=False,checks=checks),indent=2)+'\n')

blob=srgb.profile()
assert blob==srgb.profile() and struct.unpack_from('>I',blob)[0]==len(blob)
profile=ImageCms.ImageCmsProfile(io.BytesIO(blob))
assert profile.profile.device_class=='mntr' and profile.profile.xcolor_space=='RGB '
assert profile.profile.connection_space=='XYZ '
reference=ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB'))
pixels=[(r,g,b)for r in range(0,256,17)for g in range(0,256,17)for b in range(0,256,17)]
image=Image.new('RGB',(len(pixels),1));image.putdata(pixels)
converted=ImageCms.profileToProfile(image,profile,reference,outputMode='RGB')
assert max(abs(x-y)for a,b in zip(pixels,converted.getdata())for x,y in zip(a,b))<=1
record('ICC-v2-real-lcms-sRGB-4096-colours',bytes=len(blob),sha256=hashlib.sha256(blob).hexdigest())

# Execute the original working-space routine using its default app config.
# CG SupportsOutput/Model/Retain remain external API boundaries; no function
# is patched in the shipped system. Non-default app preferences are tested too.
for extended in (False,True):
    start=0x18a3dba6c;u=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    u.mem_map(start&~4095,4096);u.mem_write(start,cache.read(start,0x1b4))
    u.mem_map(0x500000000,0x20000);u.reg_write(UC_ARM64_REG_SP,0x500010000)
    u.reg_write(UC_ARM64_REG_X0,0x500001000)
    u.mem_map(0x1ed9a3000,4096);u.mem_map(0x1e0164000,4096)
    # _NSGetBoolAppConfig cache uses 2=false, 1=true. Single=false,
    # extended=parameter, linear=false. Defaults in the original are all 0.
    u.mem_write(0x1ed9a39a3,bytes([2,1 if extended else 2,2]))
    u.mem_write(0x1e0164e80,struct.pack('<Q',0x500002000))
    u.mem_write(0x1e0164e90,struct.pack('<Q',0x500002008))
    u.mem_write(0x500002000,struct.pack('<QQ',0x500003000,0x500003008))
    stopped=[]
    def hook(uc,pc,size,_):
        if pc==0x18a3dbad4:uc.reg_write(UC_ARM64_REG_X0,0);uc.reg_write(UC_ARM64_REG_PC,pc+4)
        elif pc in (0x18a3dbae0,0x18a3dbaec):uc.reg_write(UC_ARM64_REG_X0,1);uc.reg_write(UC_ARM64_REG_PC,pc+4)
        elif pc in (0x18a3dbc1c,0x18a3dbb98,0x18a3dbb48):stopped.append(pc);uc.emu_stop()
    u.hook_add(UC_HOOK_CODE,hook);u.emu_start(start,0,count=150)
    assert stopped==[0x18a3dbb98 if extended else 0x18a3dbc1c]
    if not extended:assert u.reg_read(UC_ARM64_REG_X0)==0x500001000
record('original-AppKit-default-retains-output-RGB-profile',
       external_boundaries=['CGColorSpaceSupportsOutput','CGColorSpaceGetModel','CGColorSpaceRetain'],
       nondefault_extended_preference_remains_observable=True)

# Run the original ColorSync profile lookup up to its real constructor.
# The constructor input is the exact ICC already parsed and transformed by
# lcms above. We do not substitute a made-up wide-gamut return value here.
start=0x184d73050;u=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
u.mem_map(start&~4095,4096);u.mem_write(start,cache.read(start,0x2c))
u.reg_write(UC_ARM64_REG_X19,0x500000000)
hits=[]
def profile_hook(uc,pc,size,_):
    if pc==0x184d7305c:
        key=uc.reg_read(UC_ARM64_REG_X1)
        assert cache.string(cache.ptr(key+16))=='DisplayCSProfile'
        assert uc.reg_read(UC_ARM64_REG_X0)==0x500000000
        uc.reg_write(UC_ARM64_REG_X0,0x500001000)
        uc.reg_write(UC_ARM64_REG_PC,pc+4);hits.append('lookup')
    elif pc==0x184d73064:
        assert uc.reg_read(UC_ARM64_REG_X0)==0x500001000
        assert uc.reg_read(UC_ARM64_REG_X1)==0
        hits.append('ColorSyncProfileCreate');uc.emu_stop()
u.hook_add(UC_HOOK_CODE,profile_hook);u.emu_start(start,0,count=16)
assert hits==['lookup','ColorSyncProfileCreate']
record('original-ColorSync-DisplayCSProfile-data-constructor-branch')

for wide in (0,1):
    start=0x227e4b5c0;u=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    u.mem_map(start&~4095,4096);u.mem_write(start,cache.read(start,0x1c))
    u.reg_write(UC_ARM64_REG_X0,wide);u.reg_write(UC_ARM64_REG_X23,1)
    u.emu_start(start,start+0x1c,count=7)
    assert u.reg_read(UC_ARM64_REG_X24)==(554 if wide else 80)
record('original-Tungsten-wide-vs-standard-format-branch',
       standard_rgb_format=80,wide_format=554,profile_selected_on_hardware='NOT_PROVEN')

with tempfile.TemporaryDirectory(prefix='review26-colour-',dir=W)as td:
    tree=Path(td)
    for component in ('GopFramebuffer','AdrenoMetal'):
        shutil.copytree(R/'UniXNU/drivers'/component,tree/'drivers'/component,
                        ignore=shutil.ignore_patterns('.git','tools','build','target'))
        subprocess.run(['git','init','-q',tree/'drivers'/component],check=True)
    b5q_display.prepare(tree)
    generated=tree/'drivers/GopFramebuffer/B5qBuiltinSrgb.h'
    assert generated.read_text()==srgb.header()
    before=(tree/'drivers/GopFramebuffer/NativeLegacyDisplay.cpp').read_bytes()
    b5q_display.prepare(tree)
    assert (tree/'drivers/GopFramebuffer/NativeLegacyDisplay.cpp').read_bytes()==before
    assert 'DisplayCSProfile' in before.decode()
    assert 'DisplayCSProfile' not in (R/'UniXNU-b5q/package/B5qDpDisplay.cpp').read_text()
    log=W/'review26-builtin-display-arm64e.log'
    args=[sys.executable,str(R/'scripts/b5q-install/check-peripheral-target.py'),
          '--sources','NativeLegacyDisplay.cpp,QcomDwc3.cpp,LegacyDisplayProbe.cpp,NativeHidInput.cpp,B5qTouch.cpp,UsbProbe.cpp,QcomRpmh.c,SoftwareAesProbe.cpp,KeyStoreProbe.cpp,ThermalLevel.cpp,B5qPower.cpp,B5qGpu.cpp,ButtonProbe.cpp,GeniI2c.c,B5qUfs.cpp',
          '--display-tree',str(tree),
          '--reference',str(R/'artifacts/b5q-esp-v33b-repair2/esp.img'),
          '--objects-out',str(W/'review26-colour-target')]
    with log.open('w')as out:p=subprocess.run(args,cwd=R,stdout=out,stderr=subprocess.STDOUT)
    if p.returncode:raise RuntimeError(log.read_text()[-4000:])
    record('production-builtin-display-arm64e-ABI-PAC',command=args,
           log_sha256=hashlib.sha256(log.read_bytes()).hexdigest())
print('PASS Review26 standard ICC and native colour branches; no physical Photos PASS claim')
