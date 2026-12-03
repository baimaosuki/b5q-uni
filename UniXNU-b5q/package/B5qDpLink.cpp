/* SPDX-License-Identifier: GPL-2.0-only */
/* Native b5q DP0 link owner. QcomDwc3's role worker serializes this owner
 * with shared USB/DP combo changes. No apps_smmu MMIO or primary-display
 * bank access; training alone neither enables scanout nor publishes IOMFB. */
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceMemory.h>
#include <kern/clock.h>
#include <mach/mach_time.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include "B5qDpDma.h"
#include "B5qDpDisplay.h"
#include "B5qDpIrq.h"
#include "B5qDpPresentation.h"
#include "AppsSmmuLock.h"
#include "B5qDpDpuResources.h"
#include "B5qDpBoard.h"
#include "B5qDpPort.h"
#include "B5qDpSession.h"
#include "B5qFeatures.h"
#include "B5qMax77705.h"
#include "QcomRpmh.h"
extern "C" bool b5q_usb_cable_state(B5qMax77705::Cable *);
extern kmod_info_t g_kernel_kmod_info;
extern "C" bool b5q_usb_dp_phy_ready(void);
extern "C" void b5q_dp_display_static_init(void) __asm__("__GLOBAL__sub_I_B5qDpDisplay.cpp");
extern "C" IOService *b5q_dp_display_copy_provider();
namespace {
using B5qDp::Block;
void barrier(){asm volatile("dsb sy":::"memory");}
uint64_t nowUs(){uint64_t ns=0;absolutetime_to_nanoseconds(mach_absolute_time(),&ns);return ns/1000;}
struct Window {
 IOMemoryMap *map=nullptr;volatile uint32_t *va=nullptr;
 Window()=default;Window(const Window&)=delete;Window&operator=(const Window&)=delete;
 bool open(uint64_t base,unsigned bytes,IOOptionBits cache=kIOMapInhibitCache){
  if(va)return true;auto *d=IODeviceMemory::withRange(base,bytes);
  map=d?d->map(kIOMapAnywhere|cache):nullptr;OSSafeReleaseNULL(d);
  va=map?reinterpret_cast<volatile uint32_t*>(map->getVirtualAddress()):nullptr;
  if(!va){OSSafeReleaseNULL(map);return false;}return true;
 }
 void close(){va=nullptr;OSSafeReleaseNULL(map);}
 ~Window(){close();}
};
struct Hardware {
 Window dp,phy,disp,gcc,dpu,sel,en,cmd,rsc;
 B5qDp::AuxPins pins;
 uint32_t traceCount=0;
 void trace(const char *name){
  if(__atomic_fetch_add(&traceCount,1u,__ATOMIC_RELAXED)>=128u)return;
  IOLog("B5qDP: trace step=%s\n",name);
 }
 bool opened=false,mxOwned=false,fault=false,cablePresent=false;
 bool dpBusy=false;uint32_t dispPowerSnapshot=0,gccAhbBefore=0,gccAhbAfter=0,gccXoBefore=0,gccXoAfter=0;
 bool dispPowerRead=false;
 unsigned accessFailed=0;uint32_t accessLast=0;
 unsigned wantedReverse=0;uint64_t sampled=0;
 QcomRpmhResource mx{};
 uint64_t nowUs(){return ::nowUs();}
 void delay(unsigned us){if(us>=1000)IOSleep((us+999)/1000);else IODelay(us);}
 bool connected(){
  if(!opened||fault||!cablePresent)return false;
  const uint64_t now=nowUs();
  if(now-sampled>=20000){
   B5qMax77705::Cable cable;sampled=now;
   cablePresent=b5q_usb_cable_state(&cable)&&cable.attached()&&cable.orientation()==int(wantedReverse);
  }
  return cablePresent;
 }
 volatile uint32_t *address(Block b,unsigned off){
  switch(b){
  case Block::Ahb:if(off<0xfc&&dp.va)return dp.va+off/4;break;
  case Block::Aux:if(off<0xc0&&dp.va)return dp.va+(0x200+off)/4;break;
  case Block::Link:if(off<0x770&&dp.va)return dp.va+(0x400+off)/4;break;
  case Block::Pixel:if(off<0x98&&dp.va)return dp.va+(0x1000+off)/4;break;
  case Block::Pll:if(off<0x200&&phy.va)return phy.va+off/4;break;
  case Block::Tx0:if(off<0x200&&phy.va)return phy.va+(0x200+off)/4;break;
  case Block::Tx1:if(off<0x200&&phy.va)return phy.va+(0x600+off)/4;break;
  case Block::Phy:if(off<0x200&&phy.va)return phy.va+(0xa00+off)/4;break;
  case Block::DispCc:if(off<0x10000&&disp.va)return disp.va+off/4;break;
  case Block::Dpu:if(off<0x84000&&dpu.va)return dpu.va+off/4;break;
  default:break;
  }
  fault=true;return nullptr;
 }
 uint32_t read(Block b,unsigned off){auto *p=address(b,off);return p?*p:0;}
 // All offsets below are read-only snapshots from Samsung dp_catalog_v420/
 // dp_pll_4nm and dispcc-kalama. Ownership gates prevent powered-off reads.
 unsigned trainGroups=0,crLogs=0;
 void trainDiagnostic(const char *phase,unsigned rate,unsigned lanes,unsigned voltage,unsigned pre,const uint8_t *status,unsigned error,unsigned owned){
  if(!strcmp(phase,"start"))++trainGroups;
  if(!strcmp(phase,"cr")){
   if(++crLogs>128&&crLogs%256)return;
   IOLog("B5qDP: train-cr rate=%u lanes=%u voltage=%u pre=%u dpcd202=%02x %02x %02x %02x %02x %02x round=%u\n",rate,lanes,voltage,pre,status[0],status[1],status[2],status[3],status[4],status[5],crLogs);return;
  }
  if(trainGroups>32&&trainGroups%128)return;
  IOLog("B5qDP: train-%s rate=%u lanes=%u voltage=%u pre=%u error=%u owned=%x attempt=%u\n",phase,rate,lanes,voltage,pre,error,owned,trainGroups);
  if((owned&1)&&phy.va){
   IOLog("B5qDP: train-phy pll1f8=%08x pll1d0=%08x phy10=%08x phy18=%08x phy1c=%08x phy70=%08x phyc8=%08x phye4=%08x\n",read(Block::Pll,0x1f8),read(Block::Pll,0x1d0),read(Block::Phy,0x10),read(Block::Phy,0x18),read(Block::Phy,0x1c),read(Block::Phy,0x70),read(Block::Phy,0xc8),read(Block::Phy,0xe4));
   for(unsigned index=0;index<2;index++){const Block tx=index?Block::Tx1:Block::Tx0;IOLog("B5qDP: train-tx%u 0c=%08x 14=%08x 20=%08x 3c=%08x 40=%08x\n",tx==Block::Tx0?0u:1u,read(tx,0x0c),read(tx,0x14),read(tx,0x20),read(tx,0x3c),read(tx,0x40));}
  }
  if((owned&4)&&disp.va)IOLog("B5qDP: train-clock cbcr8040=%08x 8048=%08x 8050=%08x 8058=%08x rcg8170=%08x cfg8174=%08x rcg818c=%08x cfg8190=%08x rcg81bc=%08x\n",read(Block::DispCc,0x8040),read(Block::DispCc,0x8048),read(Block::DispCc,0x8050),read(Block::DispCc,0x8058),read(Block::DispCc,0x8170),read(Block::DispCc,0x8174),read(Block::DispCc,0x818c),read(Block::DispCc,0x8190),read(Block::DispCc,0x81bc));
  if((owned&2)&&dp.va)IOLog("B5qDP: train-controller main=%08x state=%08x cfg=%08x pattern=%08x\n",read(Block::Link,0),read(Block::Link,4),read(Block::Link,8),read(Block::Link,0x40));
 }
 void write(Block b,unsigned off,uint32_t value){auto *p=address(b,off);if(p){*p=value;barrier();}}
 volatile uint32_t *gpio(unsigned pin,unsigned off){
  Window *w=pin==pins.select?&sel:pin==pins.enable?&en:nullptr;
  if(!w||!w->va||(off!=0&&off!=4)){fault=true;return nullptr;}return w->va+off/4;
 }
 uint32_t gpioRead(unsigned pin,unsigned off){auto *p=gpio(pin,off);return p?*p:0;}
 void gpioWrite(unsigned pin,unsigned off,uint32_t value){auto *p=gpio(pin,off);if(p){*p=value;barrier();}}
 bool openFailure(const char *step){
  IOLog("B5qDP: stage=hw-open failed step=%s gcc50018=%08x gcc39004=%08x disp9000=%08x dpBusy=%u sel=%08x/%08x en=%08x/%08x\n",
    step,gcc.va?gcc.va[0x50018/4]:0,gcc.va?gcc.va[0x39004/4]:0,dispPowerSnapshot,
    dpBusy,sel.va?sel.va[0]:0,sel.va?sel.va[1]:0,en.va?en.va[0]:0,en.va?en.va[1]:0);
  clockSnapshot();return false;
 }
 void clockSnapshot(){
  IOLog("B5qDP: hw-clocks gcc27004=%08x->%08x gcc27018=%08x->%08x disp9000=%08x read=%u\n",
    gccAhbBefore,gccAhbAfter,gccXoBefore,gccXoAfter,dispPowerSnapshot,dispPowerRead);
  if(dispPowerRead)IOLog("B5qDP: access-clock failed=%x last=%08x disp82e8=%08x cfg82ec=%08x disp80a4=%08x dispa020=%08x dispc004=%08x\n",
    accessFailed,accessLast,disp.va[0x82e8/4],disp.va[0x82ec/4],disp.va[0x80a4/4],disp.va[0xa020/4],disp.va[0xc004/4]);
 }
 bool enableAccessAhb(){
  // Stock disp_cc_mdss_ahb_clk_src is shared with the primary display.
  // Preserve its rate, parent, divider and hardware-control mode. Linux
  // clk_rcg2_force_enable only sets CMD_ROOT_EN when ROOT_OFF is observed.
  accessFailed=0;accessLast=disp.va[0x82e8/4];
  if(accessLast&(1u<<31)){
   disp.va[0x82e8/4]=accessLast|2u;barrier();
   for(unsigned us=0;us<1000;us+=10){accessLast=disp.va[0x82e8/4];if(!(accessLast&(1u<<31)))break;IODelay(10);}
   if(accessLast&(1u<<31)){accessFailed=0x82e8;return false;}
  }
  B5qDp::Clock<Hardware> clock(*this);
  const bool ok=clock.branch(0x80a4);accessFailed=clock.failed;accessLast=clock.last;
  // 0xa020 is MDSS AHB1/INT2, not DP0's access dependency. The real DP0
  // clock list does not name non-GDSC AHB 0xc004 either: observe it only.
  return ok;
 }
 bool enableDispGcc(){
  // Stock gcc-kalama.ko: both use BRANCH_HALT_DELAY (2), not
  // BRANCH_HALT. AHB has HW_CTL bit1; neither checks CLK_OFF.
  gccAhbBefore=gcc.va[0x27004/4];gcc.va[0x27004/4]=gccAhbBefore|1u;barrier();IODelay(50);
  gccAhbAfter=gcc.va[0x27004/4];
  gccXoBefore=gcc.va[0x27018/4];gcc.va[0x27018/4]=gccXoBefore|1u;barrier();IODelay(50);
  gccXoAfter=gcc.va[0x27018/4];
  // Still fail closed on a lost enable write. CLK_OFF is not a status
  // contract for these branches; all DISPCC/DPU accesses remain gated.
  return (gccAhbAfter&1u)&&(gccXoAfter&1u);
 }
 bool prepareAux(bool reverse){
  if(pins.owned&&wantedReverse==unsigned(reverse))return true;
  if(pins.owned&&!pins.end(*this))return false;
  if(!sel.open(0xf100000+180*0x1000,0x1000)||!en.open(0xf100000+183*0x1000,0x1000))return false;
  wantedReverse=reverse;
  const bool ok=pins.begin(*this,reverse);
  IOLog("B5qDP: aux-configure ok=%u rev=%u sel=%08x/%08x en=%08x/%08x in_mismatch=%x\n",
    ok,unsigned(reverse),sel.va?sel.va[0]:0,sel.va?sel.va[1]:0,en.va?en.va[0]:0,en.va?en.va[1]:0,pins.inMismatch);
  return ok;
 }
 bool open(bool reverse){
  dispPowerSnapshot=0;dispPowerRead=false;accessFailed=0;accessLast=0;gccAhbBefore=gccAhbAfter=gccXoBefore=gccXoAfter=0;
  fault=false;sampled=nowUs();cablePresent=true;
  dpBusy=false;
  trace("map");
  if(!dp.open(0xae90000,0x2000)||!phy.open(0x88ea000,0x1000)||
     !disp.open(0xaf00000,0x10000)||!gcc.open(0x100000,0x60000)||
     !dpu.open(0xae00000,0x84000)||!sel.open(0xf100000+180*0x1000,0x1000)||
     !en.open(0xf100000+183*0x1000,0x1000))return openFailure("map");
  // Original DP supplies share USB's already enabled ldoe1/ldoe3/ldof3/
  // ldob5 rails and GCC PHY GDSC. Do not become a second regulator owner.
  trace("gdsc");
  if(!b5q_usb_dp_phy_ready())return openFailure("qmp-clock-reset");
  // Do not read a DISPCC/DPU register while its retained supply is off.
  if(!(gcc.va[0x50018/4]&(1u<<31))||!(gcc.va[0x39004/4]&(1u<<31)))return openFailure("gdsc-usb");
  // gcc-kalama.c critical DISP AHB/XO branches. Set no GDSC or
  // primary display timing; fail closed if the retained domains are off.
  if(!enableDispGcc())return openFailure("disp-gcc-clock");
  dispPowerSnapshot=disp.va[0x9000/4];dispPowerRead=true;
  if(!(gcc.va[0x50018/4]&(1u<<31))||!(gcc.va[0x39004/4]&(1u<<31))||
     !(dispPowerSnapshot&(1u<<31)))return openFailure("gdsc");
  if(!enableAccessAhb())return openFailure("disp-ahb-clock");
  trace("dpu-inspect");
  B5qDp::DpuResources resources;resources.inspect([&](unsigned off){return dpu.va[off/4];});
  dpBusy=resources.dpBusy;if(dpBusy)return openFailure("dpu-busy");
  // Original secdp_power_set_gpio, no aux-sel-inv/redriver on b5q:
  // first isolate active-low AUX enable, set CC polarity, then enable.
  trace("aux-gpio");
  if(!prepareAux(reverse))return openFailure("aux-gpio");opened=true;
  IOLog("B5qDP: stage=hw-open ok rev=%u sel=%08x/%08x en=%08x/%08x in_mismatch=%x\n",
    reverse,sel.va?sel.va[0]:0,sel.va?sel.va[1]:0,en.va?en.va[0]:0,en.va?en.va[1]:0,pins.inMismatch);
  clockSnapshot();
  return true;
 }
 bool voteMx(uint32_t value){
  if(!rsc.va)return false;const QcomRscLayout layout=qcom_rsc_layout(rsc.va[0]);
  AppsSmmuLock guard;if(!guard.ready())return false;
  constexpr unsigned tcs=2,base=0xd00;QcomRpmhWrite writes[16];
  // rpmh-rsc.c: STATUS==0 means busy. USB's initial rail programming
  // precedes this role worker. Never overwrite an unfinished transaction,
  // including our own timed-out vote; later stop/retry can reap it.
  if(!rsc.va[(base+layout.tcs_stride*tcs+layout.status)/4]){
   IOLog("B5qDP: mx TCS2 busy retained\n");return false;
  }
  if(rsc.va[(base+layout.irq_status)/4]&(1u<<tcs)){
   const unsigned count=qcom_rpmh_finish(&layout,tcs,writes,16);
   for(unsigned i=0;i<count;i++)rsc.va[(base+writes[i].offset)/4]=writes[i].value;
   barrier();
  }
  const unsigned n=qcom_rpmh_active_request(&layout,tcs,&mx.address,&value,1,writes,16);
  if(!n)return false;
  rsc.va[base/4]|=1u<<tcs;barrier();
  for(unsigned i=0;i<n;i++){rsc.va[(base+writes[i].offset)/4]=writes[i].value;barrier();}
  const uint64_t start=nowUs();uint32_t status=0;
  do{status=rsc.va[(base+layout.irq_status)/4];if(status&(1u<<tcs))break;IODelay(10);}while(nowUs()-start<20000);
  const bool done=status&(1u<<tcs);
  if(done){
   const unsigned end=qcom_rpmh_finish(&layout,tcs,writes,16);
   for(unsigned i=0;i<end;i++)rsc.va[(base+writes[i].offset)/4]=writes[i].value;
   barrier();
  }
  IOLog("B5qDP: mx index=%u completion=%u irq=%08x\n",value,done,status);return done;
 }
 bool prepareRate(unsigned rate){
  if(rate!=30)return finishRates();
  if(mxOwned)return true;
  if(!cmd.open(0x81c60000,0x20000)||!rsc.open(0x17a20000,0x10000))return false;
  auto *copy=static_cast<uint8_t*>(IOMallocData(0x20000));if(!copy)return false;
  for(unsigned i=0;i<0x20000;i+=4){const uint32_t v=cmd.va[i/4];memcpy(copy+i,&v,4);}
  bool ok=!qcom_cmd_db_find(copy,0x20000,"mx.lvl",&mx);IOFreeData(copy,0x20000);
  uint32_t index=0;
  // Samsung b5q qcom,pll-supply-entry: vdd_mx minimum0x180. ARC needs
  // the real cmd-db level index, not raw384 written as an index.
  ok=ok&&!qcom_rpmh_level_index(&mx,0x180,&index)&&index<mx.level_count&&mx.levels[index]>=0x180;
  if(!ok)return false;
  // A completion timeout still leaves ownership uncertain. Retain it
  // until an explicit zero vote succeeds during bounded stop/retry.
  mxOwned=true;return voteMx(index);
 }
 bool finishRates(){if(!mxOwned)return true;if(!voteMx(0))return false;mxOwned=false;return true;}
 bool close(bool keepAux=false){
  if(mxOwned)return false;
  if(!keepAux&&!pins.end(*this))return false;
  opened=cablePresent=false;
  dp.close();phy.close();disp.close();gcc.close();dpu.close();cmd.close();rsc.close();
  if(!keepAux){sel.close();en.close();}return true;
 }
};
struct Owner {
 Hardware io;B5qDp::Session<Hardware> session;uint32_t generation=0;
 uint64_t retryAt=0;bool accepted=false;
 uint32_t unstableRates=0;unsigned retryFailures=0,stopFailures=0;
 B5qDpPortState observed{};bool haveObserved=false;
 B5Q_DP_DMA_STATE dma{};Window pool;
 IOLock *scanLock=nullptr;IOService *display=nullptr,*provider=nullptr;
 // Owner is heap allocated. Keep the 1KiB EDID config off the worker's
 // kernel stack; display_create synchronously copies this configuration.
 B5qDpDisplayConfig displayConfig{};
 B5qDp::Presentation presentation;uint32_t scanClosing=1;uint64_t frameCount=0,presentCalls=0;
 struct Transfer {IOMemoryDescriptor *memory;uint64_t stride;};
 struct ScanIo {
  Owner &owner;
  uint32_t read(unsigned off){return owner.io.read(Block::Dpu,off);}
  void write(unsigned off,uint32_t value){owner.io.write(Block::Dpu,off,value);}
  void barrier(){::barrier();}void delay(unsigned us){owner.io.delay(us);}
  void dpuDiagnostic(const char *step,const B5qDp::Dpu &d){
   const uint32_t ctl=d.resources.ctlBase[d.resources.ctl];
   IOLog("B5qDP: quiesce=retained step=%s ctl=%u flush=%08x reset=%08x timing=%08x status=%08x saved=%u started=%u pending=%u count=%u workLoop=%p\n",
    step,d.resources.ctl,read(ctl+0x18),read(ctl+0x30),read(0x35000),read(0x3526c),
    d.savedCount,d.started,d.pending,d.stopFailures,owner.display?owner.display->getWorkLoop():nullptr);
  }
  uint64_t nowUs(){return ::nowUs();}
  bool dmaAllowed(uint64_t address,uint64_t bytes){
   return B5qDpPoolValid(&owner.dma)&&owner.pool.va&&address>=owner.dma.PoolBase&&
    address<=owner.dma.PoolBase+owner.dma.PoolBytes&&bytes<=owner.dma.PoolBase+owner.dma.PoolBytes-address;
  }
  bool fill(const B5qDp::ScanoutBuffer &b,uint64_t bytes){
   if(!dmaAllowed(b.address,bytes))return false;
   volatile uint32_t *out=owner.pool.va+(b.address-owner.dma.PoolBase)/4;
   for(uint64_t i=0;i<bytes/4;i++)out[i]=0xff000000;return true;
  }
  bool clean(const B5qDp::ScanoutBuffer &b,uint64_t bytes){
   if(!dmaAllowed(b.address,bytes))return false;
   const uintptr_t start=reinterpret_cast<uintptr_t>(owner.pool.va)+(b.address-owner.dma.PoolBase);
   for(uintptr_t at=start&~uintptr_t(63);at<start+bytes;at+=64)asm volatile("dc cvac, %0"::"r"(at):"memory");
   barrier();return true; // Explicit clean for the retained display domain.
  }
  bool copy(const B5qDp::ScanoutBuffer &b,const void *source,const B5qDp::Mode &m,unsigned stride){
   const auto &t=*static_cast<const Transfer*>(source);
   if(!t.memory||t.stride<uint64_t(m.width)*4||t.stride>UINT64_MAX/m.height||
      t.stride*m.height>t.memory->getLength()||!dmaAllowed(b.address,uint64_t(stride)*m.height))return false;
   // Descriptor readBytes may use wide/unaligned stores. Stage one normal
   // RAM row, then scalar-store pixels into the uncached scanout mapping.
   auto *row=static_cast<uint32_t*>(IOMallocData(m.width*4));if(!row)return false;
   bool ok=t.memory->prepare(kIODirectionOut)==kIOReturnSuccess;
   const bool prepared=ok;
   for(unsigned y=0;ok&&y<m.height;y++){
    ok=t.memory->readBytes(uint64_t(y)*t.stride,row,m.width*4)==m.width*4;
    if(ok){volatile uint32_t *out=owner.pool.va+(b.address-owner.dma.PoolBase+uint64_t(y)*stride)/4;
     for(unsigned x=0;x<m.width;x++)out[x]=row[x];}
   }
   if(prepared)t.memory->complete(kIODirectionOut);IOFreeData(row,m.width*4);return ok;
  }
  bool arm(B5qDp::Presentation *){return b5q_dp_irq_start(&owner,Owner::frame);}
  bool disarm(){return b5q_dp_irq_stop();}
  bool video(){return owner.session.video();}
  bool stopVideo(){return owner.session.stopVideo();}
  void notify(uint32_t,uint64_t){}
 } scan{*this};
 Owner():session(io){}
 static void frame(void *context,uint32_t counter,uint64_t timestamp){
  auto &self=*static_cast<Owner*>(context);if(__atomic_load_n(&self.scanClosing,__ATOMIC_ACQUIRE))return;
  IOLockLock(self.scanLock);
  const uint64_t tag=self.presentation.frame(self.scan,counter,timestamp);
  IOService *target=self.display;if(target)target->retain();
  if(++self.frameCount<=3||self.frameCount%600==0)IOLog("B5qDP: vsync frame=%u total=%llu tag=%llu\n",counter,self.frameCount,tag);
  IOLockUnlock(self.scanLock);
  if(target){b5q_dp_display_frame(target,tag,counter,timestamp);target->release();}
 }
 static bool present(void *context,IOMemoryDescriptor *memory,uint64_t stride,bool blank,uint64_t tag){
  auto &self=*static_cast<Owner*>(context);if(__atomic_load_n(&self.scanClosing,__ATOMIC_ACQUIRE))return false;
  Transfer transfer{memory,stride};IOLockLock(self.scanLock);
  const bool ok=!__atomic_load_n(&self.scanClosing,__ATOMIC_ACQUIRE)&&self.presentation.offer(self.scan,tag,&transfer,blank);
  if(++self.presentCalls<=3)IOLog("B5qDP: present #%llu ok=%u blank=%u stride=%llu tag=%llu\n",
    self.presentCalls,ok,blank,(unsigned long long)stride,(unsigned long long)tag);
  IOLockUnlock(self.scanLock);return ok;
 }
 static bool drain(void *context){
  auto &self=*static_cast<Owner*>(context);__atomic_store_n(&self.scanClosing,1u,__ATOMIC_RELEASE);
  // Never hold scanLock while waiting for the IRQ worker: it may be
  // waiting on that lock or entering the IOMFB work loop.
  if(!b5q_dp_irq_stop())return false;
  if(!self.scanLock)return true;
  IOLockLock(self.scanLock);uint64_t cancelled=0;const bool ok=self.presentation.stop(self.scan,cancelled);
  IOLockUnlock(self.scanLock);
  if(cancelled)IOLog("B5qDP: cancelled flip tag=%llu\n",cancelled);return ok;
 }
 bool poolReady(){
  if(!scanLock)scanLock=IOLockAlloc();if(!scanLock){
   IOLog("B5qDP: stage=pool-ready failed ready=0 valid=0 pe_rc=-1 pe_base=0 dma_base=0 row=0 h=0 reason=lock\n");return false;}
  auto *chosen=IORegistryEntry::fromPath("/chosen",gIODTPlane);
  auto *flag=chosen?OSDynamicCast(OSData,chosen->getProperty("b5q-dp-dma-ready")):nullptr;
  auto *state=chosen?OSDynamicCast(OSData,chosen->getProperty("b5q-dp-dma-state")):nullptr;
  uint32_t ready=0;dma={};
  if(flag&&flag->getLength()==4)memcpy(&ready,flag->getBytesNoCopy(),4);
  if(state&&state->getLength()==sizeof(dma))memcpy(&dma,state->getBytesNoCopy(),sizeof(dma));
  OSSafeReleaseNULL(chosen);
  IOLog("B5qDP: dma-ready=%u primary=%llx..%llx pool=%llx+%llx prepare=%llx retain=%llx\n",
        ready,dma.FrameBufferBase,dma.PrimaryEnd,dma.PoolBase,dma.PoolBytes,dma.PrepareStatus,dma.RetentionStatus);
  PE_Video primary{};
  const bool valid=B5qDpPoolValid(&dma);
  const int pe_rc=ready==1&&valid?PE_current_console(&primary):-1;
  const bool ok=ready==1&&valid&&!pe_rc&&
   primary.v_baseAddr==dma.FrameBufferBase&&primary.v_rowBytes&&primary.v_height&&
   uint64_t(primary.v_rowBytes)*primary.v_height<=dma.PrimaryEnd-dma.FrameBufferBase&&
   pool.open(dma.PoolBase,unsigned(dma.PoolBytes),kIOMapCopybackCache);
  if(!ok)IOLog("B5qDP: stage=pool-ready failed ready=%u valid=%u pe_rc=%d pe_base=%llx dma_base=%llx row=%lu h=%lu reason=%s\n",
   ready,valid,pe_rc,uint64_t(primary.v_baseAddr),dma.FrameBufferBase,
   (unsigned long)primary.v_rowBytes,(unsigned long)primary.v_height,
   ready!=1?"handoff":!valid?"pool-invalid":pe_rc?"console":primary.v_baseAddr!=dma.FrameBufferBase?"console-base":
   !primary.v_rowBytes||!primary.v_height?"console-size":
   uint64_t(primary.v_rowBytes)*primary.v_height>dma.PrimaryEnd-dma.FrameBufferBase?"console-range":"map");
  return ok;
 }
 bool startDisplay(){
  io.trace("scanout");
  const B5qDp::Mode selectedMode=session.selected;
  const auto &m=selectedMode;const unsigned stride=B5qDp::Modes::scanoutStride(m);
  const uint64_t slot=B5qDp::Modes::scanoutSlot(m);
  const uint32_t intfFrameBefore=io.read(Block::Dpu,0x350ac);
  auto failure=[&](const char *step){
   IOLog("B5qDP: stage=scanout failed step=%s width=%u height=%u slot=%llu halfPool=%llu dpuActive=%u\n",
     step,m.width,m.height,slot,dma.PoolBytes/2,presentation.dpu.active);return false;};
  B5qDp::DpuResources r;r.inspect([&](unsigned off){return io.read(Block::Dpu,off);});
  if(!r.choose(m.width)){
   static unsigned failures;const unsigned n=++failures;
   if(n<=4||!(n%128)){
    IOLog("B5qDP: dpu-busy dpBusy=%u usedCtl=%02x usedLm=%02x usedPipe=%03x usedPp=%02x usedMerge=%x count=%u read-again=1\n",r.dpBusy,r.mask(r.usedCtl),r.mask(r.usedLm),r.mask(r.usedPipe),r.mask(r.usedPp),r.mask(r.usedMerge),n);
    r.dump([&](unsigned off){return io.read(Block::Dpu,off);},[](const char *kind,unsigned index,uint32_t a,uint32_t b,uint32_t c,uint32_t d){
     IOLog("B5qDP: dpu-busy-raw kind=%s index=%u raw=%08x:%08x:%08x:%08x\n",kind,index,a,b,c,d);
    });
   }
   return failure("dpu-choose");
  }
  IOLog("B5qDP: dpu-resources ctl=%u lm0=%u lm1=%u pipe0=%u pipe1=%u count=%u\n",
    r.ctl,r.lm[0],r.lm[1],r.pipe[0],r.pipe[1],r.count);
  if(slot>dma.PoolBytes/2)return failure("pool-slot");
  const B5qDp::ScanoutBuffer buffers[2]={{dma.PoolBase,slot},{dma.PoolBase+slot,slot}};
  IOLockLock(scanLock);__atomic_store_n(&scanClosing,0u,__ATOMIC_RELEASE);
  const bool started=presentation.begin(scan,r,m,buffers,stride);IOLockUnlock(scanLock);
  IOLog("B5qDP: scanout-frames begin=%u after=%u timing=%08x status=%08x started=%u\n",intfFrameBefore,io.read(Block::Dpu,0x350ac),io.read(Block::Dpu,0x35000),io.read(Block::Dpu,0x3526c),started);
  if(!started){
   IOLog("B5qDP: scanout-detail video_stage=%u clk_failed=%u clk_last=%08x ctrl_failed=%u ctrl_last=%08x streaming=%u\n",
    session.videoStage,session.clock.failed,session.clockLast,session.controller.failed,session.controller.last,session.streaming);
   failure("presentation-begin");drain(this);return false;}
  provider=b5q_dp_display_copy_provider();if(!provider)return failure("provider");
  auto &config=displayConfig;config.mode=m;config.edidBytes=session.edidBytes;
  memcpy(config.edid,session.edid,config.edidBytes);config.context=this;config.present=present;config.drain=drain;
  io.trace("iomfb");
  IOService *next=b5q_dp_display_create(provider,&config);
  IOLockLock(scanLock);display=next;IOLockUnlock(scanLock);
  IOLog("B5qDP: iomfb-create ok=%u provider=%p display=%p\n",display!=nullptr,provider,display);
  IOLog("B5qDP: iomfb-frames begin=%u after=%u timing=%08x status=%08x\n",intfFrameBefore,io.read(Block::Dpu,0x350ac),io.read(Block::Dpu,0x35000),io.read(Block::Dpu,0x3526c));
  if(!display)return failure("iomfb-create");
  return true;
 }
 bool stopFailed(const char *step){
  const unsigned n=++stopFailures;
  if(n<=4||!(n%128)){
   const auto &d=presentation.dpu;
   const bool mapped=io.opened&&io.dpu.va;
   const bool owned=mapped&&d.active&&d.resources.ctl<d.resources.ctls;
   const uint32_t ctl=owned?d.resources.ctlBase[d.resources.ctl]:0;
   IOLog("B5qDP: stop=retained step=%s ctl=%u flush=%08x reset=%08x timing=%08x status=%08x clock=%x mx=%u count=%u workLoop=%p\n",
    step,owned?d.resources.ctl:d.resources.ctls,owned?scan.read(ctl+0x18):0,owned?scan.read(ctl+0x30):0,
    mapped?scan.read(0x35000):0,mapped?scan.read(0x3526c):0,session.clock.failed,io.mxOwned,n,
    display?display->getWorkLoop():nullptr);
  }
  return false;
 }
 bool stop(bool keepAux=false){
  accepted=false;
  if(display&&!b5q_dp_display_disconnect(display))return stopFailed("display-disconnect");
  if(!display&&!drain(this))return stopFailed("scanout-drain");
  if(display){display->release();display=nullptr;}
  // The registered offline framebuffer persists with its open user clients.
  OSSafeReleaseNULL(provider);
  if(!session.stop())return stopFailed("session");
  pool.close();dma={};
  if(!io.close(keepAux))return stopFailed("hardware-close");
  stopFailures=0;return true;
 }
 void retry(){
  if(retryFailures<3)++retryFailures;
  const unsigned seconds=retryFailures==1?1:retryFailures==2?2:5;
  retryAt=nowUs()+uint64_t(seconds)*1000000;
 }
 void update(const B5qDpPortState &p){
  // Remember online losses across HPD pulses, but reset for a new cable.
  // Session::train exhausts rates for a mode before lowering resolution.
  if(!p.attached||(haveObserved&&(observed.generation!=p.generation||observed.reverse!=p.reverse))){
   unstableRates=0;retryFailures=0;retryAt=0;
  }
  if(!haveObserved||observed.attached!=p.attached||observed.configured!=p.configured||observed.hpd!=p.hpd||
     observed.hpdIrq!=p.hpdIrq||observed.lanes!=p.lanes||observed.pin!=p.pin||observed.reverse!=p.reverse||
     observed.phase!=p.phase||observed.error!=p.error||observed.generation!=p.generation){
   IOLog("B5qDP: port phase=%u err=%u att=%u cfg=%u hpd=%u irq=%u lanes=%u pin=%02x rev=%d gen=%u\n",
    p.phase,p.error,p.attached,p.configured,p.hpd,p.hpdIrq,p.lanes,p.pin,p.reverse,p.generation);
   observed=p;haveObserved=true;
  }
  if(!p.attached||!p.configured||p.reverse<0||p.reverse>1||(p.lanes!=2&&p.lanes!=4)){
   stop();retryAt=0;return;
  }
  if(!p.hpd){
   // Samsung dp_usbpd.configure -> dp_display_host_init -> dp_power_init
   // enables AUX/SBU GPIO before checking HPD (dp_display.c:2545).
   // Own only the two GPIO windows here; no DPU/PHY/PLL or fake HPD.
   if((io.opened||accepted||display)&&!stop(true))return;
   if(nowUs()<retryAt)return;
   if(!io.prepareAux(p.reverse!=0)){retry();return;}
   retryAt=0;return;
  }
  if(accepted&&generation==p.generation&&io.wantedReverse==unsigned(p.reverse)){
   IOLockLock(scanLock);const bool stalled=presentation.timedOut(scan);IOLockUnlock(scanLock);
   uint8_t status[6]{};const bool connected=io.connected();
   const bool auxOk=connected&&session.aux.dpcd(true,0x202,status,6);
   bool healthy=auxOk&&(status[2]&1);
   for(unsigned lane=0;lane<session.lanes;lane++)healthy=healthy&&((status[lane/2]>>(4*(lane&1)))&7)==7;
   if(healthy&&!stalled){if(!p.hpdIrq)return;}
   else{
    if(session.rate==6||session.rate==10||session.rate==20||session.rate==30)unstableRates|=1u<<session.rate;
    IOLog("B5qDP: link-status lost connected=%u stalled=%u aux=%u aux_ok=%u dpcd202=%02x %02x %02x %02x %02x %02x retry_rates=%08x same_mode=%ux%u\n",
     connected,stalled,unsigned(session.aux.error),auxOk,status[0],status[1],status[2],status[3],status[4],status[5],unstableRates,session.selected.width,session.selected.height);
   }
  }
  if(nowUs()<retryAt)return;
  // Configure owns AUX until detach/unconfigure. Quiesce the link without
  // toggling GPIO183 across HPD rise or same-cable retraining.
  if(!stop(true)){retry();return;}
  if(!poolReady()){io.close();retry();return;}
  if(!io.open(p.reverse!=0)){io.close();retry();return;}
  const bool discovered=session.discover(p.lanes,p.reverse!=0);
  IOLog("B5qDP: discover ok=%u step=%u err=%u aux=%u aux_sts=%08x aux_tx=%u rev=%02x rate=%u lanes=%u enh=%u edid=%u dpcd=%02x %02x %02x %02x %02x %02x %02x %02x\n",
   discovered,session.discoverStep,unsigned(session.error),unsigned(session.aux.error),session.aux.lastStatus,session.aux.transactions,
   session.caps.revision,session.caps.rate,session.caps.lanes,session.caps.enhanced,session.edidBytes,
   session.dpcd[0],session.dpcd[1],session.dpcd[2],session.dpcd[3],session.dpcd[4],session.dpcd[5],session.dpcd[6],session.dpcd[7]);
  if(!discovered||session.aux.error!=B5qDp::AuxError::None){
   const uint32_t *f=session.auxFailRegs;
   IOLog("B5qDP: aux-dump ahb0=%08x ahb20=%08x aux30=%08x aux38=%08x aux50=%08x aux54=%08x aux58=%08x disp8058=%08x disp81bc=%08x phy_sts=%08x sel=%08x/%08x en=%08x/%08x\n",
    session.haveAuxFailRegs?f[0]:io.read(Block::Ahb,0x00),session.haveAuxFailRegs?f[1]:io.read(Block::Ahb,0x20),
    session.haveAuxFailRegs?f[2]:io.read(Block::Aux,0x30),session.haveAuxFailRegs?f[3]:io.read(Block::Aux,0x38),
    session.haveAuxFailRegs?f[4]:io.read(Block::Aux,0x50),session.haveAuxFailRegs?f[5]:io.read(Block::Aux,0x54),
    session.haveAuxFailRegs?f[6]:io.read(Block::Aux,0x58),session.haveAuxFailRegs?f[7]:io.read(Block::DispCc,0x8058),
    session.haveAuxFailRegs?f[8]:io.read(Block::DispCc,0x81bc),session.haveAuxFailRegs?f[9]:io.read(Block::Phy,0xe4),
    io.sel.va?io.sel.va[0]:0,io.sel.va?io.sel.va[1]:0,io.en.va?io.en.va[0]:0,io.en.va?io.en.va[1]:0);
  }
  if(discovered){
   IOLog("B5qDP: edid0-15=%02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x\n",
    session.edid[0],session.edid[1],session.edid[2],session.edid[3],session.edid[4],session.edid[5],session.edid[6],session.edid[7],
    session.edid[8],session.edid[9],session.edid[10],session.edid[11],session.edid[12],session.edid[13],session.edid[14],session.edid[15]);
   for(unsigned i=0;i<session.modes.count;i++)
    IOLog("B5qDP: mode[%u] %ux%u@%u pclk=%u\n",i,session.modes.values[i].width,session.modes.values[i].height,
     session.modes.values[i].refreshMilliHz(),session.modes.values[i].pixelKHz);
   const unsigned advertised=session.modes.count;session.modes.fitPool(dma.PoolBytes);
   IOLog("B5qDP: EDID pool-filter advertised=%u fitting=%u bytes=%llu\n",advertised,session.modes.count,dma.PoolBytes);
   for(unsigned i=0;i<session.modes.count;i++)
    IOLog("B5qDP: fit-mode[%u] %ux%u@%u pclk=%u\n",i,session.modes.values[i].width,session.modes.values[i].height,
     session.modes.values[i].refreshMilliHz(),session.modes.values[i].pixelKHz);
  }
  const bool trained=discovered&&session.modes.count&&session.train(0,unstableRates)&&!io.fault;
  if(io.connected()&&session.auxOn){
   uint8_t status[6]{};if(session.aux.dpcd(true,0x202,status,6))memcpy(session.trainStatus,status,6);
  }
  IOLog("B5qDP: stage=link discovered=%u trained=%u error=%u aux=%u phy=%u clock=%x rate=%u lanes=%u modes=%u attempts=%u train_err=%u phy_last=%08x\n",
        discovered,trained,unsigned(session.error),unsigned(session.aux.error),session.phy.failed,session.clock.failed,
        session.rate,session.lanes,session.modes.count,session.attempts,unsigned(session.trainError),session.phy.last);
  IOLog("B5qDP: train-detail last_rate=%u last_lanes=%u clk_last=%08x mx_owned=%u dpcd202=%02x %02x %02x %02x %02x %02x\n",
        session.lastRate,session.lastLanes,session.clockLast,io.mxOwned,session.trainStatus[0],session.trainStatus[1],
        session.trainStatus[2],session.trainStatus[3],session.trainStatus[4],session.trainStatus[5]);
  if(!trained){stop();retry();return;}
  IOLog("B5qDP: selected %ux%u pixelKHz=%u refresh_mHz=%u\n",session.selected.width,session.selected.height,session.selected.pixelKHz,session.selected.refreshMilliHz());
  if(!startDisplay()){IOLog("B5qDP: stage=scanout failed retained=%u\n",presentation.dpu.active);stop();retry();return;}
  generation=p.generation;accepted=true;retryAt=0;retryFailures=0;
  IOLog("B5qDP: EDID %ux%u pclk=%u refresh_mHz=%u pin=%02x reverse=%d scanout=online\n",
        session.selected.width,session.selected.height,session.selected.pixelKHz,session.selected.refreshMilliHz(),p.pin,p.reverse);
 }
};
IOLock *lock;Owner *owner;
bool ensureLock(){
 if(__atomic_load_n(&lock,__ATOMIC_ACQUIRE))return true;
 IOLock *next=IOLockAlloc();if(!next)return false;IOLock *empty=nullptr;
 if(!__atomic_compare_exchange_n(&lock,&empty,next,false,__ATOMIC_RELEASE,__ATOMIC_ACQUIRE))IOLockFree(next);
 return true;
}
}
extern "C" bool b5q_dp_link_stop(void){
 // This runs on the same role worker as update. Before its first update
 // no DP hardware can be owned; stopping must not allocate kernel memory.
 IOLock *current=__atomic_load_n(&lock,__ATOMIC_ACQUIRE);if(!current)return true;
 IOLockLock(current);const bool ok=!owner||owner->stop();IOLockUnlock(current);return ok;
}
extern "C" void b5q_dp_link_update(const B5qDpPortState *state){
 if(!state)return;
 const bool enabled=B5qFeatures::option("b5q-dp",B5qFeatures::DisplayPort);
 static uint32_t featureLogged=0;
 if(!__atomic_exchange_n(&featureLogged,1u,__ATOMIC_RELAXED))IOLog("B5qDP: feature b5q-dp=%u\n",enabled);
 if(!enabled){b5q_dp_link_stop();return;}
 if(!ensureLock()){static bool logged;if(!logged){logged=true;IOLog("B5qDP: stage=owner-lock result=no-memory\n");}return;}
 IOLockLock(lock);if(!owner)owner=new Owner;
 if(!owner){static bool logged;if(!logged){logged=true;IOLog("B5qDP: stage=owner-allocation result=no-memory\n");}}
 if(owner)owner->update(*state);IOLockUnlock(lock);
}
