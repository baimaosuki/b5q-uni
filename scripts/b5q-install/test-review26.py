#!/usr/bin/env python3
"""Offline Review26 production regressions. Passing does not assert all seven fixes exist."""
from pathlib import Path
import hashlib,importlib.util,json,os,plistlib,re,subprocess,sys,tempfile,tomllib
R=Path(__file__).resolve().parents[2];P=R/'UniXNU-b5q/package'
W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-review26-local'));W.mkdir(parents=True,exist_ok=True)
os.environ['LD_LIBRARY_PATH']=str(R/'tools/llvm21/usr/lib/x86_64-linux-gnu')+(':'+os.environ['LD_LIBRARY_PATH']if os.environ.get('LD_LIBRARY_PATH')else'')
checks=[]
def record(name,**data):
 checks.append(dict(name=name,passed=True,**data))
 (W/'review26-tests.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,scope='Implemented changes only; release requires separate seven-item completion audit',checks=checks),indent=2)+'\n')
def run(name,args):
 args=list(map(str,args));log=W/(name+'.log')
 with log.open('w')as f:p=subprocess.run(args,cwd=R,stdout=f,stderr=subprocess.STDOUT)
 if p.returncode:raise RuntimeError(name+' failed: '+str(log)+'\n'+log.read_text()[-2500:])
 record(name,command=args,log_sha256=hashlib.sha256(log.read_bytes()).hexdigest())
def fn(text,start):
 a=text.index(start);b=text.index('{',a)+1;d=1
 while d:d+=(text[b]=='{')-(text[b]=='}');b+=1
 return text[a:b]
baseline=json.loads((R/'artifacts/b5q-review25-local/baseline.json').read_text())
assert len(baseline['protected_sha256'])==70
assert all(hashlib.sha256((R/n).read_bytes()).hexdigest()==h for n,h in baseline['protected_sha256'].items())
assert len(' '.join(tomllib.loads((R/'UniXNU-b5q/board.toml').read_text())['payload']['kernel_args']).encode())==1023
record('protected70-and-1023B-unchanged')
# An implemented-subset PASS must never dispatch a release after the owner
# explicitly rejected a partial Review26. Call the production preflight.
spec=importlib.util.spec_from_file_location('review26_release',R/'scripts/b5q-release.py')
release=importlib.util.module_from_spec(spec);spec.loader.exec_module(release)
for blocked in [dict(release_eligible=False),dict(all_requested_work_complete=False)]:
 try:release.validate_audit(blocked,W);raise AssertionError('incomplete review accepted')
 except ValueError as e:assert 'partial release is not authorized'in str(e)
record('production-release-rejects-incomplete-scope-before-actions')
with tempfile.TemporaryDirectory(prefix='review26-',dir=W)as td:
 t=Path(td)
 def host(name,code):
  src=t/(name+'.cpp');src.write_text(code);exe=t/name
  run(name+'-compile',['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-O1','-g','-fsanitize=address,undefined','-fno-omit-frame-pointer','-no-pie','-I',P,'-I',t,src,'-o',exe])
  run(name,[exe])
 host('DP-AUX-orientation-before-first-DPCD',r'''
#include <cassert>
#include <vector>
#include <tuple>
#include "B5qDpPhy.h"
using namespace B5qDp;
struct Io{std::vector<std::tuple<Block,unsigned,unsigned>> writes;
 void write(Block b,unsigned o,unsigned v){writes.emplace_back(b,o,v);}};
int main(){for(bool reverse:{false,true}){Io io;Phy<Io> p(io);p.auxSetup(reverse);
assert(io.writes[0]==std::make_tuple(Block::Phy,0x18u,0x67u));
assert(io.writes[1]==std::make_tuple(Block::Pll,0xdcu,0x17u));
assert(io.writes[2]==std::make_tuple(Block::Phy,0x1cu,reverse?0x4cu:0x5cu));
for(auto w:io.writes){assert(std::get<0>(w)==Block::Phy||std::get<0>(w)==Block::Pll);
assert(std::get<0>(w)!=Block::Phy||std::get<1>(w)!=0x18||std::get<2>(w)!=2);}}}
''')
 host('DP-PDIC-explicit-identity-rearm',r'''
#include <cassert>
#include "B5qDpPdic.h"
using namespace B5qDp;
struct Mail {PdError error=PdError::None;unsigned enables=0,identities=0;bool fail=false;
 bool enable(bool on){assert(on);++enables;return true;}
 bool request(unsigned cmd){assert(cmd==1);++identities;if(fail){error=PdError::Io;return false;}return true;}};
int main(){AltMode a;Mail m;assert(a.start(m)&&m.enables==1&&!m.identities);
a.reject(PdError::Timeout);assert(a.start(m,false,true)&&m.identities==1&&a.phase==AltMode::Phase::Identity);
a.reject(PdError::Timeout);m.fail=true;assert(!a.start(m,false,true)&&a.phase==AltMode::Phase::Failed&&a.error==PdError::Io);
Mail sink;assert(a.start(sink,true)&&sink.identities==1);}
''')
 board=(P/'B5qUsbBoard.cpp').read_text()
 assert 'dpAlt.phase==B5qDp::AltMode::Phase::Identity&&dpStartAttempts<3'in board
 assert 'const bool disabled=mailbox.enable(false)'in board and 'retryIdentity&&disabled'in board
 # Compile/execute the real new XNU function reconstructed from its patch.
 # This verifies the additive read-only union mount list, not APFS/Installer.
 patch=(R/'UniXNU-b5q/patches/xnu/b5q-media-runtime.patch').read_text()
 hunk=patch.split('@@',2)[2].split('@@',1)[0].splitlines(True)
 added=''.join(line[1:]for line in hunk if line.startswith((' ','+')))
 addon=fn(added,'static void\nnative_owner_macos_addon_sbin(')
 api=r'''
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
typedef void* proc_t;typedef uint64_t user_addr_t;typedef void* vnode_t;
#define NULLVP ((vnode_t)0)
enum {ENOENT=2,ENOTDIR=20,VDIR=2,MNT_UNION=32};
static int native_owner_addon_sbin_status;
extern void* vfs_context_current(void);
extern int vnode_lookup(const char*,int,vnode_t*,void*);
extern int vnode_vtype(vnode_t);extern void vnode_put(vnode_t);
extern int native_cryptex_os_bind(proc_t,user_addr_t,const char*,const char*,int);
'''
 host('XNU-production-readonly-addon-unions',api+addon+r'''
#include <cassert>
#include <string>
#include <vector>
static std::vector<std::string> targets;static int absent=-1,current;
void*vfs_context_current(){return nullptr;}
int vnode_lookup(const char*,int,vnode_t*out,void*){current++;if(current==absent)return ENOENT;*out=(void*)1;return 0;}
int vnode_vtype(vnode_t){return VDIR;}void vnode_put(vnode_t){}
int native_cryptex_os_bind(proc_t,user_addr_t,const char*from,const char*to,int flags){
 assert(flags==MNT_UNION&&std::string(from)==std::string("/private/var/ngpu/")+std::string(to+5));targets.emplace_back(to);return 0;}
int main(){native_owner_macos_addon_sbin(nullptr,0);
assert((targets==std::vector<std::string>{"/usr/lib","/usr/sbin","/usr/libexec"})&&!native_owner_addon_sbin_status);
targets.clear();current=0;absent=3;native_owner_macos_addon_sbin(nullptr,0);
assert(targets.size()==2&&!native_owner_addon_sbin_status);}
''')
 src=t/'addon-xnu.c';src.write_text(api+addon+'\nint probe(void){native_owner_macos_addon_sbin(0,0);return native_owner_addon_sbin_status;}\n')
 run('XNU-addon-function-arm64e-zero-warning',[R/'tools/llvm21/usr/lib/llvm-21/bin/clang',
  '-target','arm64e-apple-macos27.0','-isysroot',R/'tools/macos-sdk/MacOSX26.5.sdk',
  '-std=c17','-Wall','-Wextra','-Werror','-Wno-incompatible-sysroot','-c',src,'-o',W/'xnu-addon.o'])
 # Exercise the actual publication method, not a parallel conversion model.
 publish=fn((P/'B5qBacklight.cpp').read_text(),'void publish(uint32_t level)')
 host('Backlight-production-milliNits-and-brightness',r'''
#include <cassert>
#include <cstdint>
#include <map>
#include <memory>
#include <string>
#include <vector>
#include "B5qPanelLevels.h"
struct Obj {virtual ~Obj()=default;};
static std::vector<std::unique_ptr<Obj>> arena;
struct OSNumber:Obj{uint64_t v;OSNumber(uint64_t n):v(n){} static OSNumber*withNumber(uint64_t n,unsigned){auto*p=new OSNumber(n);arena.emplace_back(p);return p;}};
struct OSDictionary:Obj{std::map<std::string,Obj*> values;static OSDictionary*withCapacity(unsigned){auto*p=new OSDictionary;arena.emplace_back(p);return p;}void setObject(const char*n,Obj*p){values[n]=p;}};
#define OSSafeReleaseNULL(x) ((void)(x))
struct Service {OSDictionary*saved=nullptr;void setProperty(const char*n,Obj*p){assert(std::string(n)=="IODisplayParameters");saved=dynamic_cast<OSDictionary*>(p);}
'''+publish+r'''
};
int main(){Service s;for(unsigned i=0;i<=256;i++){s.publish(i);
auto*b=dynamic_cast<OSDictionary*>(s.saved->values.at("brightness"));auto*n=dynamic_cast<OSDictionary*>(s.saved->values.at("BrightnessMilliNits"));
auto value=[](OSDictionary*d,const char*k){return dynamic_cast<OSNumber*>(d->values.at(k))->v;};
assert(value(b,"value")==i&&value(b,"min")==0&&value(b,"max")==256);
assert(value(n,"min")==0&&value(n,"max")==500000);
assert(value(n,"value")==uint64_t(i?B5qPanelLevels::normal[i-1].nits:0)*1000);
if(i){auto level=B5qPanelLevels::forNits(int32_t(B5qPanelLevels::normal[i-1].nits)<<16);assert(level<=i);}}
}
''')
 # New patch applies after the qualified complete official+Review25 prefix.
 mesa=t/'mesa';vk=mesa/'src/freedreno/vulkan';vk.mkdir(parents=True)
 subprocess.run(['git','init','-q',mesa],check=True)
 for n in ['tu_device.cc','tu_knl_darwin.cc']:
  (vk/n).write_bytes((R/'artifacts/b5q-review26-local'/(n.removesuffix('.cc')+'-review25.cc')).read_bytes())
 delta=R/'UniXNU-b5q/patches/tools/b5q-review26-turnip-diagnostics.patch'
 run('Mesa-review26-patch-check',['git','-C',mesa,'apply','--check',delta])
 subprocess.run(['git','-C',mesa,'apply',delta],check=True)
 header=(vk/'b5q_darwin_memory_log.h').read_text()
 for field in ['os_log_error(OS_LOG_DEFAULT','stage=%{public}s','used=%llu','heap=%llu','bytes=%llu','va_used=%llu','va_holes=%llu','type=%u']:
  assert field in header
 stub=t/'os';stub.mkdir();(stub/'log.h').write_text('''#pragma once
void test_log(const char*,...);
#define OS_LOG_DEFAULT 0
#define os_log_error(log,fmt,...) test_log(fmt,__VA_ARGS__)
''')
 host('Mesa-unified-log-fd2-independent-throttle',r'''
#include <cassert>
#include <cstdint>
#include <cstdarg>
#include <cstdio>
#include <string>
#include <vector>
static std::vector<std::string> lines;
void test_log(const char*f,...){std::string format=f;format.replace(format.find("%{public}s"),10,"%s");char b[600];va_list a;va_start(a,f);vsnprintf(b,sizeof b,format.c_str(),a);va_end(a);lines.emplace_back(b);}
#define TU_HAS_DARWIN 1
'''+header+r'''
int main(){for(unsigned n=1;n<=2050;n++)b5q_memory_error("heap-charge",9,10,98304,11,12,3,-2);
assert(lines.size()==18&&lines.front().find("stage=heap-charge used=9 heap=10 bytes=98304 va_used=11 va_holes=12 type=3 status=-2 count=1")!=std::string::npos);
assert(lines[16].find("count=1024")!=std::string::npos&&lines[17].find("count=2048")!=std::string::npos);}
'''.replace('#define TU_HAS_DARWIN 1','#define TU_HAS_DARWIN 1'))
 device=(vk/'tu_device.cc').read_text()
 add=fn(device,'static VkResult\ntu_add_to_heap(');destroy=fn(device,'static void\n_tu_destroy_memory(')
 host('Mesa-production-host-import-charge-free-symmetry',r'''
#include <cassert>
#include <cstdint>
#include <cstdarg>
using VkResult=int;constexpr int VK_SUCCESS=0,VK_ERROR_OUT_OF_DEVICE_MEMORY=-2;
struct tu_memory_heap{uint64_t used=0,size=1000000;};struct physical{tu_memory_heap heap;};struct tu_device{physical*physical_device;};
struct tu_bo{uint64_t size;};struct tu_device_memory{tu_bo*bo;bool lazy=false;int lazy_vma=0,lazy_mutex=0;};
static uint64_t p_atomic_add_return(uint64_t*p,uint64_t n){return *p+=n;}static void p_atomic_add(uint64_t*p,uint64_t n){*p+=n;}
static unsigned freed;static void tu_bo_finish(tu_device*,tu_bo*b){++freed;delete b;}
static int vk_errorf(tu_device*,int e,const char*,...){return e;}
static void b5q_memory_error(const char*,... ){}
static void tu_sparse_vma_finish(tu_device*,int*){}static void mtx_destroy(int*){}
'''+add+'\n'+destroy+r'''
int main(){physical p;tu_device d{&p};for(unsigned n=0;n<100000;n++){tu_device_memory m{new tu_bo{98304}};
assert(tu_add_to_heap(&d,m.bo)==0&&p.heap.used==98304);_tu_destroy_memory(&d,&m);assert(!p.heap.used);}
p.heap.used=p.heap.size;assert(tu_add_to_heap(&d,new tu_bo{98304})==-2&&p.heap.used==p.heap.size&&freed==100001);}
''')
 alloc=fn(device,'tu_AllocateMemory(')
 commit=fn(alloc,'   if (result == VK_SUCCESS && !mem->lazy)')
 lazy=fn(fn(device,'tu_allocate_lazy_memory('),'      if (result == VK_SUCCESS)')
 host('Mesa-production-charge-failure-no-stale-slot-or-double-finish',r'''
#include <cassert>
#include <cstdint>
#include <cstdarg>
#include <cstddef>
using VkResult=int;constexpr int VK_SUCCESS=0,VK_ERROR_OUT_OF_DEVICE_MEMORY=-2;
struct tu_memory_heap{uint64_t used=0,size=1000000;};struct physical{tu_memory_heap heap;};struct tu_device{physical*physical_device;};
struct tu_bo{uint64_t size;uint64_t iova=99;};struct tu_device_memory{tu_bo*bo;bool lazy=false;uint64_t iova=123;};
static uint64_t p_atomic_add_return(uint64_t*p,uint64_t n){return *p+=n;}static void p_atomic_add(uint64_t*p,uint64_t n){*p+=n;}
static unsigned freed;static void tu_bo_finish(tu_device*,tu_bo*b){++freed;delete b;}
static int vk_errorf(tu_device*,int e,const char*,...){return e;}
static void b5q_memory_error(const char*,... ){}
'''+add+'\nVkResult commit(tu_device*device,tu_device_memory*mem,VkResult result){'+commit+r''';return result;}
VkResult lazyCommit(tu_device*dev,tu_device_memory*mem,VkResult result){'''+lazy+r''';return result;}
int main(){physical p;tu_device d{&p};tu_device_memory a{new tu_bo{98304}};
assert(commit(&d,&a,0)==0&&a.iova==99&&p.heap.used==98304);p.heap.used=0;tu_bo_finish(&d,a.bo);
p.heap.used=p.heap.size;tu_device_memory b{new tu_bo{98304}};
assert(commit(&d,&b,0)==-2&&b.iova==123&&freed==2&&p.heap.used==p.heap.size);
tu_device_memory c{new tu_bo{98304}};assert(lazyCommit(&d,&c,0)==-2&&!c.bo&&freed==3&&p.heap.used==p.heap.size);}
''')
 # Pin and exercise the actual85fda implementation, including its lack of a
 # fallback after sysconf failure. These are fault-injected API results, not
 # evidence of what the phone's WebKit sandbox returned at runtime.
 misc=(R/'artifacts/b5q-review25-local/source-audit/mesa/os_misc.c').read_text()
 assert hashlib.sha256(misc.encode()).hexdigest()=='660dc008454ae9774a49acf718a3054871a7ab1d73aae428b94db3fd2b6fe443'
 query=fn(misc,'os_get_total_physical_memory(')
 host('Mesa-pinned-physical-memory-sysconf-contract',r'''
#include <cassert>
#include <cstdint>
#define HAVE_SYSCONF 1
#define _SC_PHYS_PAGES 1
#define _SC_PAGESIZE 2
static long pages=0,pageSize=16384;static long sysconf(int k){return k==1?pages:pageSize;}
bool '''+query+r'''
int main(){uint64_t bytes=777;const long invalid[]={-1,0};for(long n:invalid){pages=n;assert(!os_get_total_physical_memory(&bytes)&&bytes==777);}
pages=524288;assert(os_get_total_physical_memory(&bytes)&&bytes==8589934592ULL);
pageSize=-1;assert(!os_get_total_physical_memory(&bytes));}
'''.replace('#include <cassert>','#include <cassert>\n#include <initializer_list>'))
 # Target-compile the actual logging header with the real SDK's os_log ABI.
 src=t/'diag-target.cpp';src.write_text('#define TU_HAS_DARWIN 1\n'+header+'\nvoid probe(){b5q_memory_error("probe",1,2,3,4,5,6,-2);}\n')
 run('Mesa-os-log-arm64e-zero-warning',[R/'tools/llvm21/usr/lib/llvm-21/bin/clang++','-target','arm64e-apple-macos27.0','-isysroot',R/'tools/macos-sdk/MacOSX26.5.sdk','-std=c++17','-Wall','-Wextra','-Werror','-Wno-incompatible-sysroot','-c',src,'-o',W/'review26-oslog.o'])
 keydir=t/'bond-keys';exe=t/'bond-keys-test'
 run('BT-native-bond-file-ASan-UBSan-compile',['cc','-std=c11','-O1','-g','-Wall','-Wextra','-Werror',
  '-fsanitize=address,undefined','-fno-omit-frame-pointer','-no-pie','-pthread','-DB5Q_BT_KEYS_TEST',
  '-DB5Q_BT_KEY_DIRECTORY="'+str(keydir)+'"','-I',P,R/'tests/b5q-ufs/review26-bt-bonds.c',
  P/'B5qBtRootKeys.c','-Wl,--wrap=write','-Wl,--wrap=renameat','-Wl,--wrap=calloc','-Wl,--wrap=free','-o',exe])
 run('BT-native-bond-restart-atomicity-delete-corruption-permissions',[exe])
 run('BT-native-v5-adapter-arm64e-zero-warning',[R/'tools/llvm21/usr/lib/llvm-21/bin/clang',
  '-target','arm64e-apple-macos27.0','-isysroot',R/'tools/macos-sdk/MacOSX26.5.sdk',
  '-O2','-Wall','-Wextra','-Werror','-Wno-incompatible-sysroot','-c',P/'B5qBtBond.m','-o',W/'B5qBtBond.o'])
policy=json.loads((P/'b5q-launchd-lite.json').read_text())
assert policy==dict(sheng_lite=[],system=['com.apple.watchdogd','com.apple.metadata.mds','com.apple.metadata.mds.index','com.apple.metadata.mds.index.readonly','com.apple.metadata.mds.scan','com.apple.metadata.mds.spindump'],gui=[],bundled=[],system_enabled=['com.apple.softwareupdated','com.openssh.sshd'])
record('Spotlight-only-five-jobs-policy')
# Execute original branch slices, explicitly distinguishing a single gate
# from complete Installer acceptance. No "accept all targets" patch exists.
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
import b5q_cache_audit as cache
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_X0,UC_ARM64_REG_X2,UC_ARM64_REG_X21,UC_ARM64_REG_X22,UC_ARM64_REG_PC
def machine(address,length):
 u=Uc(UC_ARCH_ARM64,UC_MODE_ARM);page=address&~4095;u.mem_map(page,((address-page+length+4095)//4096)*4096);u.mem_write(address,cache.read(address,length));return u
for virtual in (0,1):
 u=machine(0x1be7b7ca0,0x34);u.reg_write(UC_ARM64_REG_X21,0)
 def brightness_hook(uc,pc,size,_):
  if pc==0x1be7b7ca0:uc.reg_write(UC_ARM64_REG_X0,virtual);uc.reg_write(UC_ARM64_REG_PC,pc+4)
  elif pc==0x1be7b7cb0:uc.reg_write(UC_ARM64_REG_X0,0);uc.reg_write(UC_ARM64_REG_PC,pc+4)
  elif pc==0x1be7b7cd0:uc.emu_stop()
 u.hook_add(UC_HOOK_CODE,brightness_hook);u.emu_start(0x1be7b7ca0,0x1be7b7cd4,count=30)
 assert u.reg_read(UC_ARM64_REG_X2)==(3 if virtual else 1)
record('original-CoreBrightness-virtual-mode3-vs-physical-mode1-Unicorn',fix_implemented=True,hardware_verified=False)
import b5q_brightness
with tempfile.TemporaryDirectory(prefix='brightness-trust-',dir=W)as td:
 import struct
 from b5q_codesign import inspect_trust_entry
 t=Path(td);before=t/'before';after=t/'after';wanted='a5'*20;other='5a'*20
 entries=[bytes.fromhex(h)+bytes([2,0,0,0])for h in [wanted,other]]
 before.write_bytes(struct.pack('<II',1,8)+struct.pack('<I16sI',2,b'\0'*16,2)+b''.join(entries))
 proof=b5q_brightness.qualify_trust(before,after,{'libexec/corebrightnessd':{'cdhash':wanted}})
 assert proof['constraint_category']==1 and inspect_trust_entry(after.read_bytes(),wanted)['constraint_category']==1
 assert inspect_trust_entry(after.read_bytes(),other)['constraint_category']==0
 assert sum(a!=b for a,b in zip(before.read_bytes(),after.read_bytes()))==1
record('CoreBrightness-platform-trust-category1-exact-CDHash-only')
original=(R/'artifacts/b5q-review26-local/corebrightnessd.arm64e').read_bytes()
adapted=b5q_brightness.adapt(original)
assert len(adapted)==len(original)and b'/usr/lib/B5qBL.dylib\0'in adapted
assert original[2912:]==adapted[2912:]
for bad in [original[:-1],bytes([original[0]^1])+original[1:]]:
 try:b5q_brightness.adapt(bad);raise AssertionError('unqualified original accepted')
 except ValueError:pass
mode=(P/'B5qBacklightMode.m').read_text()
assert 'strcmp(getprogname(),"corebrightnessd")'in mode and'mode==3?1:mode'in mode
record('corebrightnessd-owner-load-command-signature-input-guard',original_text_unchanged=True,code_signing_required_on_macOS=True)
run('CoreBrightness-mode-adapter-arm64e-zero-warning',[R/'tools/llvm21/usr/lib/llvm-21/bin/clang',
 '-target','arm64e-apple-macos27.0','-isysroot',R/'tools/macos-sdk/MacOSX26.5.sdk',
 '-fobjc-arc','-O2','-Wall','-Wextra','-Werror','-Wno-incompatible-sysroot','-c',
 P/'B5qBacklightMode.m','-o',W/'B5qBacklightMode.o'])
import b5q_review26_binary as binary
extended=binary.extended_slices()
(R/'artifacts/b5q-review26-local/extended-binary-proof.json').write_text(json.dumps(extended,indent=2)+'\n')
assert extended['keys']['DisplayCSProfile']['value']=='DisplayCSProfile'
assert any(x['selector']=='supportsFamily:'and any('#0x3e9'in line for line in x['instructions'])
           for x in extended['icon_capability_calls'])
memory=next(x for x in extended['ranges']if x['name']=='MemoryResourceException-VMU-scan')
assert any('_VMUGetFlagsForAllVMRegionStatistics'in line for line in memory['instructions'])
assert any('setExactScanningEnabled:'in line for line in memory['instructions'])
kernel=(R/'logs/b5q-ssh-review25/00-kernel.txt').read_text()
assert 'process com.apple.Safari [1007] crossed memory high watermark (20 MB); EXC_RESOURCE'in kernel
assert 'com.apple.Safari.SandboxBroker [1007] exceeded mem limit: ActiveSoft 20 MB (non-fatal)'in kernel
record('native-icon-gates-and-memory-exception-trigger-evidence',
       first_trigger='pid1007 Safari.SandboxBroker ActiveSoft20MB',specific_RME_hot_stack='NOT_CAPTURED')
abi=binary.bond_abi(R/'artifacts/b5q-review24-local/bluetoothd.arm64e')
types={m['selector']:m['types']for m in abi['methods']}
assert types['readDevicesWithFlags:error:']=='@28@0:8I16^@20'
assert types['writeWithDevices:flags:error:']=='B36@0:8@16I24^@28'
assert types['v5DataWithDevices:flags:error:']=='@36@0:8@16I24^@28'
assert types['readDevicesWithV5Data:error:']=='@32@0:8@16^@24'
assert types['deleteDevices']=='v16@0:8'
record('BT-original-native-v5-method-ABIs',original_sha256=abi['original_sha256'])
brightness_methods=binary.collect(['CoreBrightness'],size=4)
assert any(m['cls']=='BrightnessSystemInternal'and m['selector']=='initBLControl:'and m['types']=='B24@0:8q16'for m in brightness_methods)
record('CoreBrightness-original-signed64-mode-BOOL-return-ABI')
for only_root in (0,1):
 for is_root in (0,1):
  u=machine(0x29607e3ac,0x24);u.mem_map(0x500000000,4096);u.mem_write(0x50000000a,bytes([only_root]));u.reg_write(UC_ARM64_REG_X0,0x500000000);u.reg_write(UC_ARM64_REG_X22,7)
  end=[]
  def installer_hook(uc,pc,size,_):
   if pc in (0x29607e3c4,0x29607e504):end.append(pc);uc.emu_stop()
   elif pc==0x29607e3bc:uc.reg_write(UC_ARM64_REG_X0,is_root);uc.reg_write(UC_ARM64_REG_PC,pc+4)
  # Failure target is outside the small slice; map its original instruction.
  u.mem_write(0x29607e504,cache.read(0x29607e504,4));u.hook_add(UC_HOOK_CODE,installer_hook)
  u.emu_start(0x29607e3ac,0x29607e508,count=20)
  assert end==[0x29607e504 if only_root and not is_root else 0x29607e3c4]
record('original-Installer-rootVolumeOnly-gate-Unicorn',full_target_validation='NOT_PROVEN',system_volume_group_fix='NOT_IMPLEMENTED')
for image_source,real_system_role,locked in [(0,0,1),(0,1,1),(0,0,0),(1,0,1)]:
 u=machine(0x29607e3c4,0x78);u.reg_write(UC_ARM64_REG_X22,7)
 u.mem_map(0x2d8bc8000,4096)
 branches=[]
 def readonly_gate(uc,pc,size,_):
  answers={0x29607e3cc:1,0x29607e3d4:image_source,0x29607e3e0:real_system_role,0x29607e3ec:locked}
  if pc in answers:uc.reg_write(UC_ARM64_REG_X0,answers[pc]);uc.reg_write(UC_ARM64_REG_PC,pc+4)
  elif pc in (0x29607e3f4,0x29607e434):branches.append(pc);uc.emu_stop()
 u.hook_add(UC_HOOK_CODE,readonly_gate);u.emu_start(0x29607e3c4,0,count=32)
 assert branches==[0x29607e3f4 if not image_source and not real_system_role and locked else 0x29607e434]
record('original-Installer-readonly-and-real-system-role-gates-Unicorn',
       current_independent_readonly_Cryptex='REJECTED',complete_native_target_acceptance='NOT_IMPLEMENTED')
from unicorn.arm64_const import UC_ARM64_REG_SP,UC_ARM64_REG_X1
for role in (0,1,0x40):
 for query_error in (0,5):
  u=machine(0x1c9a05e8c,0x4c);u.mem_map(0x500000000,0x20000)
  u.reg_write(UC_ARM64_REG_SP,0x500010000);u.reg_write(UC_ARM64_REG_X2,0x500001000)
  reached=[]
  def native_role_gate(uc,pc,size,_):
   if pc in (0x1c9a05ea4,0x1c9a05ea8):uc.reg_write(UC_ARM64_REG_PC,pc+4)
   elif pc==0x1c9a05eb4:
    uc.mem_write(uc.reg_read(UC_ARM64_REG_X1),role.to_bytes(2,'little'))
    uc.reg_write(UC_ARM64_REG_X0,query_error);uc.reg_write(UC_ARM64_REG_PC,pc+4)
   elif pc==0x1c9a05ecc:reached.append(uc.reg_read(UC_ARM64_REG_X0));uc.emu_stop()
  u.hook_add(UC_HOOK_CODE,native_role_gate);u.emu_start(0x1c9a05e8c,0,count=40)
  assert reached==[int(role==1 and not query_error)]
record('original-IASFilesystemUtils-System-role-native-API-boundary-Unicorn',
       role_source='APFSVolumeRole returns native16bit role; System1,Data0x40',
       role_spoof_implemented=False,complete_boot_migration=False)
run('standard-builtin-ICC-native-colour-and-target',[sys.executable,R/'scripts/b5q-install/test-review26-colour.py'])
print('PASS Review26 implemented-change tests; not a seven-item completion or hardware claim')
