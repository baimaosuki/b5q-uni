#!/usr/bin/env python3
"""Execute the actual Owner/ScanIo plus real DPU/Presentation end-to-end."""
from pathlib import Path
import subprocess,tempfile
R=Path(__file__).resolve().parents[2]
s=(R/'UniXNU-b5q/package/B5qDpLink.cpp').read_text();start=s.index('struct Owner {');brace=s.index('{',start);depth=0
for at in range(brace,len(s)):
 depth+=(s[at]=='{')-(s[at]=='}')
 if not depth:body=s[start:at+1]+';';break
body=body.replace('asm volatile("dc cvac, %0"::"r"(at):"memory");','cacheCleanLine(at);')
h=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <map>
#include <vector>
#include "B5qDpDma.h"
#include "B5qDpPort.h"
#include "B5qDpPresentation.h"
#include "B5qDpDisplay.h"
#include "B5qDpAux.h"
#include "B5qDpIrq.h"
using B5qDp::Block;
constexpr int kIOReturnSuccess=0,kIODirectionOut=1,kIOServiceSynchronous=1,kIOMapCopybackCache=0x1000;
unsigned cleanLines=0;void cacheCleanLine(uintptr_t at){assert(!(at&63));cleanLines++;}
struct IOLock{bool locked=false;};IOLock *IOLockAlloc(){return new IOLock;}
void IOLockLock(IOLock *l){assert(l&&!l->locked);l->locked=true;}void IOLockUnlock(IOLock *l){assert(l&&l->locked);l->locked=false;}
uint64_t tick=100;uint64_t nowUs(){return tick;}void barrier(){}
template<class...Args>void log(const char *,Args...a){((void)a,...);}
#define IOLog(...) log(__VA_ARGS__)
struct IOService {
 bool attached=false;unsigned refs=1;IOService *parent=nullptr;
 bool init(){return true;}bool attach(IOService *p){parent=p;attached=true;return true;}
 IOService *getProvider(){return parent;}void detach(IOService *){parent=nullptr;attached=false;}
 void setName(const char*){}void retain(){refs++;}void release(){assert(refs);if(!--refs)delete this;}
 void stop(IOService *){}void terminate(unsigned){}void *getWorkLoop(){return this;}static IOService *getPlatform(){static IOService p;return &p;}
};
struct OSMetaClass{static void *preModLoad(const char*){return (void*)1;}static int postModLoad(void*){return 0;}};
struct{const char *name="test";}g_kernel_kmod_info;void b5q_dp_display_static_init(){}
struct PE_Video{uint64_t v_baseAddr=0xb8000000;unsigned v_rowBytes=4320,v_height=2640;};
int PE_current_console(PE_Video *p){*p={};return 0;}
struct OSData{void *p;unsigned bytes;unsigned getLength(){return bytes;}const void *getBytesNoCopy(){return p;}};
B5Q_DP_DMA_STATE firmware;uint32_t ready=1;OSData stateData{&firmware,80},flagData{&ready,4};
int gIODTPlane;
struct IORegistryEntry {static IORegistryEntry *fromPath(const char *,int){static IORegistryEntry c;return &c;}
 OSData *getProperty(const char *name){return !strcmp(name,"b5q-dp-dma-ready")?&flagData:&stateData;}void release(){}
};
#define OSDynamicCast(type,value) static_cast<type*>(value)
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
struct IOMemoryDescriptor{
 std::vector<uint8_t> bytes;bool fail=false;unsigned prepared=0,completed=0;
 uint64_t getLength(){return bytes.size();}int prepare(int){prepared++;return fail?1:0;}void complete(int){completed++;}
 unsigned readBytes(uint64_t at,void *p,unsigned n){if(at>bytes.size()||n>bytes.size()-at)return 0;memcpy(p,bytes.data()+at,n);return n;}
};
void *IOMallocData(unsigned bytes){return malloc(bytes);}void IOFreeData(void *p,unsigned){free(p);}
struct Window {std::vector<uint32_t> memory;volatile uint32_t *va=nullptr;
 bool open(uint64_t,unsigned bytes,unsigned cache){assert(cache==kIOMapCopybackCache);memory.resize(bytes/4);va=memory.data();return true;}
 void close(){va=nullptr;memory.clear();}
};
bool drainOk=true;unsigned publications=0,completedTags=0;B5qDpDisplayConfig displayConfig;
B5qDpFrameCallback irqCallback=nullptr;void *irqContext=nullptr;
bool b5q_dp_irq_start(void *p,B5qDpFrameCallback cb){assert(!irqContext);irqContext=p;irqCallback=cb;return true;}
bool b5q_dp_irq_stop(){if(!drainOk)return false;irqContext=nullptr;irqCallback=nullptr;return true;}
IOService *b5q_dp_display_create(IOService *provider,const B5qDpDisplayConfig *c){assert(provider&&c);displayConfig=*c;publications++;auto *p=new IOService;p->attach(provider);return p;}
IOService *b5q_dp_display_copy_provider(){static IOService provider;provider.retain();return &provider;}
bool b5q_dp_display_disconnect(IOService*){return displayConfig.drain(displayConfig.context);}
void b5q_dp_display_frame(IOService *,uint64_t tag,uint32_t,uint64_t){if(tag)completedTags++;}
struct Hardware{
 void trace(const char*){}
 bool opened=false,mxOwned=false,fault=false,cablePresent=true,vsync=true,resetStuck=false;unsigned wantedReverse=0;struct{unsigned failed=0,last=0;}clock;
 struct{volatile uint32_t *va=nullptr;}sel,en,dpu;std::map<unsigned,uint32_t>regs;
 bool open(bool reverse){opened=true;dpu.va=reinterpret_cast<uint32_t*>(1);wantedReverse=reverse;return true;}bool close(){opened=false;dpu.va=nullptr;return true;}
 bool connected(){return opened&&cablePresent;}
 uint32_t read(B5qDp::Block b,unsigned off){assert(b==B5qDp::Block::Dpu||b==B5qDp::Block::DispCc||b==B5qDp::Block::Phy||b==B5qDp::Block::Aux||b==B5qDp::Block::Ahb);if(b==Block::Dpu&&off>=0x16000&&off<0x1c000&&(off&0xfff)==0x30&&!resetStuck){regs[off]=0;regs[off-0x18]=0;}
  return regs[off];}
 void write(B5qDp::Block b,unsigned off,uint32_t v){assert(b==B5qDp::Block::Dpu);regs[off]=v;}
 void delay(unsigned us){tick+=us;regs[0x3526c]=regs[0x35000]&1;if(vsync&&(regs[0x35000]&1))regs[0x350ac]++;
  if(vsync&&(regs[0x35000]&1))for(unsigned c=0;c<6;c++)regs[B5qDp::DpuResources::ctlBase[c]+0x18]=0;
 }
};
namespace B5qDp {
template<class Io>struct Session {
 Io &io;bool streaming=false,trained=false,auxOn=true;unsigned rate=20,lanes=2,attempts=1,error=0;
 unsigned lastRate=0,lastLanes=0,clockLast=0,videoStage=0;uint8_t trainStatus[6]{};uint32_t auxFailRegs[10]{};bool haveAuxFailRegs=false;
 struct{unsigned failed=0,last=0;}clock,phy;Modes modes;Mode selected{};uint8_t edid[128]{};unsigned edidBytes=128;
 unsigned discoverStep=6,trainError=0;uint8_t dpcd[16]{};
 struct{unsigned revision=0x14,rate=20,lanes=2;bool enhanced=true;}caps;
 struct Controller{Session &s;unsigned failed=0,last=0;void stop(){s.streaming=false;}}controller;
 struct Aux{bool dpcd(bool,unsigned,uint8_t *out,unsigned n){memset(out,0x77,n);out[2]=1;return true;}AuxError error=AuxError::None;unsigned lastStatus=0,transactions=0;}aux;
 explicit Session(Io &i):io(i),controller{*this}{}
 bool stop(){streaming=trained=false;selected={};return true;}
 bool discover(unsigned n,bool){lanes=n;modes={};modes.clear();return modes.advertisedVic(16)&&modes.advertisedVic(97)&&modes.advertisedVic(4);}
 bool train(uint32_t below=0,uint32_t=0){assert(modes.count==2);const auto *m=modes.best(lanes,caps.rate,below);if(!m)return false;selected=*m;trained=true;return true;}
 bool video(){streaming=true;return true;}bool stopVideo(){streaming=false;return true;}
};
}
'''
test=r'''
int main(){unsigned cases=0;assert(B5qDpPool(&firmware,0xb8000000,1080*2640*4,0xb8000000+1080*2640*4));firmware.RetentionStatus=0;
 Owner o;B5qDpPortState port{};port.attached=port.configured=port.hpd=true;port.reverse=0;port.lanes=2;port.pin=8;port.generation=1;
 ready=0;o.update(port);assert(!o.accepted&&!publications);ready=1;tick+=1000000;o.update(port);
 assert(o.accepted&&o.presentation.ready&&o.display&&irqCallback&&publications==1);cases++;
 IOMemoryDescriptor memory;memory.bytes.resize(1920*1080*4);for(unsigned i=0;i<memory.bytes.size();i++)memory.bytes[i]=uint8_t(i);
 for(uint64_t tag=1;tag<=8;tag++){
  assert(displayConfig.present(displayConfig.context,&memory,1920*4,false,tag));
  const auto slot=o.presentation.next;const auto off=(o.presentation.buffers[slot].address-firmware.PoolBase)/4;
  assert(o.pool.va[off]==0x03020100&&o.presentation.pendingTag==tag&&cleanLines);
  o.io.delay(17000);assert(irqCallback);irqCallback(irqContext,o.io.regs[0x350ac],tick);
  assert(!o.presentation.pendingTag&&completedTags==tag&&memory.prepared==tag&&memory.completed==tag);cases++;
 }
 // A partial DMA drain must not release the primary-independent pool or
 // PHY. Retrying the exact physical unplug finishes without stale tags.
 drainOk=false;port.hpd=false;o.update(port);assert(!o.accepted&&o.pool.va&&o.display);cases++;
 drainOk=true;o.update(port);assert(!o.pool.va&&!o.display&&!o.io.opened&&!irqContext);cases++;
 port.hpd=true;port.reverse=1;port.generation++;o.update(port);assert(o.accepted&&o.io.wantedReverse==1&&publications==2);
 assert(displayConfig.present(displayConfig.context,nullptr,0,true,99));o.io.delay(17000);irqCallback(irqContext,o.io.regs[0x350ac],tick);assert(completedTags==9);cases++;
 assert(displayConfig.present(displayConfig.context,&memory,1920*4,false,100));tick+=100000;o.update(port);
 assert(o.accepted&&publications==3&&!o.presentation.pendingTag&&o.session.selected.pixelKHz==148500);cases++;
 // Lose VSYNC while a flip/flush is pending. A reset timeout retains
 // display, mappings, DMA/tag and saved state until a later stop retries.
 const auto resources=o.presentation.dpu.resources;
 assert(displayConfig.present(displayConfig.context,nullptr,0,true,101));
 o.io.vsync=false;o.io.resetStuck=true;const unsigned saved=o.presentation.dpu.savedCount;
 assert(!o.stop()&&o.pool.va&&o.display&&o.presentation.pendingTag==101&&o.presentation.dpu.savedCount==saved);
 o.io.resetStuck=false;assert(o.stop()&&!o.pool.va&&!o.display&&!o.presentation.pendingTag);
 o.io.vsync=true;port.attached=false;o.update(port);port.attached=true;o.update(port);
 assert(o.accepted&&o.presentation.dpu.resources.ctl==resources.ctl&&
  o.presentation.dpu.resources.lm[0]==resources.lm[0]&&o.presentation.dpu.resources.pipe[0]==resources.pipe[0]);cases++;
 assert(o.stop()&&!o.pool.va);delete o.scanLock;
 printf("PASS native DP pipeline %u end-to-end cases:firmwaregate/modefilter/training/realDPU/buffer-copy/IRQ-tag/IOMFB/no-lid/unplug-drain/replug/timeout-retrain ASanUBSan\n",cases);
}
'''
with tempfile.TemporaryDirectory(prefix='b5q-dp-pipeline-')as td:
 t=Path(td);(t/'test.cpp').write_text(h+body+test)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-Wno-missing-field-initializers','-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-I'+str(R/'UniXNU-b5q/package'),str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 subprocess.run([str(t/'test')],check=True)

# The production ABI helpers must consume the default surface exactly once
# across failure rollback, stop and free.
builder=(R/'UniXNU-b5q/scripts/build-b5q-gop-27.py').read_text()
a=builder.index(' bool installDefaultSurface(');b=builder.index(' void installBootDimensions(',a)
methods=builder[a:b].replace("{D['surface_root']}",'64').replace('{{','{').replace('}}','}')
fixture=r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
constexpr unsigned kLegacyDefaultSurface=16,kIODirectionInOut=3;
struct IOMemoryDescriptor{unsigned prepared=0,completed=0;void complete(unsigned){assert(prepared>completed);completed++;}}memory;
struct OSObject{unsigned releases=0;void release(){releases++;}}object,root;
bool refuse=false;
OSObject *native_legacy_default_surface_create(OSObject *r,uint32_t w,uint32_t h){assert(r==&root&&w==1920&&h==1080);if(refuse)return nullptr;memory.prepared++;return &object;}
IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *s){assert(s==&object);return &memory;}
struct Family {unsigned char bytes[128]{};METHODS};
int main(){Family f;OSObject *r=&root;memcpy(f.bytes+64,&r,8);
 refuse=true;assert(!f.installDefaultSurface(1920,1080));f.releaseDefaultSurface();assert(!memory.completed);
 refuse=false;assert(f.installDefaultSurface(1920,1080));assert(f.installDefaultSurface(1920,1080));assert(memory.prepared==1);
 f.releaseDefaultSurface();f.releaseDefaultSurface();assert(memory.completed==1&&object.releases==1);
 assert(f.installDefaultSurface(1920,1080));f.releaseDefaultSurface();assert(memory.prepared==2&&memory.completed==2&&object.releases==2);
 puts("PASS production default-surface install/rollback/stop/free idempotence; balanced wire/complete");
}
'''.replace('METHODS',methods)
with tempfile.TemporaryDirectory(prefix='dp-surface-lifetime-')as td:
 t=Path(td);(t/'test.cpp').write_text(fixture)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined',str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 subprocess.run([t/'test'],check=True)
