#!/usr/bin/env python3
"""Exercise the reviewed boot/shutdown/rotation/queue paths from production code."""
from pathlib import Path
import ast,hashlib,importlib.util,json,os,re,subprocess,sys,tempfile,tomllib
R=Path(__file__).resolve().parents[2];W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-mainline-alignment-local')).resolve();W.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'));import b5q_ramblock
checks=[]
def body(s,marker):
 a=s.index(marker);b=s.index('{',a)+1;depth=1
 while depth:depth+=(s[b]=='{')-(s[b]=='}');b+=1
 return s[a:b]
def host(name,code,t):
 p=t/(name+'.cpp');p.write_text(code);exe=p.with_suffix('')
 subprocess.run(['c++','-std=c++17','-O1','-g','-Wall','-Wextra','-Werror','-Wno-unused-parameter','-Wno-misleading-indentation','-Wno-address','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-I',R/'UniXNU-b5q/package',p,'-o',exe],check=True)
 subprocess.run([exe],check=True);checks.append(dict(name=name,passed=True));print('PASS',name,flush=True)
with tempfile.TemporaryDirectory(prefix='mainline-closeout-',dir=W)as td:
 t=Path(td);h=(R/'UniXNU-b5q/package/B5qUfs/B5qDataBlock.h').read_text();u=(R/'UniXNU-b5q/package/B5qUfs/B5qUfs.cpp').read_text()
 assert u.index('b5qNativeStorePowerStart(provider)')<u.index('return; // RamBlock#5')
 assert 'PMinit();'in body(h,'class B5qNativeStorePower:') and 'power->addPowerChild(this)'in h
 assert 'b5q_ufs_shutdown_prepare'not in(R/'UniXNU-b5q/package/B5qPower.cpp').read_text()
 prepared=b5q_ramblock.prepare_source(R/'UniXNU/drivers/RamBlock/NativeRamBlock.cpp',t/'NativeRamBlock.cpp').read_text()
 code=r'''
#include <cassert>
#include <cstdint>
#include <cstddef>
using IOReturn=unsigned;using IOOptionBits=unsigned;
constexpr unsigned kIOReturnSuccess=0,kIOReturnBadArgument=1,kIOReturnNotReady=2,kIOReturnIOError=3,kXferMax=1<<20;
#define OSDeclareDefaultStructors(T)
static bool dataRequested=true,nabu_log_stopping=false;static unsigned dataFlushed=0;
struct{unsigned lun=0;bool poisoned=false;}host;struct{bool poisoned=false;}gHost;
namespace B5qData{enum class Direction{Read,Write,Sync};struct Volume{bool valid=true;uint64_t first=100,blocks=4096;};
static bool absolute(const Volume&v,uint64_t b,uint32_t n,uint64_t&l){if(!n||b>=v.blocks||n>v.blocks-b)return false;l=v.first+b;return true;}}
static B5qData::Volume dataVolume;static unsigned writes=0,syncs=0,acks=0;static bool failSync=false;
static IOReturn hostRead4k(unsigned,uint64_t,unsigned,void*){return 0;}
static IOReturn hostWrite4k(unsigned,uint64_t,unsigned,void*,bool fua){assert(fua);writes++;return 0;}
static IOReturn hostSyncCache(){syncs++;return failSync?3u:0u;}
static void IOLog(const char*,...){}
struct IOService{virtual bool start(IOService*){return true;}void PMinit(){}void PMstop(){}void registerService(){}
 virtual void free(){}virtual void systemWillShutdown(IOOptionBits){assert(nabu_log_stopping);acks++;}};
struct IOPMrootDomain{IOReturn addPowerChild(IOService*){return 0;}};static IOPMrootDomain root;
'''
 code=code.replace('struct IOService{','struct IOPMrootDomain;\nstruct IOService{static IOPMrootDomain *getPMRootDomain();')+'\nIOPMrootDomain*IOService::getPMRootDomain(){return &root;}\n'
 code+=body(h,'static IOReturn dataIo(')+'\n'+body(h,'static IOReturn dataFlush(')+'\n'+body(h,'extern "C" int b5q_ufs_shutdown_status(')+'\n'+body(h,'class B5qNativeStorePower:')+';\n'
 code+='extern int native_ufs_store_sync() __attribute__((weak));\nint native_ufs_store_sync(){return dataFlush()==kIOReturnSuccess;}\nstruct Disk{bool online=true,writeBack=false,direct=true;bool flushStore(bool){return true;}\n'+body(prepared,'  IOReturn doSynchronizeCache()').replace(' override','')+'\n};\n'
 code+=r'''
int main(){uint8_t data[4096]{};Disk disk;B5qNativeStorePower service;IOService provider;
 assert(service.start(&provider));
 assert(dataIo(B5qData::Direction::Write,1,1,data)==0&&writes==1&&b5q_ufs_shutdown_status()==0);
 assert(disk.doSynchronizeCache()==0&&syncs==1&&b5q_ufs_shutdown_status()==1);
 assert(dataIo(B5qData::Direction::Write,2,1,data)==0&&b5q_ufs_shutdown_status()==0);
 service.systemWillShutdown(1);assert(syncs==2&&nabu_log_stopping&&acks==1&&b5q_ufs_shutdown_status()==1);
 failSync=true;service.systemWillShutdown(2);assert(b5q_ufs_shutdown_status()==2&&acks==2);
 disk.online=false;assert(disk.doSynchronizeCache()==kIOReturnNotReady);
 dataRequested=false;assert(b5q_ufs_shutdown_status()==1);
}
'''
 host('native-write-sync-and-power-tree-shutdown',code,t)
 native_store=(R/'UniXNU-b5q/package/B5qUfs/B5qNativeStore.h').read_text()
 code=r'''
#include <cassert>
#include <cstdint>
static bool nativeRoot,explicitFua;static unsigned writeCalls;static int writeResult=1;
static bool PE_parse_boot_argn(const char*,uint32_t *v,unsigned){*v=explicitFua;return explicitFua;}
struct Policy{static bool rootContainer(){return nativeRoot;}
'''+body(prepared,'  static bool fuaRequested()')+r'''
};
extern "C" int native_ufs_store_write(uint64_t b,uint32_t n,const void *p){assert(b==4&&n==2&&p);++writeCalls;return writeResult;}
'''+body(native_store,'extern "C" int native_ufs_store_write_cached(')+r'''
int main(){uint8_t p[8192]{};nativeRoot=true;explicitFua=false;assert(Policy::fuaRequested());
 nativeRoot=false;assert(!Policy::fuaRequested());explicitFua=true;assert(Policy::fuaRequested());
 assert(native_ufs_store_write_cached(4,2,p)==1&&writeCalls==1);writeResult=0;
 assert(native_ufs_store_write_cached(4,2,p)==0&&writeCalls==2);
}
'''
 host('native-forces-FUA-and-optional-write-ABI-propagates-real-IO',code,t)
 transport=(R/'UniXNU-b5q/package/B5qUfs/B5qMainlineTransport.h').read_text()
 code=r'''
#include <cassert>
#include <cstdint>
#include <vector>
#include <memory>
using IOOptionBits=unsigned;
constexpr unsigned kIOMapWriteCombineCache=1,kIOMapAnywhere=2,kIOReturnSuccess=0;
static void *kernel_task=nullptr;
#include "B5qUfs/upstream/RootTransportLayout.h"
static unsigned maxRegion=16,entries=32,gSlotCount=0;static bool listOk=true,regionBOk=true,maskFail=false,attachFail=false,gIrqMode=false;
static uint64_t gSpinTicks=0;static unsigned gSpinUs=200;constexpr unsigned b5qUfsIrq=297,kXferMax=1<<20;
static bool gListUncached=false;static int gEntrySlot[32];
struct IOMemoryMap{void *p;uintptr_t getVirtualAddress(){return uintptr_t(p);}};
struct IOBufferMemoryDescriptor{std::vector<uint32_t> bytes;uint64_t pa;IOBufferMemoryDescriptor(unsigned n):bytes(n/4),pa(0x80000000+uintptr_t(this)%65536){}
 IOMemoryMap*createMappingInTask(void*,unsigned,unsigned);void release(){}};
static std::vector<std::unique_ptr<IOBufferMemoryDescriptor>> allocations;static std::vector<std::unique_ptr<IOMemoryMap>> maps;static std::vector<unsigned> attempts;
IOMemoryMap*IOBufferMemoryDescriptor::createMappingInTask(void*,unsigned,unsigned){maps.emplace_back(new IOMemoryMap{bytes.data()});return maps.back().get();}
struct{uintptr_t hc=0;void*lock=nullptr;IOBufferMemoryDescriptor*memory=nullptr;uint8_t*dma=nullptr;uint64_t physical=0;}host;
struct{uintptr_t hc=0;void*lock=nullptr;uint8_t*virt=nullptr;uint64_t phys=0;}gHost;
static IOBufferMemoryDescriptor *gListDma=nullptr,*gRegionB=nullptr;static IOMemoryMap*gListMap=nullptr;static uint64_t gListPhys=0;
static uint32_t ie=~0u;static uint32_t read32(uintptr_t,unsigned off){return off==0?entries-1:ie;}
static void hostWrite(unsigned off,unsigned value){assert(off==0x24);ie=value;}
static void hostInterrupt(void*){}
static int armcpu_spi_attach(unsigned n,bool,void(*)(void*),void*,void*,void*){assert(n==297);return attachFail?1:0;}
static int armcpu_spi_mask(unsigned n,bool mask){assert(n==297&&!mask);return maskFail?1:0;}
static void nanoseconds_to_absolutetime(uint64_t n,uint64_t *out){*out=n;}
static void IOLog(const char*,...){}
static IOBufferMemoryDescriptor*b5qQueueMemory(unsigned n,unsigned,uint8_t **v,uint64_t*p){
 if(n==kDmaBytes||n==kDmaBytesEightSlots||n==kDmaBytesOneSlot){attempts.push_back(n);unsigned slots=n==kDmaBytes?16:n==kDmaBytesEightSlots?8:1;if(slots>maxRegion)return nullptr;}
 else if(n==4096&&!listOk)return nullptr;else if(n==kRegionBBytes&&!regionBOk)return nullptr;
 allocations.emplace_back(new IOBufferMemoryDescriptor(n));auto*m=allocations.back().get();*v=reinterpret_cast<uint8_t*>(m->bytes.data());*p=m->pa;return m;
}
static void hostSlotGeometry(unsigned index,uint8_t*,unsigned,uint8_t*ucd,uint64_t,uint8_t*data,uint64_t){
 assert(index<32);bool within=false;
 for(auto &m:allocations){auto*b=reinterpret_cast<uint8_t*>(m->bytes.data());auto*e=b+m->bytes.size()*4;
  if(uintptr_t(ucd)>=uintptr_t(b)&&uintptr_t(ucd+kUcdStride)<=uintptr_t(e)&&uintptr_t(data)>=uintptr_t(b)&&uintptr_t(data+kDataMax)<=uintptr_t(e))within=true;}
 assert(within);
}
static void hostSlotGeometryRegionA(unsigned n){for(unsigned s=0;s<n;s++)hostSlotGeometry(s,nullptr,2*s,gHost.virt+ufsSlotUcdOffset(s),0,gHost.virt+ufsSlotDataOffset(s),0);}
static void hostSlotsInit(unsigned n,void*){gSlotCount=n;}
'''
 code+=body(transport,'static bool b5qQueuePrepare()').replace('__asm__ volatile("dsb sy":::"memory");','')+'\n'+body(transport,'static void b5qQueueEnableInterrupt()')+r'''
int main(){
 for(unsigned capacity:{16u,8u,1u,0u})for(bool wc:{false,true}){
  allocations.clear();maps.clear();attempts.clear();host={};gHost={};gSlotCount=0;gListUncached=false;maxRegion=capacity;listOk=wc;regionBOk=true;
  bool ok=b5qQueuePrepare();assert(ok==bool(capacity));if(!ok)continue;
  assert(gSlotCount==(capacity==16&&wc?32:capacity));
  assert(attempts.front()==kDmaBytes);if(capacity<16)assert(attempts[1]==kDmaBytesEightSlots);if(capacity<8)assert(attempts[2]==kDmaBytesOneSlot);
 }
 for(bool fail:{false,true}){ie=~0u;maskFail=fail;gIrqMode=false;b5qQueueEnableInterrupt();assert(ie==(fail?0u:1u)&&gIrqMode==!fail);}
}
'''
 host('actual-UFS-16-8-1-allocation-and-exclusive-IRQ-enable',code,t)
 gop=(R/'UniXNU/drivers/GopFramebuffer/NativeLegacyDisplay.cpp').read_text()
 cpu=body(gop,'        if(displayRotation){\n            const bool encoded=')
 gpu=body(gop,'    void finishGpuSwap(int status)')
 # Run the exact completion call from the actual rotation block and the full
 # GPU completion method. The real copy function is independently ASan-tested.
 completion=cpu[cpu.index('            transferred=true;'):].rsplit('}',1)[0]
 code=r'''
#include <cassert>
#include <cstdint>
static uint64_t now=123;static uint64_t mach_absolute_time(){return now;}
struct OriginalLegacySwapRequest{};
static constexpr int kIOReturnSuccess=0;
static void native_legacy_transfer_observed(int,const OriginalLegacySwapRequest*,unsigned){}
static unsigned native_legacy_early_failures=0;static void native_legacy_gpu_fallback_observed(int){}
struct Display{bool transferred=false,gpuRetired=false,gpuBypass=false;const OriginalLegacySwapRequest *gpuRequest=nullptr;unsigned gpuLength=10;
 uint64_t observed=0;void countFormat(int){}void kickSwapQueue(){}
 void finishTransfer(const OriginalLegacySwapRequest*,bool=false,uint64_t time=0){observed=time;}
 void cpu(const OriginalLegacySwapRequest *request){bool half=false;unsigned length=10;
'''+completion+'\n}\n'+gpu+r'''
};
int main(){OriginalLegacySwapRequest request;Display d;d.cpu(&request);assert(d.observed==now&&d.observed);
 d.observed=0;d.gpuRequest=&request;d.finishGpuSwap(0);assert(d.observed==now&&d.observed);
 d.observed=0;d.gpuRequest=&request;d.finishGpuSwap(1);assert(!d.observed&&d.gpuBypass);
}
'''
 assert 'if(!displayRotation && early==1 && retireSwap(request,true,0))'in gop
 host('rotation-CPU-and-GPU-confirmed-presentation-time',code,t)
 caps=(R/'UniXNU/drivers/AdrenoMetal/bridge/NativeMetalCapabilities.rs').read_text()
 capability=body(caps,'pub fn supports_family(')
 rust=t/'family.rs';rust.write_text(capability+'\nfn main(){for family in [1002,1003]{assert!(!supports_family(family,false));assert!(!supports_family(family,true));}for family in [1001,3001,3002]{assert!(supports_family(family,false));}for family in [2001,2002,3003]{assert!(!supports_family(family,false));assert!(supports_family(family,true));}}\n')
 subprocess.run(['rustc','--edition=2021',rust,'-o',t/'family'],check=True);subprocess.run([t/'family'],check=True)
 checks.append(dict(name='actual-SDR-family-contract-rejects-Apple2-3-preserves-Mac-toggle',passed=True))
 board=tomllib.loads((R/'UniXNU-b5q/board.toml').read_text());policy=(R/'UniXNU-b5q/package/B5qBootPolicy.c').read_text()
 assert board['payload']['text_fixups']==[
  'dyld_shared_cache_arm64e.03,5de1134,08060037,1f2003d5',
  'dyld_shared_cache_arm64e.03,5de63cc,1811981a,f803082a']
 assert 'vmm-hide=adid,fairplayd,fairplaydeviceidentityd,akd 'in policy and 'vmm-hide=WindowServer'not in policy
 assert 'b5q_ufs_shutdown_prepare'not in(R/'UniXNU-b5q/package/B5qPower.cpp').read_text()
 for name,marker in [('b5q-v33b-runtime-repair.patch','unlink('),('b5q-wireless-runtime.patch','vnode_lookup('),('b5q-media-runtime.patch','vnode_lookup(')]:
  text=(R/'UniXNU-b5q/patches/xnu'/name).read_text()
  if name=='b5q-wireless-runtime.patch': text=text[text.index('+b5q_wireless_runtime_prepare('):]
  assert text.index('native == 1')<text.index(marker)
 checks.append(dict(name='native-pre-mount-no-Data-access-and-upstream-BGRA-VMM-policy',passed=True))
(W/'mainline-closeout-tests.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,checks=checks),indent=2)+'\n')
