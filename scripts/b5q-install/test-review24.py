#!/usr/bin/env python3
"""Review24 production-source local regression; no CI, image or device access."""
from pathlib import Path
import hashlib, importlib.util, json, os, plistlib, shutil, struct, subprocess, sys, tempfile, tomllib

R = Path(__file__).resolve().parents[2]
P = R / 'UniXNU-b5q/package'
W = Path(os.environ.get('B5Q_GATE_WORK', R / 'artifacts/b5q-review24-local')).resolve()
W.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(R / 'UniXNU-b5q/scripts'))
import b5q_bt_persistence, b5q_display, b5q_peripherals
checks = []

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def record(name, **extra):
    checks.append(dict(name=name, passed=True, **extra))
    (W / 'review24-tests.json').write_text(json.dumps(dict(passed=True,
        status='HOST_VERIFIED_PENDING_HARDWARE', hardware_verified=False, checks=checks), indent=2)+'\n')
    print('PASS', name, flush=True)
def run(name, cmd, env=None):
    cmd = list(map(str, cmd)); log = W / (name + '.log')
    with log.open('w') as out:
        result = subprocess.run(cmd, cwd=R, env=env, stdout=out, stderr=subprocess.STDOUT)
    if result.returncode:
        (W / 'review24-tests.json').write_text(json.dumps(dict(passed=False, checks=checks,
            failed=name, command=cmd, log=str(log)), indent=2)+'\n')
        raise RuntimeError(name+'\n'+log.read_text()[-6000:])
    record(name, command=cmd, log_sha256=sha(log))
def fn(text, signature):
    a=text.index(signature); b=text.index('{',a)+1; depth=1
    while depth: depth+=(text[b]=='{')-(text[b]=='}'); b+=1
    return text[a:b]
def module(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj);return obj

baseline=json.loads((R/'artifacts/b5q-review24-local/baseline-main.json').read_text())
assert len(baseline['protected_sha256'])==70
assert all(sha(R/p)==v for p,v in baseline['protected_sha256'].items())
subprocess.run(['git','merge-base','--is-ancestor',baseline['head'],'HEAD'],cwd=R,check=True)
args=tomllib.loads((R/'UniXNU-b5q/board.toml').read_text())['payload']['kernel_args']
assert len(' '.join(args).encode())==1023
record('current-main-protected70-and-unchanged-1023-byte-arguments')

with tempfile.TemporaryDirectory(prefix='review24-', dir=W) as td:
    t=Path(td)
    def host(name, text):
        source=t/(name+'.cpp');source.write_text(text);out=t/name
        run(name+'-compile',['c++','-std=c++17','-O1','-g','-Wall','-Wextra','-Werror','-Wno-misleading-indentation',
            '-fsanitize=address,undefined','-fno-omit-frame-pointer','-no-pie','-I',P,source,'-o',out])
        run(name,[out])
    board=(P/'B5qDpLink.cpp').read_text()
    host('DP-primary-AHB-preserve-parent-fail-closed',r'''
#include <cassert>
#include <cstdint>
#include <vector>
#include "B5qDpClock.h"
struct Hardware;static Hardware *active;static bool turnOn;static unsigned delays;
void barrier(){}void IODelay(unsigned);
struct Hardware {
 struct Window {uint32_t mem[0x10000/4]{};uint32_t *va=mem;} disp;
 unsigned accessFailed=0;uint32_t accessLast=0;
 uint32_t read(B5qDp::Block,unsigned o){return disp.va[o/4];}
 void write(B5qDp::Block,unsigned o,uint32_t v){disp.va[o/4]=v;}
 void delay(unsigned u){IODelay(u);}
'''+fn(board,' bool enableAccessAhb()')+r'''
};
void IODelay(unsigned){++delays;if(turnOn)active->disp.va[0x82e8/4]&=~(1u<<31);}
int main(){Hardware h;active=&h;h.disp.va[0x82e8/4]=0x104;
h.disp.va[0x82ec/4]=0x12345678;h.disp.va[0xa020/4]=1u<<31;h.disp.va[0xc004/4]=0xdeadbeef;
assert(h.enableAccessAhb());assert(h.disp.va[0x82e8/4]==0x104&&h.disp.va[0x82ec/4]==0x12345678);
assert(h.disp.va[0x80a4/4]==1&&h.disp.va[0xa020/4]==(1u<<31)&&h.disp.va[0xc004/4]==0xdeadbeef);
h.disp.va[0x82e8/4]=0x80000104;turnOn=true;assert(h.enableAccessAhb());assert(h.disp.va[0x82e8/4]==0x106);
h.disp.va[0x82e8/4]=0x80000104;h.disp.va[0x80a4/4]=0;turnOn=false;delays=0;
assert(!h.enableAccessAhb()&&h.accessFailed==0x82e8&&delays==100&&h.disp.va[0x80a4/4]==0);
}
''')
    host('USB-TT-parent-context-bounds',r'''
#include <cassert>
#include <cstdint>
#include <map>
#include "B5qUsbHostEvent.h"
using namespace B5qUsbHostEvent;
int main(){std::map<uint64_t,uint64_t> m{{0x1010,0x4000},{0x4000,0x08100002},{0x4008,0x201},
{0x4040,0x1234},{0x4048,0x5678},{0x1008,0x5000},{0x5000,0x1111222233334444},{0x5008,0x5555666677778888}};
auto read=[&](uint64_t a,uint64_t &v){auto i=m.find(a);if(i==m.end())return false;v=i->second;return true;};
Event e{0,0,0,6,32,2,1,1};auto f=failure(e,0x1000,64,read);
assert(f.contextRead&&f.ttHub==1&&f.hubRead&&f.hubContext==0x5000&&f.hubSlot[1]==0x5555666677778888);
m[0x1008]=0x5001;assert(!failure(e,0x1000,64,read).hubRead);
m[0x1008]=UINT64_MAX-63;assert(!failure(e,0x1000,64,read).hubRead);
m[0x4008]=2;assert(!failure(e,0x1000,64,read).hubRead);
m[0x4008]=0;assert(!failure(e,0x1000,64,read).hubRead);
assert(!failure(e,UINT64_MAX-63,64,read).contextRead);
}
''')
    gpu=(P/'B5qGpu.cpp').read_text()
    host('GPU-import-map-production-log-fields',r'''
#include <cassert>
#include <cstdint>
#include <cstdarg>
#include <cstdio>
#include <string>
#include <vector>
volatile uint64_t native_adreno_import_diag[10];
volatile uint32_t native_adreno_map_fail[7][2];
static std::vector<std::string> lines;
void IOLog(const char *fmt,...){char b[1024];va_list a;va_start(a,fmt);vsnprintf(b,sizeof b,fmt,a);va_end(a);lines.emplace_back(b);}
'''+fn(gpu,'static void gpuImportMapDiagnostics()')+r'''
int main(){native_adreno_import_diag[0]=3;native_adreno_import_diag[1]=2;
native_adreno_import_diag[2]=0xe00002bd;native_adreno_import_diag[3]=4;native_adreno_import_diag[4]=4096;
native_adreno_map_fail[0][0]=0xe00002c2;native_adreno_map_fail[0][1]=7;
native_adreno_map_fail[5][0]=12;native_adreno_map_fail[5][1]=13;
native_adreno_map_fail[6][0]=0x1000;native_adreno_map_fail[6][1]=0x2000;
gpuImportMapDiagnostics();assert(lines.size()==2);
assert(lines[0].find("calls=3 refused=2 last_status=e00002bd stage=4 bytes=4096")!=std::string::npos);
assert(lines[1].find("failures=e00002c2:7")!=std::string::npos);
assert(lines[1].find("spans=12 objects=13 iova_page=1000 handle=2000")!=std::string::npos);}
''')
    # Generate the production policy header, including a real empty binary plist.
    hid=next((R/'sources/UniXNU/out/feeds').glob('IOHIDFamily-*'))
    b5q_peripherals.prepare_headers(R/'tools/macos-sdk/MacOSX26.5.sdk',t,hid,P)
    header=(t/'B5qLaunchdPolicyData.h').read_text()
    import re
    blobs=[bytes(int(n) for n in re.findall(r'\d+',body))
           for body in re.findall(r'b5q_policy_\d+\[\]\s*=\s*\{(.*?)\}',header,re.S)]
    assert len(blobs)==2 and all(0<len(b)<=16384 and b.startswith(b'bplist00') for b in blobs)
    expected_system={'com.apple.watchdogd':True,'com.apple.softwareupdated':False,'com.openssh.sshd':False}
    # Review26 changes only the measured Spotlight group; retain all the
    # Review24 enabled-service/empty-GUI/issued-seed invariants below.
    expected_system.update(dict.fromkeys(['com.apple.metadata.mds','com.apple.metadata.mds.index',
        'com.apple.metadata.mds.index.readonly','com.apple.metadata.mds.scan','com.apple.metadata.mds.spindump'],True))
    assert plistlib.loads(blobs[0])==expected_system
    assert plistlib.loads(blobs[1])=={}
    seed=module('review24_seed',R/'UniXNU-b5q/scripts/update-b5q-launchd-seed.py')
    historic=seed.historical_policies();assert list(map(len,historic.values()))==[58,25]
    issued=json.loads((R/'artifacts/b5q-review19-ci-46047273117/runtime/data-seed.json').read_text())
    assert historic==issued['launchd_policy'] and issued['sha256']==seed.MIGRATED_SEED_HASH
    record('policy-empty-binary-GUI-and-issued58-25-seed-preserved',gui_bytes=len(blobs[1]))
    # Compile the actual backend and exercise persistence, fault atomicity and ownership.
    keydir=t/'keys';exe=t/'bt-keys'
    run('BT-root-keys-ASan-UBSan-build',['cc','-std=c11','-O1','-g','-Wall','-Wextra','-Werror',
        '-fsanitize=address,undefined','-fno-omit-frame-pointer','-no-pie','-pthread',
        '-DB5Q_BT_KEYS_TEST','-DB5Q_BT_KEY_DIRECTORY="'+str(keydir)+'"','-I',P,
        R/'tests/b5q-ufs/review24-bt-root-keys.c',P/'B5qBtRootKeys.c',
        '-Wl,--wrap=write','-Wl,--wrap=renameat','-o',exe])
    run('BT-root-keys-restart-atomicity-corruption-permissions',[exe])
    component=b5q_bt_persistence.prepare_component(R/'sources/UniXNU-sheng/drivers/QcaBluetooth',P,t/'component')
    sys.path.insert(0,str(component/'tools'))
    for n in ['native_ios27','native_macos27']:sys.modules.pop(n,None)
    import native_macos27 as native
    # Extract the exact arm64e slice from the locked original daemon.
    fat=(R/'artifacts/b5q-p2-work/os-root/usr/sbin/bluetoothd').read_bytes()
    if fat[:4]==bytes.fromhex('cafebabe'):
        rows=[struct.unpack_from('>IIIII',fat,8+20*i) for i in range(struct.unpack_from('>I',fat,4)[0])]
        _,_,offset,size,_=next(r for r in rows if r[:2]==(0x100000c,0x80000002));raw=fat[offset:offset+size]
    else:raw=fat
    assert hashlib.sha256(raw).hexdigest()==native.ORIGINAL_SHA256
    thin=t/'original.arm64e';thin.write_bytes(raw)
    original=native.NativeImage(thin)
    patched=native.NativeImage(thin).vendor_routing().volatile_root_keys().h4_shutdown().capability_adapter()
    sites=list(native.ROOT_KEY_READS)+list(native.ROOT_KEY_WRITES)+[native.ROOT_KEY_STORE_CHECK,native.ROOT_KEY_FAILURE,native.ROOT_KEY_LOAD_RESULT]
    assert all(original.word(a)==patched.word(a) for a in sites)
    # Execute both shims with original arguments/SP/LR, both before and after
    # callback installation. PAC instructions are modelled here; target PAC is
    # checked in real arm64e instructions below, not emulated by Unicorn.
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
    from unicorn import arm64_const as regs
    for name,entry,slot in [('read',b5q_bt_persistence.READ,80),('write',b5q_bt_persistence.WRITE,88)]:
        for installed in [False,True]:
            u=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
            for seg,va,ms,fo,fs in patched.segments:
                if seg=='__PAGEZERO' or not ms:continue
                u.mem_map(va,(ms+4095)&~4095);u.mem_write(va,bytes(patched.data[fo:fo+fs]))
            mem=0x200000000;u.mem_map(mem,0x4000);stack=mem+0x3000;stop=mem+0x100
            values=[1,mem+0x200,16,mem+0x400]
            for i,v in enumerate(values):u.reg_write(getattr(regs,'UC_ARM64_REG_X'+str(i)),v)
            u.reg_write(regs.UC_ARM64_REG_SP,stack);u.reg_write(regs.UC_ARM64_REG_LR,stop)
            u.mem_write(b5q_bt_persistence.STATE+slot,struct.pack('<Q',stop if installed else 0))
            reached=[]
            def hook(uc,pc,size,_):
                word=int.from_bytes(uc.mem_read(pc,4),'little')
                if pc==(stop if installed else entry+4):reached.append(pc);uc.emu_stop()
                elif word==0xd503237f:uc.reg_write(regs.UC_ARM64_REG_PC,pc+4)
                elif word==0xd61f0a1f:uc.reg_write(regs.UC_ARM64_REG_PC,uc.reg_read(regs.UC_ARM64_REG_X16))
            u.hook_add(UC_HOOK_CODE,hook);u.emu_start(entry,mem+0x2000,count=40)
            assert reached and u.reg_read(regs.UC_ARM64_REG_SP)==stack and u.reg_read(regs.UC_ARM64_REG_LR)==stop
            assert [u.reg_read(getattr(regs,'UC_ARM64_REG_X'+str(i))) for i in range(4)]==values
    broken=native.NativeImage(thin);broken.put(b5q_bt_persistence.READ,[0xd503201f])
    try:b5q_bt_persistence.install_root_keys(broken)
    except ValueError:pass
    else:raise AssertionError('changed original helper was accepted')
    record('BT-original-SHA-ABI-native-branches-and-tail-shim-execution',native_sha256=native.ORIGINAL_SHA256)
    layout=t/'b5q-root-key-layout.h'
    layout.write_text('#define B5Q_BT_STATE '+hex(native.NATIVE_STATE)+'ULL\n'+
        '#define B5Q_BT_READ_TRAMP '+hex(patched.b5q_root_trampolines['read'])+'ULL\n'+
        '#define B5Q_BT_WRITE_TRAMP '+hex(patched.b5q_root_trampolines['write'])+'ULL\n')
    (t/'qbt_macos27_layout.h').write_text(native.layout_header())
    llvm=R/'tools/llvm21/usr/lib/llvm-21/bin';sdk=R/'tools/macos-sdk/MacOSX26.5.sdk'
    env=dict(os.environ,LD_LIBRARY_PATH=str(R/'tools/llvm21/usr/lib/x86_64-linux-gnu'))
    flags=[llvm/'clang','-target','arm64e-apple-macos27.0','-isysroot',sdk,'-O2',
        '-Wall','-Wextra','-Werror','-fvisibility=hidden','-fstack-protector-strong',
        '-I',t,'-I',component/'userland','-include',layout]
    objects=[]
    for name in ['Type0.c','B5qBtRootKeys.c','B5qBtBond.m']:
        out=W/('review24-'+Path(name).stem+'.o');objects.append(out)
        run('BT-'+Path(name).stem+'-arm64e',flags+['-DQBT_LAYOUT_HEADER="qbt_macos27_layout.h"','-c',component/'userland'/name,'-o',out],env)
    dylib=W/'review24-QcaBTType0.dylib'
    run('BT-Type0-arm64e-link',[llvm/'ld64.lld','-dylib','-arch','arm64e','-platform_version','macos','27.0','27.0',
        '-syslibroot',sdk,'-install_name','/usr/lib/QcaBTType0.dylib','-lSystem','-framework','Foundation','-lobjc',*objects,'-o',dylib],env)
    dis=subprocess.check_output(['/usr/lib/llvm-17/bin/llvm-objdump','-d','--mattr=+pauth',objects[1]],text=True)
    assert 'paciza' in dis and ('blra' in dis or 'braa' in dis)
    syms=subprocess.check_output(['/usr/lib/llvm-17/bin/llvm-nm',dylib],text=True)
    for name in ['_b5q_bt_root_read','_b5q_bt_root_write','_b5q_bt_root_install']:assert name in syms
    record('BT-real-arm64e-PAC-and-linked-symbols',dylib_sha256=sha(dylib),codesign_execution='PENDING_MACOS_CI')

    # Reapply the delivered board patch to fresh copies. Exercise the official
    # builder's exact Git tree/PATCHES identity before using the host test crate.
    tree=t/'metal-tree'
    for component_name in ['AdrenoMetal','GopFramebuffer']:
        dest=tree/'drivers'/component_name
        shutil.copytree(R/'UniXNU/drivers'/component_name,dest,ignore=shutil.ignore_patterns('.git','build','target','out'))
        subprocess.run(['git','init','--quiet',dest],check=True)
    (tree/'scripts').mkdir()
    for name in ['build-adreno-metal-bridge.py','check-metal-runtime-interface.py']:
        shutil.copyfile(R/'UniXNU/scripts'/name,tree/'scripts'/name)
    (tree/'scripts/data').mkdir()
    shutil.copyfile(R/'UniXNU/scripts/data/gpu-metal-vulkan-inputs.json',tree/'scripts/data/gpu-metal-vulkan-inputs.json')
    b5q_display.prepare(tree)
    source_id=b5q_display.runtime_source_id(tree)
    b5q_display.prepare(tree)
    assert b5q_display.runtime_source_id(tree)==source_id
    runtime=b5q_display.prepare_runtime(tree,R/'artifacts/b5q-review22-local/metal2vulkan',t/'runtime')
    buildenv=dict(env,PATH=str(llvm)+':'+os.environ['PATH'])
    run('GPU-official-runtime-patch-tree-and-manifest',[sys.executable,tree/'scripts/build-adreno-metal-bridge.py',
        '--source',runtime,'--target','macos27','--manifest-only'],buildenv)
    frontend=(tree/'drivers/AdrenoMetal/NativeBridgeMetalFrontend.mm').read_text()
    assert 'surfaceFailureLog("newTextureWithDescriptor",5,' in frontend
    device=(runtime/'crates/metal2vulkan-runtime/src/device.rs').read_text()
    assert 'fall_by(Gauge::StagingBytes, self.staging_region_len)' in device
    assert 'crate::staging::REGION_LEN' not in device
    arrays=runtime/'crates/metal2vulkan-runtime/src/arrays.rs'
    original_arrays=R/'artifacts/b5q-review22-local/metal2vulkan/crates/metal2vulkan-runtime/src/arrays.rs'
    code=lambda s:'\n'.join(line for line in s.splitlines() if not line.lstrip().startswith('//'))
    assert code(arrays.read_text())==code(original_arrays.read_text())
    # Algorithms remain identical. Upstream14 compacts both compiler and
    # runtime bounds together and invalidates old compiled shaders (2303).
    floor=(runtime/'crates/metal2vulkan-runtime/src/floor.rs').read_text()
    link=(runtime/'crates/metal2vulkan/src/pipeline/link.rs').read_text()
    assert 'TEXTURES: u32 = 16_384' in floor and 'IDENTITY_TEXTURES: u32 = 16_384' in link
    assert 'SAMPLERS: u32 = 2_000' in floor and 'IDENTITY_SAMPLERS: u32 = 2_000' in link
    assert 'LEVEL_ELEMENTS: u32 = 4_096' in floor
    assert 'SEMANTICS_VERSION: u32 = 2303' in (runtime/'crates/metal2vulkan/src/cache/mod.rs').read_text()
    record('GPU-descriptor-resource-ID-algorithms-and-coordinated-upstream-ABI',arrays_original_sha256=sha(original_arrays),
        descriptor_count=98016,descriptor_bytes=6273024,semantics_version=2303)
    unit=t/'unit/crates/metal2vulkan-runtime';unit.mkdir(parents=True)
    for name in ['src','README.md']:(unit/name).symlink_to(runtime/'crates/metal2vulkan-runtime'/name)
    for name in ['metal2vulkan','metal2vulkan-air','metal2vulkan-devtools']:
        (unit.parent/name).symlink_to(runtime/'crates'/name,target_is_directory=True)
    manifest='''[package]
name="b5q-review24-runtime-unit"
version="0.1.0"
edition="2021"
[workspace]
[lib]
name="metal2vulkan_runtime"
path="src/lib.rs"
[dependencies]
ash={version="0.38",default-features=false,features=["std","loaded"]}
sha2={version="0.11",default-features=false}
libc="0.2"
metal2vulkan={path='''+json.dumps(str(runtime/'crates/metal2vulkan'))+''',features=["ash"]}
[dev-dependencies]
serde_json="1"
metal2vulkan-devtools={path='''+json.dumps(str(runtime/'crates/metal2vulkan-devtools'))+'''}
[lints.rust]
unexpected_cfgs={level="warn",check-cfg=["cfg(m2v_gpu)","cfg(m2v_cpu_icd)","cfg(m2v_gpu_hazards)"]}
'''
    (unit/'Cargo.toml').write_text(manifest)
    run('GPU-full-runtime-unit-tests',['cargo','+1.98.0','--offline','test','--manifest-path',unit/'Cargo.toml',
        '--target-dir',R/'artifacts/b5q-review22-local/rust/target','--lib'])

assert all(sha(R/p)==v for p,v in baseline['protected_sha256'].items())
print('PASS Review24 local production regressions; hardware remains pending')
