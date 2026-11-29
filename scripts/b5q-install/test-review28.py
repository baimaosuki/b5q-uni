#!/usr/bin/env python3
"""Execute actual swap completion/notification methods and bounded OOM paths."""
from pathlib import Path
import hashlib
import importlib.util
import json
import os
import subprocess
import shutil
import sys
import tempfile

R=Path(__file__).resolve().parents[2]
W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-review28-local/focused')).resolve()
W.mkdir(parents=True,exist_ok=True)
checks=[]
def run(name,args):
    p=subprocess.run(list(map(str,args)),cwd=R,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    (W/(name+'.log')).write_bytes(p.stdout)
    if p.returncode:raise RuntimeError(name+'\n'+p.stdout.decode(errors='replace')[-5000:])
    checks.append(dict(name=name,passed=True,command=list(map(str,args))))
    print('PASS',name,flush=True)
def method(text,signature):
    start=text.index(signature);end=text.index('{',start)+1;depth=1
    while depth:
        depth+=(text[end]=='{')-(text[end]=='}');end+=1
    return text[start:end].replace('override','')
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
import b5q_display
with tempfile.TemporaryDirectory(prefix='review28-',dir=W) as td:
    t=Path(td)
    # Execute the real board adaptation against isolated component copies.
    for component in ['GopFramebuffer','AdrenoMetal']:
        destination=t/'drivers'/component
        shutil.copytree(R/'UniXNU/drivers'/component,destination,ignore=shutil.ignore_patterns('.git','build','target','out'))
        subprocess.run(['git','init','-q',destination],check=True)
    b5q_display.prepare(t)
    primary=t/'drivers/GopFramebuffer/NativeLegacyDisplay.cpp'
    # Audit-only finding6: the addon reuse stamp omits AIR input .ll files.
    # Prove the boundary in an isolated source copy, then restore it; this
    # review does not broaden the authorized Mesa/GPU implementation scope.
    shader=t/'drivers/AdrenoMetal/shaders/scanout_convert.ll'
    original_shader=shader.read_bytes();stamp=b5q_display.runtime_source_id(t)
    shader.write_bytes(original_shader+b'\n; review28 source-identity audit\n')
    assert b5q_display.runtime_source_id(t)==stamp
    shader.write_bytes(original_shader)
    checks.append(dict(name='audit-only-shader-identity-omission-reproduced',passed=True,
        cache_shader_identity_gap_confirmed=True))
    main=primary.read_text();dp=(R/'UniXNU-b5q/package/B5qDpDisplay.cpp').read_text()
    assert 'pending?0:latchNow' in main and 'retireSwap(request,true,0)' in main
    assert 'unsigned early=0;PE_parse_boot_argn' in main
    assert main.index('pendingSwapTime=confirmedTime;')<main.index('IOMobileFramebufferLegacy::completeCurrentSwap();')
    assert 'memcpy(self+kLegacySwapInfoTime' not in main+dp
    retire_methods='\n'.join(method(main,s) for s in ['bool retireSwap(', 'void finishTransfer(', 'void latchTick('])
    retirement=r'''
#include <cassert>
#include <cstdint>
#include <vector>
struct OriginalLegacySwapRequest {};
static uint64_t clockNow=100;static std::vector<uint64_t> completionTimes;
uint64_t mach_absolute_time(){return clockNow;}
void absolutetime_to_nanoseconds(uint64_t v,uint64_t *p){*p=v;}
void PE_parse_boot_argn(const char*,unsigned *v,unsigned){*v=1;}
void native_legacy_retirement_observed(void*){}
template<class... A> void gpuTraceEvent(A...){}
constexpr unsigned GpuTraceDisplayLatch=0,kCtlFlush=24;
uint64_t native_legacy_direct[20]{};
struct Primary;
struct IOMobileFramebufferLegacy {void completeCurrentSwap();};
struct Timer {unsigned calls=0;void setTimeoutUS(unsigned){calls++;}};
struct Primary:IOMobileFramebufferLegacy {
 uint64_t pendingSwapTime=0,latchStart=0;bool activated=true,transferred=true;
 const OriginalLegacySwapRequest *latchRequest=nullptr;
 uint32_t registers[16]{};uint32_t *mdp=registers;Timer timer,*latchTimer=&timer;
 int shownSlot=0,pendingSlot=1;unsigned kicks=0;
 bool activateOnlyPendingSwap(const OriginalLegacySwapRequest*){return activated;}
 void stat(unsigned){}void note(unsigned,int,const OriginalLegacySwapRequest*){}
 unsigned traceId(const OriginalLegacySwapRequest*){return 1;}
 void removeValidated(const OriginalLegacySwapRequest*){}void kickSwapQueue(){kicks++;}
'''+retire_methods+r'''
};
void IOMobileFramebufferLegacy::completeCurrentSwap(){completionTimes.push_back(static_cast<Primary*>(this)->pendingSwapTime);}
int main(){Primary p;OriginalLegacySwapRequest r;
 for(uint64_t t:{100u,200u,300u}){assert(p.retireSwap(&r,true,t));assert(!p.pendingSwapTime&&completionTimes.back()==t);}
 assert(p.retireSwap(&r,true,0)&&completionTimes.back()==0); // Early retirement is unconfirmed.
 clockNow=400;p.finishTransfer(&r,true);assert(completionTimes.back()==400&&!p.pendingSwapTime);
 p.latchRequest=&r;p.latchStart=0;clockNow=1000;p.registers[kCtlFlush/4]=1;
 const auto n=completionTimes.size();p.latchTick();assert(completionTimes.size()==n&&p.timer.calls==1);
 clockNow=60000000;p.latchTick();assert(completionTimes.back()==0&&!p.pendingSwapTime);
 p.latchRequest=&r;p.latchStart=clockNow;p.registers[kCtlFlush/4]=0;clockNow++;
 p.latchTick();assert(completionTimes.back()==clockNow&&!p.pendingSwapTime);
}
'''
    cpp=t/'retire.cpp';cpp.write_text(retirement)
    run('primary-real-retire-latch-timeout-compile',['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-no-pie',
        '-fsanitize=address,undefined','-fno-sanitize-recover=all',cpp,'-o',t/'retire'])
    run('primary-confirmed-versus-early-timeout-ASan-UBSan',[t/'retire'])
    for name,source in [('primary',main),('DP',dp)]:
        fields=source[source.index('struct SwapInfo {'):source.index('    IOReturn collectCompletionReports')]
        methods='\n'.join(method(source,s) for s in ['IOReturn collectCompletionReports(', 'IOReturn doSwapInfoNotify(',
            'IOReturn setFrameInfoNotificationState(', 'bool finfoSupportIOSharedQueue(', 'IOReturn supportedFrameInfo('])
        # Strip only a preceding indentation, keeping real function bodies.
        fixture=json.loads((R/'UniXNU-b5q/scripts/legacy-display-26C5035r.json').read_text())
        d,req,n=fixture['display'],fixture['request'],fixture['notify']
        constants='\n'.join('constexpr unsigned '+label+'='+str(value)+';' for label,value in [
            ('kLegacyCurrentSwap',d['current']),('kLegacySwapInfoHeld',d['swap_info_held']),
            ('kRequestDropReasons',req['drop_reasons']),('kRequestSwapInfoA',req['swap_info_a']),('kRequestSwapInfoB',req['swap_info_b']),
            ('kNotifyMask',n['mask']),('kNotifyLastTime',n['last_time']),('kNotifyAsyncReference',n['async_reference'])])
        code=r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <vector>
#include <cstdio>
using IOReturn=int;using io_user_reference_t=uint64_t;
constexpr int kIOReturnSuccess=0,kIOReturnUnsupported=1,kIOReturnBadArgument=2,kIOUserNotifyOptionCanDrop=1;
#define bzero(p,n) memset(p,0,n)
#define IOLog(...) ((void)0)
static std::vector<uint64_t> sent,dispatch;
static void native_legacy_swap_info_dispatch(void*,void *);
static int nativeSendAsyncResult(uint64_t*,int,uint64_t *a,unsigned n,unsigned){sent.assign(a,a+n);return 0;}
'''+constants+r'''
struct Display {
 uint8_t original[16384]{};
 uint64_t pendingSwapTime=0;
'''+fields+methods+r'''
};
static void native_legacy_swap_info_dispatch(void*,void *p){dispatch.push_back(static_cast<Display::SwapInfo*>(p)->words[0]);}
int main(){Display d{};uint8_t swap[8192]{},request[256]{};const uint8_t *ptr=swap;
 memcpy(d.original+kLegacyCurrentSwap,&ptr,8);uint32_t mask=3;memcpy(request+kNotifyMask,&mask,4);
 uint64_t last=0;
 for(uint64_t time:{100u,200u,350u}){
  d.pendingSwapTime=time;assert(!d.collectCompletionReports(7,nullptr,nullptr,0));
  auto info=d.swapInfo[d.swapInfoWrite];assert(info.words[0]==time);
  assert(!d.doSwapInfoNotify(request,&info));assert(sent[2]==time&&sent[3]==(last?time-last:0));last=time;
 }
 Display::SwapInfo unknown{};assert(!d.doSwapInfoNotify(request,&unknown));assert(sent[3]==0);
 uint64_t retained=0;memcpy(&retained,request+kNotifyLastTime,8);assert(retained==350);
 unknown.words[0]=10;assert(!d.doSwapInfoNotify(request,&unknown)&&sent[3]==0);
 assert(!d.setFrameInfoNotificationState(request,false));memcpy(&retained,request+kNotifyLastTime,8);assert(!retained);
 assert(!d.finfoSupportIOSharedQueue());
 for(unsigned i=0;i<3;i++){unsigned count=0,flags=1;char key[64];memset(key,0xaa,sizeof key);
  assert(!d.supportedFrameInfo(i,&count,key,&flags)&&count==3&&!flags&&key[63]==0);}
 uint16_t held=1;memcpy(d.original+kLegacySwapInfoHeld,&held,2);dispatch.clear();
 for(unsigned i=1;i<=20;i++){d.pendingSwapTime=i*100;assert(!d.collectCompletionReports(i,nullptr,nullptr,0));}
 held=0;memcpy(d.original+kLegacySwapInfoHeld,&held,2);d.pendingSwapTime=2100;
 assert(!d.collectCompletionReports(21,nullptr,nullptr,0));assert(dispatch.size()==6&&dispatch.front()==1600&&dispatch.back()==2100);
}
'''
        cpp=t/(name+'.cpp');cpp.write_text(code)
        run(name+'-swap-notification-ASan-compile',['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-no-pie',
            '-fsanitize=address,undefined','-fno-sanitize-recover=all',cpp,'-o',t/name])
        run(name+'-swap-time-delta-held-ring-ASan-UBSan',[t/name])
        run(name+'-notification-arm64e-zero-warning',[R/'tools/llvm21/usr/lib/llvm-21/bin/clang++','-target','arm64e-apple-macos27.0',
            '-isysroot',R/'tools/macos-sdk/MacOSX26.5.sdk','-std=c++17','-Wall','-Wextra','-Werror','-Wno-incompatible-sysroot','-Wno-misleading-indentation','-c',cpp,'-o',W/(name+'.o')])
    run('sticky-AUX-pad-owner-rollback',['python3',R/'tests/b5q-ufs/test-dp-board.py'])
    run('DP-real-frame-callback',['python3',R/'tests/b5q-ufs/test-dp-display.py'])
    keydir=t/'keys';exe=t/'bond'
    run('BT-bond-heap-OOM-compile',['cc','-std=c11','-O1','-g','-Wall','-Wextra','-Werror','-no-pie','-pthread',
        '-fsanitize=address,undefined','-DB5Q_BT_KEYS_TEST','-DB5Q_BT_KEY_DIRECTORY="'+str(keydir)+'"','-I',R/'UniXNU-b5q/package',
        R/'tests/b5q-ufs/review26-bt-bonds.c',R/'UniXNU-b5q/package/B5qBtRootKeys.c',
        '-Wl,--wrap=write','-Wl,--wrap=renameat','-Wl,--wrap=calloc','-Wl,--wrap=free','-o',exe])
    run('BT-bond-OOM-restart-atomicity-zeroization-ASan-UBSan',[exe])
    # Header constants are generated for arm64e with the actual original class
    # PAC surrogate; the production root-key file is also compiled independently.
    run('BT-bond-arm64e-zero-warning',['env','B5Q_BT_KEYS_TEST=1',R/'tools/llvm21/usr/lib/llvm-21/bin/clang',
        '-target','arm64e-apple-macos27.0','-isysroot',R/'tools/macos-sdk/MacOSX26.5.sdk','-DB5Q_BT_KEYS_TEST',
        '-std=c11','-Wall','-Wextra','-Werror','-Wno-incompatible-sysroot','-c',R/'UniXNU-b5q/package/B5qBtRootKeys.c','-o',W/'B5qBtRootKeys.o'])
    ufs=(R/'UniXNU-b5q/package/B5qUfs/B5qUfs.cpp').read_text()
    start=method(ufs,'bool start(IOService *p)')
    host=r'''
#include <cassert>
#include <string>
static unsigned allocations,failAt,alive;
struct IOService {};
struct Obj {Obj(){alive++;}virtual ~Obj(){alive--;}void release(){delete this;}};
struct OSString:Obj {static OSString *withCString(const char*){return ++allocations==failAt?nullptr:new OSString;}};
struct OSDictionary:Obj {static OSDictionary *withCapacity(unsigned){return ++allocations==failAt?nullptr:new OSDictionary;}
 void setObject(const char*,Obj *o){assert(o);}};
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();(p)=nullptr;}}while(0)
struct IOBlockStorageDevice {bool start(IOService*){return true;}};
struct Block:IOBlockStorageDevice {
 void *root=this;bool online=false;unsigned registered=0;
 void setProperty(const char*,Obj*){}void registerService(){registered++;}
'''+start+r'''
};
int main(){IOService p;for(unsigned fail=1;fail<=6;fail++){
 allocations=alive=0;failAt=fail;Block b;bool ok=b.start(&p);
 assert(ok==(fail>3));assert(!alive);assert(b.online==ok&&b.registered==unsigned(ok));
}}
'''
    cpp=t/'root-oom.cpp';cpp.write_text(host)
    run('UFS-protocol-allocation-faults-compile',['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation',
        '-fsanitize=address,undefined','-no-pie',cpp,'-o',t/'root-oom'])
    run('UFS-all-five-allocation-faults-ASan-UBSan',[t/'root-oom'])

(W/'review28-tests.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,checks=checks),indent=2)+'\n')
