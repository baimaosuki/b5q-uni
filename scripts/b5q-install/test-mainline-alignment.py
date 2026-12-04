#!/usr/bin/env python3
"""Execute current mainline production contracts without CI or device access."""
from pathlib import Path
import hashlib,importlib.util,json,os,plistlib,re,subprocess,sys,tempfile,tomllib
R=Path(__file__).resolve().parents[2];W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-mainline-alignment-local')).resolve();W.mkdir(parents=True,exist_ok=True)
checks=[]
def check(name,condition):
 assert condition,name
 checks.append(dict(name=name,passed=True));print('PASS',name,flush=True)
def function(text,signature):
 a=text.index(signature);b=text.index('{',a)+1;d=1
 while d:d+=(text[b]=='{')-(text[b]=='}');b+=1
 return text[a:b]
def host(name,code):
 with tempfile.TemporaryDirectory(prefix=name+'-',dir=W)as td:
  p=Path(td);(p/'test.cpp').write_text(code)
  cmd=['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-I',str(R/'UniXNU-b5q/package'),str(p/'test.cpp'),'-o',str(p/'test')]
  subprocess.run(cmd,check=True);subprocess.run([str(p/'test')],check=True)
 check(name,True)
board=tomllib.loads((R/'UniXNU-b5q/board.toml').read_text())
args=' '.join(board['payload']['kernel_args']).encode()
check('loader-command-line-within-real-1023-byte-limit',len(args)<1023)
check('selected-mainline-checkout',subprocess.check_output(['git','-C',R/'UniXNU','rev-parse','HEAD'],text=True).strip()=='f383c9fad229bee0e9b2161fd05c6eaf78bc858e')
check('workflow-selects-same-mainline', 'ref: f383c9fad229bee0e9b2161fd05c6eaf78bc858e' in (R/'.github/workflows/b5q-p0-p5.yml').read_text())
s=(R/'UniXNU-b5q/package/QcomDwc3.cpp').read_text()
constants='\n'.join(re.findall(r'^constexpr (?:unsigned|uint32_t) k(?:GctlDisableClockGating|Usb2SuspendPhy|Usb2EnableLpm|Usb3SuspendPhy|Guctl2ResetActiveBitLater)\s*=.*?;',s,re.M))
body=function(s,'void restoreHostGlobals() {').replace('    barrier();','    barrier();')
code='''#include <cassert>
#include <cstdint>
#include <cstring>
struct Region{volatile uint32_t *va;};Region gGlobals;static void barrier(){}
'''+constants+'\n'+body+r'''
int main(){
 uint32_t regs[1024],expected[1024];
 gGlobals.va=nullptr;restoreHostGlobals();
 for(uint32_t id:{0x33313130u,0x5533300au,0x5533310au,0x5533330au}){
  for(unsigned i=0;i<1024;i++)regs[i]=0xa55a1234u^(i*0x10201u);
  regs[0x120/4]=id;memcpy(expected,regs,sizeof(regs));
  expected[0x110/4]|=kGctlDisableClockGating;
  expected[0x200/4]=(expected[0x200/4]&~kUsb2SuspendPhy)|kUsb2EnableLpm;expected[0x2c0/4]&=~kUsb3SuspendPhy;
  if((id&0xffff0000u)==0x55330000u&&(id&0xffffu)>=0x310au)expected[0x19c/4]|=kGuctl2ResetActiveBitLater;
  if((id&0xffff0000u)==0x33310000u||((id&0xffff0000u)==0x55330000u&&(id&0xffffu)>=0x290au))expected[0x11c/4]|=1u<<24;
  if((id&0xffff0000u)==0x33310000u||((id&0xffff0000u)==0x55330000u&&(id&0xffffu)>=0x300au))expected[0x11c/4]|=1u<<31;
  gGlobals.va=regs;restoreHostGlobals();assert(!memcmp(regs,expected,sizeof(regs)));
 }
}
'''
code=code.replace('#include <cstring>','#include <cstring>\n#include <initializer_list>')
host('actual-USB-restoration-all-registers-version-guard-ASan-UBSan',code)
check('single-GIC-plus-registered-secondary-bridge','unsigned maxSources=1' in s and 'nub->maxSources=3;' in s and 'hostIrqBridge' in s and 'deliverSource(' in s and 'gHostIrqBridge.noteSources' in s)
provenance=json.loads((R/'UniXNU-b5q/package/B5qUfs/upstream/source.json').read_text())
adapted={x['file']:x for x in provenance.get('adaptations',[])}
for name,digest in provenance['files'].items():
 upstream=subprocess.check_output(['git','-C',R/'UniXNU/drivers/ShengUfs','show',provenance['commit']+':'+name])
 assert hashlib.sha256(upstream).hexdigest()==digest,name
 actual=(R/'UniXNU-b5q/package/B5qUfs/upstream'/name).read_bytes()
 if name in adapted:
  entry=adapted[name];assert hashlib.sha256(actual).hexdigest()==entry['sha256']
  assert hashlib.sha256((R/entry['patch']).read_bytes()).hexdigest()==entry['patch_sha256']
  with tempfile.TemporaryDirectory(dir=W)as td:
   q=Path(td);(q/name).write_bytes(upstream)
   subprocess.run(['git','init','-q',q],check=True)
   subprocess.run(['git','-C',q,'apply',str((R/entry['patch']).resolve())],check=True)
   assert(q/name).read_bytes()==actual
 else:assert actual==upstream,name
check('mainline-UFS-headers-exact-plus-recorded-slot-response-fix',True)
commands=(R/'UniXNU-b5q/package/B5qUfs/upstream/RootCommands.h').read_text()
await_body=function(commands,'static IOReturn hostScsiAwait (')
# Deterministically interleave another slot's diagnostic assignment between
# this response's residual store and validation. Execute the real function.
code=r'''#include <cassert>
#include <cstdint>
using IOReturn=unsigned;
constexpr unsigned kIOReturnSuccess=0,kIOReturnNotReady=1,kRspOffset=0;
struct UfsSlot{unsigned entry;uint8_t *ucd;};
static uint32_t otherResidual;
struct Residual{uint32_t value=0;void operator=(uint32_t){value=otherResidual;}operator uint32_t()const{return value;}};
struct{uint32_t scsi=0,sense=0,result=0;Residual residual;}gRootDiagnostic;
static uint32_t loadBe32(const uint8_t*p){return uint32_t(p[0])<<24|uint32_t(p[1])<<16|uint32_t(p[2])<<8|p[3];}
static IOReturn hostAwait(const UfsSlot&,uint32_t,uint64_t,uint32_t *ocs,const void*,unsigned){*ocs=0;return 0;}
static IOReturn hostResponseHeader(const UfsSlot&,uint8_t,uint8_t,uint8_t){return 0;}
static IOReturn hostProtocolError(unsigned reason){return reason+10;}
'''+await_body+r'''
int main(){uint8_t rsp[512]{};UfsSlot slot{1,rsp};unsigned scsi=0;
 otherResidual=4096;assert(hostScsiAwait(slot,0,4096,0,&scsi)==0&&scsi==0);
 otherResidual=0;rsp[14]=16;assert(hostScsiAwait(slot,0,4096,0,&scsi)==16);
}
'''
host('two-slot-interleaved-diagnostics-cannot-change-response-ASan-UBSan',code)

transport=(R/'UniXNU-b5q/package/B5qUfs/B5qMainlineTransport.h').read_text()
check('no-EL1-SMMU-MMIO-in-storage-adapter',not re.search(r'(?:read32|write32|map)\([^\n]*(?:0x15000000|smmu|S2CR|ContextBank)',transport,re.I))
check('one-pooled-transport-for-root-data-and-journal','submit()' not in (R/'UniXNU-b5q/package/B5qUfs/B5qUfs.cpp').read_text() and 'bzero(host.dma' not in (R/'UniXNU-b5q/package/B5qUfs/B5qLogUfs.h').read_text() and 'hostWrite4k' in (R/'UniXNU-b5q/package/B5qUfs/B5qDataBlock.h').read_text())
check('exact-native-container-and-tail-geometry',board['userdata']['first_lba']==3406336 and board['userdata']['last_lba']==59654134 and (62275574-board['userdata']['last_lba'])*4096==10*2**30 and board['payload']['runtime']['data_bytes']==230379749376)
policy=json.loads((R/'UniXNU-b5q/package/b5q-launchd-lite.json').read_text())
defaults={p:True for k in ('sheng_lite','system','gui','bundled')for p in policy[k]};defaults.update({p:False for p in policy['system_enabled']})
rows=','.join('{'+json.dumps(n)+','+str(v).lower()+'}'for n,v in sorted(defaults.items()))
code='''#include <cassert>
#include <cstddef>
#include <cstdio>
#include <cstring>
struct B5qPolicyDefault{const char *name;bool disabled;};
static const B5qPolicyDefault b5q_policy_defaults[]={'''+rows+'''};
static const char b5q_lite_jobs[]='''+json.dumps((R/'UniXNU-b5q/scripts/b5q-upstream-lite-jobs.txt').read_text().strip())+''';
#include "B5qLaunchdOptions.h"
int main(){char out[8192];size_t bytes=0;
 assert(b5qPolicyOptions(out,sizeof(out),&bytes,"com.apple.foo","com.apple.foo,com.apple.watchdogd",1));
 assert(strstr(out,"<key>com.apple.foo</key><false/>"));
 assert(strstr(out,"<key>com.apple.watchdogd</key><true/>"));
 assert(!strstr(out,"<key>com.apple.watchdogd</key><false/>"));
 assert(!strstr(out,"<key>com.apple.iconservices.iconservicesagent</key>"));
 assert(b5qPolicyOptions(out,sizeof(out),&bytes,"","",2));
 assert(strstr(out,"<key>com.apple.iconservices.iconservicesagent</key><true/>"));
 assert(!b5qPolicyOptions(out,20,&bytes,"","",0));
 assert(!b5qPolicyOptions(out,sizeof(out),&bytes,"bad<&","",0));
 assert(!b5qPolicyOptions(out,sizeof(out),&bytes,"com.apple.foo,","",0));
 assert(!b5qPolicyOptions(out,sizeof(out),&bytes,"","",3));
}
'''
host('dynamic-policy-overrides-validation-watchdog-ASan-UBSan',code)
check('battery-native-raw-external-property','flag("AppleRawExternalConnected",external)' in (R/'UniXNU-b5q/package/B5qDaily.cpp').read_text())
check('no-new-CoreBrightness-runtime-hook','b5q_brightness' not in (R/'UniXNU-b5q/scripts/build-b5q-bluetooth-userspace.py').read_text())
patches=json.loads((R/'UniXNU-b5q/reports/xnu-patch-application.json').read_text())
check('complete-current-XNU-patch-application',patches['result']=='PASS' and bool(patches['patches']) and all(p['result']=='PASS' for p in patches['patches']))
print('INFO XNU patch entries',len(patches['patches']),'(reported, never a fixed gate)',flush=True)
check('native-wireless-and-media-dont-reintroduce-unions',all('native_gpu_addon_mount' not in (R/'UniXNU-b5q/patches/xnu'/p).read_text()for p in ['b5q-wireless-runtime.patch','b5q-media-runtime.patch']))
(W/'mainline-contract-tests.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,checks=checks,kernel_args_bytes=len(args)),indent=2)+'\n')
