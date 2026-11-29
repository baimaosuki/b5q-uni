// SPDX-License-Identifier: BSD-2-Clause-Patent
// Transport adapter for ShengUfs@02a67a79. Queue/UPIU/PRDT/slot algorithms
// come from its production headers, not a parallel board implementation.
// Samsung owns clocks and SMMU: no EL1 SMMU register is read or written here.
#include "RootTransportLayout.h"
#include "TransferPoll.h"
#include "CompletionWait.h"
#include "RootDiagnostics.h"
static UfsRootDiagnostics gRootDiagnostic;
struct MainlineHost {
 uintptr_t hc=0;uint8_t *virt=nullptr;uint64_t phys=0;
 IOLock *lock=nullptr;bool ready=false,poisoned=false;
};
static MainlineHost gHost;
static IOReturn recordTransport(IOReturn result,uint32_t ocs) {
 gRootDiagnostic.result=result;gRootDiagnostic.ocs=ocs;
 if(gHost.poisoned)host.poisoned=true;
 return result;
}
static void cacheCivac(const void *p,size_t bytes) {clean(const_cast<void *>(p),bytes);}
static void cacheInvalidate(const void *p,size_t bytes) {
 __asm__ volatile("dsb sy":::"memory");
 for(uintptr_t at=uintptr_t(p)&~uintptr_t(63),end=uintptr_t(p)+bytes;at<end;at+=64)
  __asm__ volatile("dc ivac, %0"::"r"(at):"memory");
 __asm__ volatile("dsb sy":::"memory");
}
static void hostWrite(unsigned offset,uint32_t value) {write32(gHost.hc,offset,value);}
static uint32_t hostCompletionCount(unsigned);
static bool hostInterruptMode();
static void hostWaitCompletion(unsigned,uint32_t,uint64_t);
static void hostWaitDone(uint64_t) {}
static uint64_t hostDmaAddress(const void *);
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "RootCommands.h"
#pragma clang diagnostic pop
// FDT /soc/ufshc@1d84000 interrupts=<0 0x109 4>: level SPI265,
// ArmCpu API uses the GIC INTID (SPI+32), as the existing b5q USB provider.
extern "C" IOReturn armcpu_spi_attach(uint32_t,bool,void (*)(void *),void *,uint32_t *,uint64_t *);
extern "C" IOReturn armcpu_spi_mask(uint32_t,bool);
extern "C" int get_preemption_level(void);
extern "C" kern_return_t clear_wait(thread_t,wait_result_t);
static constexpr unsigned b5qUfsIrq=265+32;
static bool gIrqMode=false;
static uint64_t gSpinTicks=0;
static uint32_t hostCompletionCount(unsigned slot) {return __atomic_load_n(&gSlotGen[slot],__ATOMIC_ACQUIRE);}
static bool hostInterruptMode() {return gIrqMode&&!gHostPanic;}
static void hostWaitCompletion(unsigned slot,uint32_t seen,uint64_t started) {
 // Same spin-then-sleep decision and arm/recheck as upstream. A timeout
 // bounds a missed interrupt; atomic context always stays in the poll path.
 const bool canBlock=ml_get_interrupts_enabled()&&!ml_at_interrupt_context()&&!get_preemption_level();
 auto step=ufsWaitStep(kUfsWaitSpin,hostInterruptMode(),canBlock,false,mach_absolute_time()-started,gSpinTicks);
 if(step==UfsWaitStep::Spin) {__builtin_arm_wfe();return;}
 if(step==UfsWaitStep::Pause) {IODelay(2);return;}
 assert_wait_timeout((event_t)(uintptr_t)&gSlotGen[slot],THREAD_UNINT,1000,NSEC_PER_USEC);
 if(hostCompletionCount(slot)!=seen)clear_wait(current_thread(),THREAD_AWAKENED);
 else thread_block(THREAD_CONTINUE_NULL);
}
static void hostInterrupt(void *) {
 if(read32(gHost.hc,0x20)&1)hostWrite(0x20,1);
 uint32_t done=__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE)&~read32(gHost.hc,0x58);
 while(done) {
  unsigned entry=unsigned(__builtin_ctz(done));done&=done-1;
  int slot=gEntrySlot[entry];if(slot<0)continue;
  __atomic_add_fetch(&gSlotGen[slot],1,__ATOMIC_RELEASE);
  thread_wakeup((event_t)(uintptr_t)&gSlotGen[slot]);
 }
}
static uint64_t hostDmaAddress(const void *p) {
 // UFS keeps the established firmware identity/bypass mapping. Qualify a
 // kernel-owned wired page, and the controller's actual DMA address width.
 if(!host.reuseSmmu||!gHost.ready)return 0;
 uint64_t physical=ml_vtophys(vm_offset_t(p));
 if(!physical||physical>UINT64_MAX-4096)return 0;
 if(!(read32(gHost.hc,0)&(1u<<24))&&physical+4096>0x100000000ULL)return 0;
 return physical;
}
static IOBufferMemoryDescriptor *b5qQueueMemory(unsigned bytes,IOOptionBits cache,uint8_t **va,uint64_t *pa) {
 auto *memory=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
  IOOptionBits(kIODirectionInOut)|IOOptionBits(kIOMemoryPhysicallyContiguous)|IOOptionBits(kIOMemoryMapperNone)|cache,bytes,4096);
 if(!memory)return nullptr;
 IOByteCount contiguous=0;*va=static_cast<uint8_t *>(memory->getBytesNoCopy());
 *pa=memory->getPhysicalSegment(0,&contiguous,kIOMemoryMapperNone);
 if(!*va||!*pa||(*pa&4095)||contiguous<bytes||*pa>UINT64_MAX-bytes||
   (!(read32(host.hc,0)&(1u<<24))&&*pa+bytes>0x100000000ULL)) {memory->release();return nullptr;}
 bzero(*va,bytes);cacheCivac(*va,bytes);return memory;
}
static IOBufferMemoryDescriptor *gListDma=nullptr,*gRegionB=nullptr;
static IOMemoryMap *gListMap=nullptr;
static uint64_t gListPhys=0;
static bool b5qQueuePrepare() {
 gHost.hc=host.hc;gHost.lock=host.lock;
 unsigned entries=(read32(host.hc,0)&31)+1;
 const unsigned sizes[]={kDmaBytes,kDmaBytesEightSlots,kDmaBytesOneSlot};
 const unsigned counts[]={kRegionSlots,8,1};
 unsigned regionSlots=0;
 for(unsigned attempt=0;attempt<3 && !host.memory;++attempt) {
  if(counts[attempt]>1 && counts[attempt]>(entries+1)/2)continue;
  uint8_t *candidate=nullptr;uint64_t candidatePhys=0;
  auto *memory=b5qQueueMemory(sizes[attempt],0,&candidate,&candidatePhys);
  if(!memory)continue;
  host.memory=memory;host.dma=candidate;host.physical=candidatePhys;
  gHost.virt=candidate;gHost.phys=candidatePhys;regionSlots=counts[attempt];
 }
 if(!host.memory)return false;
 if(regionSlots>(entries+1)/2)regionSlots=(entries+1)/2;
 hostSlotGeometryRegionA(regionSlots);hostSlotsInit(regionSlots,host.lock);
 gListPhys=host.physical;
 // Upstream's WC list is required for all32 entries: a cached list would
 // share completion cache lines between pairs of commands.
 uint8_t *cached=nullptr;uint64_t listPa=0;
 auto *list=b5qQueueMemory(4096,kIOMapWriteCombineCache,&cached,&listPa);
 if(list) {
  auto *mapping=list->createMappingInTask(kernel_task,0,kIOMapAnywhere|kIOMapWriteCombineCache);
  if(mapping) {
   auto *v=reinterpret_cast<uint8_t *>(mapping->getVirtualAddress());
   // WC/device mappings permit aligned element stores, not vector bzero.
   for(unsigned i=0;i<4096/4;++i)reinterpret_cast<volatile uint32_t *>(v)[i]=0;
   __asm__ volatile("dsb sy":::"memory");
   gListDma=list;gListMap=mapping;gListPhys=listPa;
   for(unsigned e=0;e<32;++e)gEntrySlot[e]=-1;
   unsigned total=entries<regionSlots?entries:regionSlots;
   for(unsigned s=0;s<total;++s)hostSlotGeometry(s,v+32*s,s,gHost.virt+ufsSlotUcdOffset(s),gHost.phys+ufsSlotUcdOffset(s),gHost.virt+ufsSlotDataOffset(s),gHost.phys+ufsSlotDataOffset(s));
   gListUncached=true;
   uint8_t *b=nullptr;uint64_t pb=0;
   if(regionSlots>=kRegionSlots && entries>=kSlots && (gRegionB=b5qQueueMemory(kRegionBBytes,0,&b,&pb))) {
    for(unsigned k=0;k<kRegionSlots;++k)hostSlotGeometry(kRegionSlots+k,v+32*(kRegionSlots+k),kRegionSlots+k,
     b+k*kUcdStride,pb+k*kUcdStride,b+kRegionBDataOffset+k*kDataMax,pb+kRegionBDataOffset+k*kDataMax);
    total=kSlots;
   }
   hostSlotsInit(total,host.lock);
  }else list->release();
 }
 nanoseconds_to_absolutetime(uint64_t(gSpinUs)*1000,&gSpinTicks);
 return true;
}
static void b5qQueueEnableInterrupt() {
 if(armcpu_spi_attach(b5qUfsIrq,false,hostInterrupt,nullptr,nullptr,nullptr)!=kIOReturnSuccess)return;
 hostWrite(0x24,1u);
 if(armcpu_spi_mask(b5qUfsIrq,false)!=kIOReturnSuccess){hostWrite(0x24,0u);return;}
 gIrqMode=true;
 IOLog("B5qUfs: upstream queue slots=%u usable=%u irq=%u direct-max=%u WC=%u SMMU=firmware\n",gSlotCount,gSlotCount>1?gSlotCount-1:1,b5qUfsIrq,kXferMax,gListUncached);
}
