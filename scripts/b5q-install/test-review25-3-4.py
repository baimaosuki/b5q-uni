#!/usr/bin/env python3
"""Run actual Sink charge state machine, USB input/descriptor probes and VT metadata parser."""
from pathlib import Path
import hashlib,json,os,subprocess,sys,tempfile,tomllib
R=Path(__file__).resolve().parents[2];W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-review25-3-4-local'));W.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
from b5q_video import prepare
with tempfile.TemporaryDirectory(prefix='b5q-vt-metadata-')as temporary:
 out=Path(temporary);(out/'linux').symlink_to(R/'artifacts/b5q-p4-work/target/generated-video/linux',target_is_directory=True)
 prepare(R/'sources/UniXNU-sheng',R/'sources/UniXNU-sm8550-common/kits/Sm8550Platform',out,fetch=False)
 s=(out/'VtHost.cpp').read_text();start=s.index('void b5qUnknownMessage(');end=s.index('\nvoid failed(',start);unknown=s[start:end]
code=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include <map>
#include "B5qMax77705.h"
#include "B5qUsbHostEvent.h"
#include "B5qDpDpuResources.h"
#include "VtWire.h"
using namespace vtwire;
std::vector<std::string> messages;
template<class... T>void IOLog(const char *format,T... values){char line[512];snprintf(line,sizeof line,format,values...);messages.emplace_back(line);}
UNKNOWN
struct Io{
 uint8_t reg[2][256]{};unsigned operations=0,failAt=0,roleAt=0;std::vector<unsigned>writes;
 Io(){reg[0][0xb3]=0xe0;reg[0][0xb7]=0xa4;reg[0][0xb9]=0xc0;reg[0][0xc0]=0x93;reg[0][0xb2]=4;reg[0][0xc3]=0x60;
  reg[1][0x0a]=0xb1;reg[1][0x08]=0x83;reg[1][0x0d]=0x57;reg[1][0x0c]=1;}
 bool step(){++operations;if(operations==roleAt){reg[1][0x0a]=0x82;reg[1][0x0d]=0x80;}return operations!=failAt;}
 unsigned index(uint8_t a){assert(a==0x69||a==0x25);return a==0x25;}
 bool read(uint8_t a,uint8_t r,uint8_t&v){if(!step())return false;v=reg[index(a)][r];return true;}
 bool write(uint8_t a,uint8_t r,uint8_t v){if(!step())return false;assert(a==0x69&&(r==0xb7||r==0xb9||r==0xc0||r==0xbd||r==0xc2||r==0xc3));
  // Hardware can change CC within the I2C write itself; production must
  // recheck after readback and clear CHG before returning on a changed role.
  reg[index(a)][r]=v;writes.push_back(unsigned(r)<<8|v);return true;}
};
int main(){
 using namespace B5qMax77705;
 Io good;ChargePolicy p;assert(sinkCharge(good,false,p)&&p.eligible&&p.stage==7&&p.inputMa==1500&&p.chargeMa==1500);
 assert(good.reg[0][0xb7]==0xa5&&good.reg[0][0xb9]==0xde&&good.reg[0][0xc0]==0xbb);
 assert((good.writes==std::vector<unsigned>{0xc0bb,0xb9de,0xb7a5}));
 unsigned operations=good.operations;auto writes=good.writes.size();assert(sinkCharge(good,false,p)&&!p.changed&&good.writes.size()==writes);
 for(unsigned cc=0;cc<256;cc++)for(unsigned bc=0;bc<256;bc++){
  Io x;x.reg[1][0x0a]=cc;x.reg[1][0x08]=bc;
  assert(sinkCharge(x,false,p));const bool eligible=(cc&7)==1&&(bc&128);
  assert(p.eligible==eligible);if(!eligible)assert(x.writes.empty());
  else{unsigned reason=0;unsigned current=sinkInputMa(Cable{uint8_t(cc),0,0x57,uint8_t(bc),true},reason);assert(p.inputMa==current&&((x.reg[0][0xc0]&127)+1)*25==current);}
 }
 for(unsigned fail=1;fail<=operations;fail++){Io x;x.failAt=fail;assert(!sinkCharge(x,false,p));if((x.reg[0][0xb7]&15)==5){printf("unsafe failure=%u ops=%u stage=%u\n",fail,x.operations,p.stage);fflush(stdout);assert(false);}}
 for(unsigned role=1;role<=operations;role++){Io x;x.roleAt=role;sinkCharge(x,false,p);if((x.reg[1][0x0a]&7)==2){/* A flip after the final sampled CC is handled by the serialized Source owner. */assert(sinkCharge(x,true,p));assert((x.reg[0][0xb7]&15)!=5);}}
 for(unsigned m:{0u,4u,5u,10u,14u,15u}){Io x;x.reg[0][0xb7]=m;assert(sinkCharge(x,true,p));assert((x.reg[0][0xb7]&15)!=(m==5?5u:99u));if(m!=5)assert(x.writes.empty());}
 {Io x;x.reg[1][0x0b]=2;assert(sinkCharge(x,false,p)&&x.writes.empty());}
 {Io x;x.reg[0][0xb3]=0x80;assert(sinkCharge(x,false,p)&&x.writes.empty());}
 // A nonzero PD message with default current/SDP must stay at500mA.
 {Io x;x.reg[1][0x0a]=0x51;x.reg[1][0x08]=0x81;x.reg[1][0x0c]=0xff;assert(sinkCharge(x,false,p)&&p.inputMa==500);}
 // Source transition from enabled Sink always clears charge before OTG.
 {Io x;x.reg[0][0xb7]=5;assert(otg(x,true,[](unsigned){}));assert((x.reg[0][0xb7]&15)==14);}
 using namespace B5qUsbHostEvent;std::map<uint64_t,uint64_t> ram;
 auto read=[&](uint64_t at,uint64_t &value){auto i=ram.find(at);if(i==ram.end())return false;value=i->second;return true;};
 for(unsigned stride:{32u,64u})for(unsigned type:{11u,12u,13u}){
  ram.clear();ram[0x1000]=0x2000;ram[0x1008]=uint64_t((2u<<24)|(type<<10)|1)<<32;
  for(unsigned i=0;i<3;i++){ram[0x2000+i*stride]=i+1;ram[0x2008+i*stride]=i+9;}
  InputContext c;assert(inputContext(0x1000,stride,2,read,c)&&c.address==0x2000&&c.type==type&&c.ep0[0]==3);
  assert(!inputContext(0x1001,stride,2,read,c));assert(!inputContext(0x1000,stride,1,read,c));
  ram.erase(0x2008+2*stride);assert(!inputContext(0x1000,stride,2,read,c));
 }
 ram.clear();ram[0x3000]=0x0008000001000680ull;ram[0x3008]=uint64_t((2u<<10)|(1u<<6))<<32;
 ram[0x3010]=0x4000;ram[0x3018]=uint64_t(3u<<10)<<32|8u;ram[0x4000]=0x1234567801000112ull;
 for(unsigned rel=0;rel<3;rel++){Event e{};e.type=32;e.slot=2;e.endpoint=1;e.completion=6;e.parameter=0x3000+rel*16;Descriptor8 d;assert(descriptor8(e,read,d)&&d.value==ram[0x4000]&&d.address==0x4000);}
 {Event e{};e.type=32;e.slot=2;e.endpoint=1;e.parameter=0x3000;Descriptor8 d;ram[0x3000]^=1u;assert(!descriptor8(e,read,d));}
 // DPU diagnostic includes the exact retained raw values without writes.
 B5qDp::DpuResources dpu;std::map<unsigned,uint32_t> regs;
 for(unsigned i=0;i<6;i++)regs[dpu.ctlBase[i]+0x64]=0x10+i;
 dpu.inspect([&](unsigned at){return regs[at];});assert(!dpu.choose(1920));unsigned ctls=0;
 dpu.dump([&](unsigned at){return regs[at];},[&](const char*kind,unsigned i,uint32_t,uint32_t,uint32_t,uint32_t value){if(!strcmp(kind,"ctl")){assert(value==0x10+i);ctls++;}});assert(ctls==6);
 // Real VT atom parser: only unknown type/parameter names, no UUID/payload bytes.
 uint8_t message[256]{};Writer writer(message,sizeof message);uint8_t uuid[16]{};writer.header(cc("zzzz"),FlagRequest,uuid,1);writer.s32(cc(",wdt"),356);
 Header header;assert(vtwire::header(message,writer.size,header));
 for(unsigned i=0;i<20;i++)b5qUnknownMessage(header,message,writer.size);
 unsigned messageCount=0,paramCount=0;for(const auto &line:messages){messageCount+=line.find("unknown-message")!=std::string::npos;paramCount+=line.find("key=,wdt")!=std::string::npos;}
 assert(messageCount==16&&paramCount==16);
 puts("PASS production Sink charging65kCC/BC matrix/faults/role-races/masks/readback/OTG safety;dynamic USB contexts+descriptor bytes;DPU raw causes;VT unknown first16 metadata ASanUBSan");
}
'''.replace('UNKNOWN',unknown)
# VtWire uses a cursor named at, not an inferred wire ABI.
code=code.replace('writer.size','writer.size()')
with tempfile.TemporaryDirectory(prefix='b5q-review2534-')as td:
 t=Path(td);(t/'test.cpp').write_text(code)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-Wno-sign-compare','-fsanitize=address,undefined','-O1','-g','-I'+str(R/'UniXNU-b5q/package'),'-I'+str(R/'sources/UniXNU-sheng/drivers/QcomIris/kernel'),str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 subprocess.run([str(t/'test')],check=True)
board=tomllib.loads((R/'UniXNU-b5q/board.toml').read_text());line=' '.join(board['payload']['kernel_args']);assert len(line.encode())<=1023
for n in ['UniXNU-b5q/board.toml','UniXNU-b5q/package/B5qBootPolicy.c']:
 assert (R/n).read_bytes()==subprocess.check_output(['git','show','0e4c56c:'+n],cwd=R)

# Execute the real patched swap-open NOSWAP branch and actual bounded logger.
with tempfile.TemporaryDirectory(prefix='b5q-swap-policy-')as td:
 t=Path(td)
 files=['bsd/vm/vm_compressor_backing_file.c','osfmk/vm/vm_compressor_backing_store.c']
 for n in files:
  p=t/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes((R/'sources/UniXNU/out/feeds/xnu-3199e8bc'/n).read_bytes())
 subprocess.run(['git','init','-q',t],check=True)
 subprocess.run(['git','-C',t,'apply',*[f'--include={n}'for n in files],str(R/'UniXNU-b5q/patches/xnu/b5q-native-vm-volume.patch')],check=True)
 def fn(source,signature):
  a=source.index(signature);b=source.index('{',a)+1;depth=1
  while depth:depth+=(source[b]=='{')-(source[b]=='}');b+=1
  return source[a:b]
 opened=fn((t/files[0]).read_text(),'void\nvm_swapfile_open(')
 diagnostic=fn((t/files[1]).read_text(),'void\nb5q_vm_swap_diagnostic(')
 fixture=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
#define XNU_TARGET_OS_OSX 1
#define MNTK_NOSWAP 0x80u
#define O_CREAT 1
#define O_TRUNC 2
#define O_NOFOLLOW_ANY 4
#define FREAD 8
#define FWRITE 16
#define S_IRUSR 0400
#define S_IWUSR 0200
struct mount{uint32_t mnt_kern_flag;};
struct vnode{struct mount *v_mount;};typedef struct vnode *vnode_t;typedef void *vfs_context_t;
struct mount mount;struct vnode node={&mount};int error,puts,closes,logs;
int vm_num_swap_files=0;bool vm_swapfile_can_be_created=false;
vfs_context_t vfs_context_kernel(void){return 0;}
int vnode_open(const char *path,int flags,int mode,int zero,vnode_t *out,vfs_context_t ctx){assert(path&&flags==31&&mode==0600&&!zero&&!ctx);if(error)return error;*out=&node;return 0;}
void vnode_put(vnode_t v){assert(v==&node);puts++;}
void vm_swapfile_close(uint64_t path,vnode_t v){assert(path&&v==&node);closes++;}
int report(const char *format,...){assert(format);logs++;return 0;}
#define printf report
DIAGNOSTIC
OPEN
#undef printf
int main(void){
 vnode_t v=0;mount.mnt_kern_flag=MNTK_NOSWAP|0x1000;vm_swapfile_open("/System/Volumes/VM/swapfile0",&v);assert(!v&&puts==1&&closes==1&&logs==1);
 error=EROFS;vm_swapfile_open("/System/Volumes/VM/swapfile0",&v);assert(!v&&puts==1&&closes==1);
 error=0;mount.mnt_kern_flag=0x1000;vm_swapfile_open("/System/Volumes/VM/swapfile0",&v);assert(v==&node&&puts==2&&closes==1);
 logs=0;for(unsigned i=0;i<1000;i++)b5q_vm_swap_diagnostic(5,0,0);assert(logs==19);
 puts("PASS actual vm_swapfile_open NOSWAP/EROFS/writable cases and bounded swap logger");
}
'''.replace('DIAGNOSTIC',diagnostic).replace('OPEN',opened).replace('int error,puts,closes,logs;','int error,putCount,closes,logs;').replace('puts++;','putCount++;').replace('puts==','putCount==')
 (t/'test.c').write_text(fixture)
 subprocess.run(['cc','-std=gnu11','-Wall','-Wextra','-Werror','-Wno-format','-fsanitize=address,undefined','-O1',t/'test.c','-o',t/'test'],check=True)
 subprocess.run([t/'test'],check=True)

with tempfile.TemporaryDirectory(prefix='b5q-otg-regression-')as td:
 target=Path(td)/'test'
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-I'+str(R/'UniXNU-b5q/package'),str(R/'tests/b5q-ufs/test-v24-usb.cpp'),'-o',str(target)],check=True)
 subprocess.run([str(target)],check=True)
(W/'review25-3-4-tests.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,board_and_bootpolicy_unchanged=True,kernel_args_bytes=len(line.encode())),indent=2)+'\n')
