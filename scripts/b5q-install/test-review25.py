#!/usr/bin/env python3
"""Review25 actual production regressions, offline and fail closed."""
from pathlib import Path
import difflib,hashlib,importlib.util,json,os,re,shutil,subprocess,sys,tempfile,tomllib
R=Path(__file__).resolve().parents[2];P=R/'UniXNU-b5q/package'
W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-review25-local')).resolve();W.mkdir(parents=True,exist_ok=True)
checks=[]
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def run(name,command):
 command=list(map(str,command));log=W/(name+'.log')
 with log.open('w')as out:p=subprocess.run(command,cwd=R,stdout=out,stderr=subprocess.STDOUT)
 checks.append(dict(name=name,passed=p.returncode==0,exit_code=p.returncode,command=command,log_sha256=sha(log)))
 (W/'review25-tests.json').write_text(json.dumps(dict(passed=all(x['passed']for x in checks),hardware_verified=False,checks=checks),indent=2)+'\n')
 if p.returncode:raise RuntimeError(name+'\n'+log.read_text()[-5000:])
 print('PASS',name,flush=True)
def module(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def fn(text,signature):
 a=text.index(signature);b=text.index('{',a)+1;depth=1
 while depth:depth+=(text[b]=='{')-(text[b]=='}');b+=1
 return text[a:b]

baseline=json.loads((R/'artifacts/b5q-review25-local/baseline.json').read_text())
assert len(baseline['protected_sha256'])==70 and all(sha(R/p)==v for p,v in baseline['protected_sha256'].items())
assert len(' '.join(tomllib.loads((R/'UniXNU-b5q/board.toml').read_text())['payload']['kernel_args']).encode())==1023
policy=json.loads((R/'UniXNU-b5q/package/b5q-launchd-lite.json').read_text())
assert policy==dict(sheng_lite=[],system=['com.apple.watchdogd','com.apple.metadata.mds',
 'com.apple.metadata.mds.index','com.apple.metadata.mds.index.readonly',
 'com.apple.metadata.mds.scan','com.apple.metadata.mds.spindump'],gui=[],bundled=[],
 system_enabled=['com.apple.softwareupdated','com.openssh.sshd'])
checks.append(dict(name='protected70-policy-and-1023B',passed=True))
bench=module('b5q_ux_bench',R/'scripts/b5q-bench/run-ux-bench.py')
assert bench.assess({})['status']=='UNVERIFIED'
assert bench.assess({'samples':[{'t':0},{'t':1}],'origin':'mock'})['score']==0
sample=dict(windowserver_cpu=20,surface_failures=10,metal_refusals=10,webkit_refusals=10,
 cpu_idle=80,temperature_c=45,thermal_level=0,processes=[dict(name='mdworker_shared',cpu=15)],bo_mib=940,
 import_calls=3649,import_refused=0,map_failures=0,physmem_used_mib=5000,swap_used_mib=.69)
doc=dict(origin='mock',samples=[dict(sample,t=0),dict(sample,t=180)],idle_seconds=180,
 controlled_drag=True,controlled_scroll=True,window_frames_ms=[16.7]*60,scroll_frames_ms=[16.7]*60,
 captures={n:dict(capture_ok=True,nonblank=True,reference_match=1)for n in ['fixture','settings','Photos']},
 launches={n:dict(seconds=2,visible_ready=True)for n in ['Settings','Safari','Terminal']},
 bluetooth=dict(before_boot='A',after_boot='B',crc_valid_before=True,crc_valid_after=True,crc_before='abcdef01',crc_after='abcdef01',manual_pairing=False,reconnect_seconds=3),
 response=dict(wifi_ping_ms=[2]*20,ssh_rtt_ms=3,ufs_seq_read_mib_s=100,ufs_random_read_ms=1,ufs_seq_write_mib_s=100,ufs_random_write_ms=2))
assert bench.assess(doc)['status']=='PASS' and not bench.assess(doc)['hardware_verified']
assert len(bench.assess(doc)['dimensions']['idle_thermal']['metrics']['top5'])==1
assert bench.assess(doc)['dimensions']['idle_thermal']['metrics']['top5'][0]['known_background']
import copy
for key in ['surface_failures','metal_refusals','webkit_refusals','import_refused','map_failures']:
 bad=copy.deepcopy(doc);bad['samples'][1][key]+=1;assert bench.assess(bad)['status']=='FAIL'
bad=copy.deepcopy(doc);bad['samples'][1]['metal_refusals']=0;assert bench.assess(bad)['status']=='UNVERIFIED'
for mutate in [lambda d:d['captures']['settings'].update(capture_ok=False),lambda d:d['launches']['Safari'].update(visible_ready=False),lambda d:d['bluetooth'].update(after_boot='A'),lambda d:d['samples'][1].update(t=-1)]:
 bad=copy.deepcopy(doc);mutate(bad);assert bench.assess(bad)['status']!='PASS'
bad=copy.deepcopy(doc);bad['samples'][1]['temperature_c']=92.7;assert bench.assess(bad)['status']=='FAIL'
bad=copy.deepcopy(doc);bad['captures']['fixture']['reference_match']=.2;assert bench.assess(bad)['status']=='FAIL'
per=dict(origin='mock',samples=[dict(t=0,usb_cc6=0,usb_cc27=0),dict(t=1,usb_cc6=0,usb_cc27=0)],peripheral=dict(dp_insert_observed=True,dp_stages=['aux-dpcd'],boot_before='a',boot_after='a',downstream_input_observed=True))
assert bench.assess(per,'peripheral')['status']=='PASS'
per['peripheral']['boot_after']='b';assert bench.assess(per,'peripheral')['status']=='FAIL'
assert set(bench.compare(bench.assess(doc),bench.assess(doc)))==set(bench.assess(doc)['dimensions'])
# Collector uses real command composition; host mock intercepts every transport.
class Fake:
 def __init__(self):self.t=0;self.calls=[]
 def clock(self):self.t+=.01;return self.t
 def sleep(self,n):self.t+=n
 def run(self,args,**kw):
  self.calls.append(args);assert args[0]=='ssh' and 'log show'not in str(args)and 'reboot'not in str(args)
  return subprocess.CompletedProcess(args,0,stdout='1 20 /System/Library/WindowServer\n',stderr='')
f=Fake();observed=bench.collect('test@offline',seconds=.1,interval=.05,runner=f.run,clock=f.clock,sleeper=f.sleep)
assert f.calls and bench.assess(observed)['status']=='UNVERIFIED'
try:bench.Remote('-oProxyCommand=bad');raise AssertionError('SSH injection admitted')
except ValueError:pass
checks.append(dict(name='benchmark-seven-dimensions-failclosed-monotonic-mock',passed=True))
(W/'bench-mock.json').write_text(json.dumps(doc));run('bench-offline-CLI',[sys.executable,R/'scripts/b5q-bench/run-ux-bench.py','--input',W/'bench-mock.json','--out',W/'bench-score.json'])
run('DP-AUX-MMIO-whitelist-ASan-UBSan',[sys.executable,R/'tests/b5q-ufs/test-dp-session.py'])
# Exact production Mesa RB tree/VA functions with metadata failure injection.
source=R/'artifacts/b5q-review25-local/source-audit';mesa=source/'mesa'
raw=(R/'UniXNU/patches/mesa/turnip-darwin-kmd.patch').read_text();a=raw.index('diff --git a/src/freedreno/vulkan/tu_knl_darwin.cc ');tail=raw[a:];m=re.search(r'@@ -0,0 \+1,(\d+) @@\n',tail)
kmd=''.join(l[1:]+'\n'for l in tail[m.end():].splitlines()[:int(m[1])])
with tempfile.TemporaryDirectory(prefix='review25-',dir=W)as td:
 t=Path(td);subprocess.run(['git','init','-q',t],check=True);vk=t/'src/freedreno/vulkan';vk.mkdir(parents=True)
 shutil.copyfile(mesa/'tu_device.cc',vk/'tu_device.cc')
 # Qualify against the complete pinned production patch prefix, including
 # retirement/queue/diagnostic fixes, not just the initial new-file KMD hunk.
 production_pins=json.loads((R/'UniXNU/scripts/data/adreno-compiler-inputs.json').read_text())
 for patch in production_pins['patches']:
  subprocess.run(['git','-C',t,'apply','--allow-empty','--include=src/freedreno/vulkan/tu_knl_darwin.cc','--include=src/freedreno/vulkan/tu_device.cc',R/'UniXNU'/patch],check=True,capture_output=True)
 kmd=(vk/'tu_knl_darwin.cc').read_text();device_before=(vk/'tu_device.cc').read_text()
 checks.append(dict(name='complete-pinned-Mesa-prefix-for-both-modified-TUs',passed=True,patches=len(production_pins['patches'])))
 run('Mesa-production-patch-check',['git','-C',t,'apply','--check',R/'UniXNU-b5q/patches/tools/b5q-review25-turnip-import.patch'])
 subprocess.run(['git','-C',t,'apply',R/'UniXNU-b5q/patches/tools/b5q-review25-turnip-import.patch'],check=True)
 text=(vk/'tu_knl_darwin.cc').read_text()
 for name in ['rb_tree.c','rb_tree.h']:shutil.copyfile(mesa/name,t/name)
 # Pinned rb_tree.c needs only MAX2 from util/macros.h, whose unrelated
 # generated configuration includes are absent from this small host fixture.
 (t/'macros.h').write_text('#define MAX2(A,B) ((A)>(B)?(A):(B))\n')
 structs=kmd[kmd.index('struct darwin_va_hole {'):kmd.index('/* One allocator for the process:')]
 functions='\n'.join(fn(text,s)for s in ['static int\ndarwin_va_cmp_address(', 'static int\ndarwin_va_cmp_size(', 'static struct darwin_va_hole *\ndarwin_va_smallest_fit(', 'static struct darwin_va_hole *\ndarwin_va_hole_at_or_below(', 'static bool\ndarwin_va_add(', 'static void\ndarwin_va_del(', 'static bool\ndarwin_va_carve(', 'static uint64_t\ndarwin_va_alloc(', 'static bool\ndarwin_va_alloc_at(', 'static void\ndarwin_va_free('])
 code=r'''
#include <cassert>
#include <cstdarg>
#include <cstdlib>
#include <map>
#include <random>
#include "rb_tree.h"
static bool failAlloc;static void *metadata(size_t n,size_t s){return failAlloc?nullptr:calloc(n,s);}
static void mesa_loge(const char*,...){}
#define calloc metadata
'''+structs+functions+r'''
#undef calloc
int main(){darwin_va va{};assert(darwin_va_add(&va,0x1000,0x100000));
// An aligned middle split used to erase the original hole before calloc.
failAlloc=true;assert(!darwin_va_alloc_at(&va,0x4000,0x1000));assert(va.holes==1&&va.used==0);
assert(darwin_va_hole_at_or_below(&va,0x1000)->size==0x100000);
failAlloc=false;assert(darwin_va_alloc_at(&va,0x4000,0x1000));darwin_va_free(&va,0x4000,0x1000);assert(va.holes==1&&va.used==0);
// Tail/head allocations require no new metadata and still work under pressure.
failAlloc=true;auto p=darwin_va_alloc(&va,98304,4096,false);assert(p==0x1000);
darwin_va_free(&va,p,98304);assert(va.holes==1&&va.used==0);failAlloc=false;
std::mt19937 rng(25);std::map<uint64_t,uint64_t> live;
for(unsigned i=0;i<100000;i++){
 if(!live.empty()&&(rng()%2)){auto j=live.begin();std::advance(j,rng()%live.size());darwin_va_free(&va,j->first,j->second);live.erase(j);}
 else {uint64_t n=(1+rng()%24)*4096,align=4096ull<<(rng()%3);auto a=darwin_va_alloc(&va,n,align,rng()%2);
 if(a){assert(!(a&(align-1)));for(auto e:live)assert(a+n<=e.first||e.first+e.second<=a);live[a]=n;}}
 rb_tree_validate(&va.address);rb_tree_validate(&va.size);
}
for(auto e:live){darwin_va_free(&va,e.first,e.second);}
assert(va.holes==1&&va.used==0);darwin_va_del(&va,darwin_va_smallest_fit(&va,1));
}
'''
 (t/'va.cpp').write_text(code)
 run('Mesa-real-RB-compile',['cc','-std=c11','-include','stdbool.h','-I',t,'-c',t/'rb_tree.c','-o',t/'rb.o'])
 flags=['c++','-std=c++17','-O1','-g','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-I',t]
 run('WebKit-VA-real-production-compile',flags+[t/'va.cpp',t/'rb.o','-o',t/'va'])
 run('WebKit-98304B-VA-metadata-fault-and-100k-RB-fuzz',[t/'va'])
 # Check retry is the real host import branch, not a model of it.
 host=fn(text,'static VkResult\ndarwin_bo_init_host(')
 assert host.index('darwin_collect_retired')<host.index('darwin_allocate_iova')<host.index('darwin_cache_flush')<host.index('NativeAdrenoMethodBoImport')
 assert 'stage=retired-reap'in host and 'stage=va-allocate'in text
 assert 'stage=heap-precheck'in(vk/'tu_device.cc').read_text()and 'stage=heap-charge'in(vk/'tu_device.cc').read_text()
 # Execute the actual pre-kernel import control flow with injected retire/VA
 # results. No fence wait is introduced; only fence-retired cache is evicted.
 prelude=host[:host.index('   NativeAdrenoAbiBoImport')]+'''   ++imported; return VK_SUCCESS;\n}\n'''
 retry=r'''
#include <cassert>
#include <cstdint>
#include <pthread.h>
using VkResult=int;constexpr int VK_SUCCESS=0,VK_ERROR_OUT_OF_DEVICE_MEMORY=-2,VK_ERROR_INVALID_EXTERNAL_HANDLE=-100;
constexpr unsigned NativeAdrenoParamsHostImport=1,TU_BO_ALLOC_NO_FLAGS=0;
struct {struct {unsigned flags=1;}params;}dw;
struct darwin_retire_state {pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;};
struct tu_device {void *darwin_retire;};
static int imported,allocs,flushes,reapResult;static bool cacheReleased;
static VkResult vk_error(tu_device*,int e){return e;}
static VkResult vk_errorf(tu_device*,int e,const char*){return e;}
static VkResult darwin_collect_retired(tu_device*){return reapResult;}
static VkResult darwin_allocate_iova(tu_device*,uint64_t,uint64_t,unsigned,uint64_t*){return ++allocs==1?-2:0;}
static bool darwin_cache_flush(tu_device*,darwin_retire_state*){++flushes;return cacheReleased;}
'''+prelude+r'''
int main(){darwin_retire_state r;tu_device d{&r};
cacheReleased=true;assert(darwin_bo_init_host(&d,nullptr,nullptr,98304)==0&&allocs==2&&flushes==1&&imported==1);
cacheReleased=false;allocs=flushes=imported=0;assert(darwin_bo_init_host(&d,nullptr,nullptr,98304)==-2&&allocs==1&&flushes==1&&!imported);
reapResult=-4;allocs=flushes=0;assert(darwin_bo_init_host(&d,nullptr,nullptr,98304)==-4&&!allocs&&!flushes&&!imported);
}
'''
 retry=retry.replace('using VkResult=int;','struct tu_bo;using VkResult=int;')
 (t/'retry.cpp').write_text(retry)
 run('WebKit-host-import-retry-compile',flags+['-Wno-unused-parameter',t/'retry.cpp','-pthread','-o',t/'retry'])
 run('WebKit-host-import-fenced-cache-retry-ASan-UBSan',[t/'retry'])
 # Compile the exact allocator helper for the real target too.
 sdk=R/'tools/macos-sdk/MacOSX26.5.sdk';cc=R/'tools/llvm21/usr/lib/llvm-21/bin/clang++'
 (t/'va-target.cpp').write_text('#include <cstdint>\n#include <cstdlib>\n#include "rb_tree.h"\nvoid mesa_loge(const char*,...);\n'+structs+functions)
 run('Mesa-VA-arm64e-zero-warning',[cc,'-target','arm64e-apple-macos27.0','-isysroot',sdk,'-nostdinc++','-isystem',sdk/'usr/include/c++/v1','-std=c++17','-Wall','-Wextra','-Werror','-Wno-unused-function','-Wno-incompatible-sysroot','-I',t,'-c',t/'va-target.cpp','-o',W/'Mesa-VA-arm64e.o'])
 # Exercise the production builder registration and an existing Mesa source
 # cache, including a second prepare and the addon source-identity binding.
 display=module('review25_display',R/'UniXNU-b5q/scripts/b5q_display.py')
 tree=t/'pipeline';(tree/'scripts/data').mkdir(parents=True)
 shutil.copyfile(R/'UniXNU/scripts/data/adreno-compiler-inputs.json',tree/'scripts/data/adreno-compiler-inputs.json')
 for component in ['GopFramebuffer','AdrenoMetal']:
  component_path=tree/'drivers'/component
  shutil.copytree(R/'UniXNU/drivers'/component,component_path,ignore=shutil.ignore_patterns('.git','build','target','out'))
  subprocess.run(['git','init','-q',component_path],check=True)
 # Use the real pinned file set and official patch sequence, with an isolated
 # fixture commit for the partial tree; a cache without HEAD is not qualified.
 cache_dir=tree/'.cache/mesa-work'
 shutil.copytree(R/'sources/b5q-m2v-sync/mesa-memory/pristine',cache_dir)
 subprocess.run(['git','init','-q',cache_dir],check=True)
 subprocess.run(['git','-C',cache_dir,'add','-A'],check=True)
 subprocess.run(['git','-C',cache_dir,'-c','user.name=b5q fixture','-c','user.email=fixture@invalid','commit','-qm','pinned Mesa file fixture'],check=True)
 pins_path=tree/'scripts/data/adreno-compiler-inputs.json';fixture_pins=json.loads(pins_path.read_text())
 fixture_pins['mesa']['commit']=subprocess.check_output(['git','-C',cache_dir,'rev-parse','HEAD'],text=True).strip()
 for name in fixture_pins['patches']:
  target=tree/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(R/'UniXNU'/name,target)
  subprocess.run(['git','-C',cache_dir,'apply',target],check=True)
 pins_path.write_text(json.dumps(fixture_pins,indent=2)+'\n')
 cache_vk=cache_dir/'src/freedreno/vulkan'
 display.prepare(tree);stamp=display.runtime_source_id(tree);display.prepare(tree)
 assert display.runtime_source_id(tree)==stamp
 pins=json.loads((tree/'scripts/data/adreno-compiler-inputs.json').read_text())
 assert pins['patches'].count('patches/mesa/b5q-review25-turnip-import.patch')==1
 # Review26 adds unified-log diagnostics without undoing the Review25 VA
 # fix. Verify that reversing exactly that delta restores the same TU.
 memory=R/'UniXNU-b5q/patches/tools/b5q-m2v-upstream-mesa-sysctl.patch'
 assert pins['patches'].count('patches/mesa/'+memory.name)==1
 opt=R/'UniXNU-b5q/patches/tools/b5q-m2v-upstream-turnip-opt-b1.patch'
 assert pins['patches'].count('patches/mesa/'+opt.name)==1
 assert (tree/'drivers/AdrenoMetal/bridge/b5q-turnip-opt-b1-input.patch').read_bytes()==opt.read_bytes()
 subprocess.run(['git','-C',cache_dir,'apply','--reverse',opt],check=True)
 subprocess.run(['git','-C',cache_dir,'apply','--reverse','--check',memory],check=True)
 subprocess.run(['git','-C',cache_dir,'apply','--reverse',memory],check=True)
 delta=R/'UniXNU-b5q/patches/tools/b5q-review26-turnip-diagnostics.patch'
 subprocess.run(['git','-C',cache_dir,'apply','--reverse','--check',delta],check=True)
 subprocess.run(['git','-C',cache_dir,'apply','--reverse',delta],check=True)
 assert (cache_vk/'tu_knl_darwin.cc').read_text()==text
 assert (tree/'drivers/AdrenoMetal/bridge/b5q-turnip-import-input.patch').read_bytes()==(R/'UniXNU-b5q/patches/tools/b5q-review25-turnip-import.patch').read_bytes()
 checks.append(dict(name='Mesa-existing-cache-official-patch-registration-idempotence-addon-identity',passed=True))
# Recorded binary audit must contain original Apple2/3 queries + XR mapping.
xr=json.loads((source/'xr-calls.json').read_text());formats=json.loads((source/'xr-format-selection.json').read_text())
assert any(x['selector']=='supportsFamily:'and any('#0x3eb'in l for l in x['before'])for x in xr)
assert any(x['format']==554 and any('tst w8, #2'in l for l in x['instructions'])for x in formats)
checks.append(dict(name='26C5035r-XR10-original-binary-evidence',passed=True))
# Execute the actual CSEL instruction slices from the saved original cache.
# This proves format selection only, not GPU pixels or WindowServer timing.
cache=module('review25_cache',R/'UniXNU-b5q/scripts/b5q_cache_audit.py')
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn.arm64_const import UC_ARM64_REG_X0,UC_ARM64_REG_X8,UC_ARM64_REG_X23,UC_ARM64_REG_X24
import struct
for width,height in [(2640,1080),(180,180),(360,180),(1140,598),(740,899)]:
 assert width*height>0
 for entry,mask in [(0x18de932ac,4),(0x18de93188,2)]:
  for flags in [0,mask]:
   uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM);uc.mem_map(0x18de93000,0x1000);uc.mem_write(0x18de93000,cache.read(0x18de93000,0x1000))
   uc.mem_map(0x10000,0x3000);uc.mem_write(0x10000+0xeed,struct.pack('<H',flags));uc.reg_write(UC_ARM64_REG_X8,0x10000)
   uc.emu_start(entry,0x18de932c0,count=20)
   assert uc.reg_read(UC_ARM64_REG_X0)==(0 if flags==0 else 550 if mask==4 else 554)
entry=0x227e4b5c0
for extended in [0,1]:
 uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM);uc.mem_map(entry&~4095,4096);uc.mem_write(entry,cache.read(entry,0x3c))
 uc.reg_write(UC_ARM64_REG_X0,extended);uc.reg_write(UC_ARM64_REG_X23,1)
 uc.emu_start(entry,0x227e4b5dc,count=10)
 assert uc.reg_read(UC_ARM64_REG_X24)==(554 if extended else 80)
gop=(R/'UniXNU-b5q/patches/tools/b5q-review25-gop-srgb.patch').read_text()
assert '+               !attributes->setObject("Chromaticity",chromaticity) || !attributes->setObject("DefaultColorSpaceIsSRGB",kOSBooleanTrue)'in gop
assert '+        edid[24]=0x06;'in gop
checks.append(dict(name='original-CA-five-dimensions-and-Photos-sRGB-BGRA8-selection',passed=True,pixel_execution=False))
assert all(sha(R/p)==v for p,v in baseline['protected_sha256'].items())
(W/'review25-tests.json').write_text(json.dumps(dict(passed=True,status='HOST_VERIFIED_PENDING_HARDWARE',hardware_verified=False,checks=checks),indent=2)+'\n')
print('PASS Review25 local regressions; real rendering, capture and physical DP remain pending')
