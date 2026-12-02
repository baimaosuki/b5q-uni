/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* macOS 26C5035r external IOMFB adapter. Original-family ABI/notifications
 * are shared with the accepted primary backend. This adapter neither
 * borrows the PE console nor authorizes or maps Display DMA. A concrete
 * retained scanout backend must exist before this service can be created. */
#include "OriginalLegacyFramebufferABI.h"
#include "NativeLegacyRequest.h"
#include "B5qDpDisplay.h"
#include "B5qDpIoav.h"
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOTimerEventSource.h>
#include <libkern/c++/OSArray.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSString.h>
#include <libkern/OSKextLib.h>
#include <mach/mach_time.h>
#include <kern/clock.h>
extern "C" IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *);
extern "C" uint64_t native_legacy_surface_width(OSObject *),native_legacy_surface_height(OSObject *);
extern "C" uint64_t native_legacy_surface_stride(OSObject *),native_legacy_surface_allocation(OSObject *);
extern "C" uint32_t native_legacy_surface_format(OSObject *),native_legacy_surface_planes(OSObject *);
extern "C" bool native_adreno_fences(uint32_t *,uint32_t *) __attribute__((weak_import));
extern "C" void native_legacy_vsync_notify(void *,uint64_t,uint64_t,uint64_t);
extern "C" uint64_t mach_continuous_time(void);
extern "C" bool native_legacy_set_refresh_properties(void *);
extern "C" void native_legacy_hotplug_notify(void *,uint64_t);
extern "C" OSObject *native_legacy_ioav_timing(const void *,uint32_t,uint32_t);
extern "C" void native_legacy_ioav_timing_colors(OSObject *,OSArray *);
extern "C" OSObject *native_legacy_ioav_color(uint32_t,uint32_t,uint32_t,uint32_t,uint32_t,uint32_t,bool,
 const OSDictionary *,const OSDictionary *,const OSDictionary *,const OSSet *);
extern "C" void native_legacy_swap_info_dispatch(void *,void *);
extern "C" IOReturn nativeSendAsyncResult(io_user_reference_t *,IOReturn,io_user_reference_t *,uint32_t,IOOptionBits)
 __asm("__ZN12IOUserClient28sendAsyncResult64WithOptionsEPyiS0_jj");
// IOMobileFramebuffer caches the DT display list once per process. Publish
// this implemented endpoint before launchd, independent of cable presence.
static IOService *externalProvider,*externalDisplay;
static bool prepareExternalDisplay();
extern "C" void b5q_dp_display_static_init(void) __asm__("__GLOBAL__sub_I_B5qDpDisplay.cpp");
extern "C" kmod_info_t g_kernel_kmod_info;
extern "C" bool b5q_dp_display_prepare_provider(){
 if(externalProvider)return prepareExternalDisplay();
 auto *parent=IOService::getResourceService();auto *dt=IORegistryEntry::fromPath("/arm-io",gIODTPlane);
 auto *nub=new IOService;const char type[]="display-subsystem";
 auto *kind=OSData::withBytes(type,sizeof type);
 bool attached=false,started=false,tree=false;
 const bool ok=parent&&dt&&nub&&kind&&nub->init()&&nub->setProperty("device_type",kind)&&
  (attached=nub->attach(parent))&&(started=nub->start(parent))&&
  (tree=nub->attachToParent(dt,gIODTPlane));
 if(ok){nub->setName("dp-display",gIODTPlane);nub->setName("B5qDisplayPort");nub->setProperty("B5qExternalDisplay",true);externalProvider=nub;}
 else if(nub){if(tree)nub->detachFromParent(dt,gIODTPlane);if(started)nub->stop(parent);if(attached)nub->detach(parent);nub->release();}
 OSSafeReleaseNULL(kind);OSSafeReleaseNULL(dt);return ok&&prepareExternalDisplay();
}
extern "C" IOService *b5q_dp_display_copy_provider(){
 if(!b5q_dp_display_prepare_provider())return nullptr;externalProvider->retain();return externalProvider;
}
class B5qDpDisplay:public IOMobileFramebufferLegacy {
 OSDeclareDefaultStructors(B5qDpDisplay)
 B5qDpDisplayConfig config;
 // configure may inline into the factory. Keep EDID parsing scratch in
 // the allocated service so neither parsing nor aggregate reset grows
 // the factory's kernel stack frame.
 B5qDp::Modes parsedModes;
 IOTimerEventSource *fenceTimer;
 IOService *identity;
 bool live,kicking,rekick,fenceCaptured,teardownPinned,resourcesStopped,logicalPM;
 uint32_t closing,hotplugPublished,firstUserClient,swapRefusals,disconnectFailures;
 const OriginalLegacySwapRequest *validated[8],*offered,*fenceFor;
 uint64_t generation,offeredTag,frames,retired,pendingSwapTime;
 uint32_t fenceTarget;
 static constexpr uint64_t kDisplayColorID=100,kDisplayTimingID=1000;
 static bool number(OSDictionary *d,const char *key,uint64_t v){
  auto *n=OSNumber::withNumber(v,32);bool ok=n&&d->setObject(key,n);OSSafeReleaseNULL(n);return ok;
 }
 static bool string(OSDictionary *d,const char *key,const char *text){
  auto *s=OSString::withCString(text);bool ok=s&&d->setObject(key,s);OSSafeReleaseNULL(s);return ok;
 }
 static OSDictionary *point(uint32_t x,uint32_t y){
  auto *d=OSDictionary::withCapacity(3);
  if(d&&(!number(d,"X",x)||!number(d,"Y",y)))OSSafeReleaseNULL(d);return d;
 }
 static bool putPoint(OSDictionary *d,const char *key,uint32_t x,uint32_t y){
  auto *p=point(x,y);bool ok=p&&d->setObject(key,p);OSSafeReleaseNULL(p);return ok;
 }
 bool displayAttributes(OSDictionary *attributes){
  // EDID 1.x base-block fields (drm_edid.h); native IOAV points and gamma
  // use 16.16, image sizes use centimetres (NativeLegacyDisplay.cpp).
  const uint8_t *e=config.edid;char manufacturer[4]="UNK",name[14]="DP Display";
  const unsigned vendor=unsigned(e[8])<<8|e[9];bool validVendor=!(vendor&0x8000);
  for(unsigned i=0;i<3;i++){const unsigned c=(vendor>>(10-5*i))&31;validVendor=validVendor&&c>=1&&c<=26;}
  if(validVendor)for(unsigned i=0;i<3;i++)manufacturer[i]=char('A'-1+((vendor>>(10-5*i))&31));
  for(unsigned at=54;at+18<=126;at+=18){
   if(e[at]||e[at+1]||e[at+2]||e[at+3]!=0xfc||e[at+4])continue;
   unsigned n=0;bool printable=true;
   for(;n<13&&e[at+5+n]&&e[at+5+n]!='\n';n++)printable=printable&&e[at+5+n]>=32&&e[at+5+n]<=126;
   while(n&&e[at+5+n-1]==' ')n--;
   if(printable&&n){memcpy(name,e+at+5,n);name[n]=0;break;}
  }
  uint32_t xy[8];bool measured=true;
  for(unsigned i=0;i<8;i++)xy[i]=((uint32_t(e[27+i])<<2)|((e[25+i/4]>>(6-2*(i%4)))&3))<<6;
  for(unsigned i=0;i<8;i+=2)measured=measured&&xy[i]&&xy[i+1]&&xy[i]+xy[i+1]<=65536;
  const int64_t area=(int64_t(xy[2])-xy[0])*(int64_t(xy[5])-xy[1])-
                     (int64_t(xy[3])-xy[1])*(int64_t(xy[4])-xy[0]);
  measured=measured&&area!=0;
  const bool srgb=(e[24]&4)||!measured;
  if(srgb){
   // Same sRGB/D65 fallback as the native legacy display. Never assign
   // the built-in panel's ICC profile to an external EDID display.
   static const uint32_t fallback[]={41943,21627,19661,39322,9830,3932,20493,21561};
   memcpy(xy,fallback,sizeof xy);
  }
  const uint32_t gamma=srgb||e[23]==255?144179:((uint32_t(e[23])+100)*65536+50)/100;
  auto *product=OSDictionary::withCapacity(4),*chromaticity=OSDictionary::withCapacity(3),*white=point(xy[6],xy[7]);
  const uint32_t serial=uint32_t(e[12])|uint32_t(e[13])<<8|uint32_t(e[14])<<16|uint32_t(e[15])<<24;
  bool ok=product&&chromaticity&&white&&string(product,"ManufacturerID",manufacturer)&&
   number(product,"ProductID",uint32_t(e[10])|uint32_t(e[11])<<8)&&number(product,"SerialNumber",serial)&&
   string(product,"ProductName",name)&&putPoint(chromaticity,"Red",xy[0],xy[1])&&
   putPoint(chromaticity,"Green",xy[2],xy[3])&&putPoint(chromaticity,"Blue",xy[4],xy[5])&&number(white,"Gamma",gamma)&&
   attributes->setObject("ProductAttributes",product)&&attributes->setObject("Chromaticity",chromaticity)&&
   attributes->setObject("DefaultWhitePoint",white)&&attributes->setObject("DefaultColorSpaceIsSRGB",srgb?kOSBooleanTrue:kOSBooleanFalse)&&
   attributes->setObject("SupportsPQEOTF",kOSBooleanFalse)&&attributes->setObject("SupportsStandby",(e[24]&0x80)?kOSBooleanTrue:kOSBooleanFalse)&&
   // Only one fixed timing is implemented. EDID 1.4 feature bit 0 is
   // sink continuous-frequency support; in <=1.3 it means default GTF.
   // Neither enables continuous timing generation in this adapter.
   number(attributes,"ContinuousFrequencySupport",0);
  // In EDID 1.4 a single zero size byte encodes aspect ratio, not size.
  if(ok&&e[21]&&e[22])ok=number(attributes,"MaxHorizontalImageSize",e[21])&&number(attributes,"MaxVerticalImageSize",e[22]);
  OSSafeReleaseNULL(white);OSSafeReleaseNULL(chromaticity);OSSafeReleaseNULL(product);return ok;
 }
 bool syncIdentity(){
  auto *attributes=OSDynamicCast(OSDictionary,getProperty("DisplayAttributes"));
  auto *edid=OSDynamicCast(OSData,getProperty("NativeDisplayEDID"));
  auto *vendor=getProperty("DisplayVendorID"),*product=getProperty("DisplayProductID");
  return identity&&attributes&&edid&&vendor&&product&&identity->setProperty("IODisplayEDID",edid)&&
   identity->setProperty("DisplayVendorID",vendor)&&identity->setProperty("DisplayProductID",product)&&
   identity->setProperty("DisplayAttributes",attributes)&&identity->setProperty("IODisplayAttributes",attributes);
 }
 bool isClosing()const{return __atomic_load_n(&closing,__ATOMIC_ACQUIRE)!=0;}
 static void ident(OSObject *element,uint64_t id){
  uint32_t score=uint32_t(id);auto *p=reinterpret_cast<uint8_t*>(element);
  memcpy(p+16,&id,8);memcpy(p+24,&score,4); // actual 26C5035r IOAVElement
 }
 bool known(const OriginalLegacySwapRequest *r){for(auto *v:validated)if(v==r)return true;return false;}
 void forget(const OriginalLegacySwapRequest *r){for(auto &v:validated)if(v==r)v=nullptr;}
 bool remember(const OriginalLegacySwapRequest *r){
  if(known(r))return true;for(auto &v:validated)if(!v){v=r;return true;}return false;
 }
 bool publishMode(){
  B5qDp::IoavTiming raw;if(!raw.make(config.mode))return false;
  OSObject *timing=native_legacy_ioav_timing(raw.words,2,4);
  OSObject *color=native_legacy_ioav_color(2,8,0,0,0,16,false,nullptr,nullptr,nullptr,nullptr);
  OSArray *colors=OSArray::withCapacity(1),*timings=OSArray::withCapacity(1);
  OSDictionary *attributes=OSDictionary::withCapacity(16),*transport=OSDictionary::withCapacity(2),
   *layers=OSDictionary::withCapacity(1),*source=OSDictionary::withCapacity(5),*scaling=OSDictionary::withCapacity(2);
  OSData *edid=OSData::withBytes(config.edid,config.edidBytes);bool ok=false;
  do {
   if(!timing||!color||!colors||!timings||!attributes||!transport||!layers||!source||!scaling||!edid)break;
   ident(color,kDisplayColorID);ident(timing,kDisplayTimingID);
   if(!colors->setObject(color)||!timings->setObject(timing))break;
   native_legacy_ioav_timing_colors(timing,colors);
   if(!displayAttributes(attributes)||!number(attributes,"NativeFormatHorizontalPixels",config.mode.width)||
      !number(attributes,"NativeFormatVerticalPixels",config.mode.height)||
      !number(attributes,"PreciseAspectRatio",(uint64_t(config.mode.width)<<16)/config.mode.height)||
      !string(transport,"Upstream","DisplayPort")||!string(transport,"Downstream","DisplayPort")||
      !number(layers,"MaxNumLayers",1))break;
   if(!number(source,"MaxSrcBufferWidth",16384)||!number(source,"MaxSrcBufferHeight",16384)||
      !number(source,"MaxSrcRectWidth",5120)||!number(source,"MaxSrcRectTotal",0)||
      !number(source,"IOMFBMaxCompressedSizeInBytes",0)||
      !number(scaling,"RGBLayer_MinScaleFraction",4)||!number(scaling,"RGBLayer_MaxScale",4))break;
   if(!setProperty("DisplayAttributes",attributes)||!setProperty("IODisplayAttributes",attributes)||!setProperty("Transport",transport)||
      !setProperty("ColorElements",colors)||!setProperty("TimingElements",timings)||
      !setProperty("IOMFBNumLayers",layers)||!setProperty("NativeDisplayEDID",edid)||!setProperty("IODisplayEDID",edid)||
      !setProperty("DisplayVendorID",uint64_t(config.edid[8]<<8|config.edid[9]),32)||
      !setProperty("DisplayProductID",uint64_t(config.edid[10]|config.edid[11]<<8),32)||
      !setProperty("IOMFBMaxSrcPixels",source)||!setProperty("IOMFBScalingLimits",scaling))break;
   setProperty("built-in",false);setProperty("B5qExternalDisplay",true);
   setProperty("DisplayWidth",config.mode.width,32);setProperty("DisplayHeight",config.mode.height,32);
   ok=true;
  }while(false);
  OSSafeReleaseNULL(edid);OSSafeReleaseNULL(layers);OSSafeReleaseNULL(transport);OSSafeReleaseNULL(attributes);
  OSSafeReleaseNULL(source);OSSafeReleaseNULL(scaling);
  OSSafeReleaseNULL(timings);OSSafeReleaseNULL(colors);OSSafeReleaseNULL(color);OSSafeReleaseNULL(timing);return ok;
 }
 static void fenceFired(OSObject *owner,IOTimerEventSource *){static_cast<B5qDpDisplay*>(owner)->kickSwapQueue();}
 bool producerComplete(const OriginalLegacySwapRequest *r){
  // A failed/missing GPU query is never treated as completion. This
  // backend is for the verified hardware-GPU profile, not CPU-only mode.
  if(fenceFor!=r){fenceFor=r;fenceCaptured=false;}
  uint32_t submitted=0,done=0;
  if(&native_adreno_fences&&native_adreno_fences(&submitted,&done)){
   if(!fenceCaptured){fenceTarget=submitted;fenceCaptured=true;}
   if(int32_t(done-fenceTarget)>=0){fenceFor=nullptr;return true;}
  }
  if(fenceTimer)fenceTimer->setTimeoutUS(200);return false;
 }
 void kickOnce(){
  if(!live||isClosing()||offered)return;
  const auto *r=pendingSwapRequest();if(!r||!known(r))return;
  OSObject *surface=nullptr;memcpy(&surface,reinterpret_cast<const uint8_t*>(r)+kRequestSurfaces,8);
  IOMemoryDescriptor *memory=nullptr;uint64_t stride=0;
  if(surface){if(!producerComplete(r))return;memory=native_legacy_surface_descriptor(surface);stride=native_legacy_surface_stride(surface);}
  // Set the tag before calling the backend: its implementation must not
  // reenter this work loop synchronously, but cancellation can reenter.
  const uint64_t tag=++generation;if(!tag){generation++;return;}
  offered=r;offeredTag=tag;
  if(!config.present(config.context,memory,stride,!surface,tag)){offered=nullptr;offeredTag=0;}
 }
public:
 bool configure(const B5qDpDisplayConfig &input){
  if(!input.context||!input.present||!input.drain||!input.mode.valid()||
     input.edidBytes<128||input.edidBytes>sizeof(input.edid)||(input.edidBytes&127))return false;
  auto &parsed=parsedModes;if(!parsed.parse(input.edid,input.edidBytes))return false;
  bool found=false;for(unsigned i=0;i<parsed.count;i++){
   const auto &a=parsed.values[i],&b=input.mode;
   found=found||(a.pixelKHz==b.pixelKHz&&a.width==b.width&&a.height==b.height&&a.hBlank==b.hBlank&&a.vBlank==b.vBlank&&
    a.hFront==b.hFront&&a.hSync==b.hSync&&a.vFront==b.vFront&&a.vSync==b.vSync&&a.hPositive==b.hPositive&&a.vPositive==b.vPositive);
  }
  if(!found)return false;config=input;return true;
 }
 bool startHardware()override{
  // Persistent disconnected endpoint: no EDID, DMA or scanout backend yet.
  installBootDimensions(0,0);return true;
 }
 bool start(IOService *provider)override{
  setProperty("IOMFBUUID","5B510002-0000-4000-8000-000000000002");
  setProperty("built-in",false);setProperty("B5qExternalDisplay",true);
  if(!IOMobileFramebufferLegacy::start(provider))return false;
  IOWorkLoop *loop=getWorkLoop();fenceTimer=IOTimerEventSource::timerEventSource(this,fenceFired);
  if(!loop||!fenceTimer||loop->addEventSource(fenceTimer)!=kIOReturnSuccess){
   OSSafeReleaseNULL(fenceTimer);IOMobileFramebufferLegacy::stop(provider);return false;
  }
  static IOPMPowerState states[2]={};states[0].version=states[1].version=1;
  states[1].capabilityFlags=kIOPMDeviceUsable;
  PMinit();logicalPM=initialized;
  IOReturn status=kIOReturnNotReady;
  if(logicalPM){provider->joinPMtree(this);status=registerPowerDriver(this,states,2);}
  if(status!=kIOReturnSuccess){
   if(logicalPM){PMstop();logicalPM=false;}
   loop->removeEventSource(fenceTimer);OSSafeReleaseNULL(fenceTimer);IOMobileFramebufferLegacy::stop(provider);return false;
  }
  changePowerStateToPriv(1);live=false;
  OriginalLegacyStateRequest state={1,0,0,0,1,{}};applyStateRequest(&state,false);
  IOLog("B5qDP: persistent IOMFB registered offline PM=1\n");return true;
 }
 IOReturn setPowerState(unsigned long ordinal,IOService *)override{
  return ordinal<2?IOPMAckImplied:kIOReturnUnsupported;
 }
 bool attachOnline(const B5qDpDisplayConfig &input){
  if(live||resourcesStopped||!configure(input))return false;
  struct Args{B5qDpDisplay *self;bool ok;}args={this,false};
  auto action=[](OSObject *,void *p,void *,void *,void *)->IOReturn{
   auto &a=*static_cast<Args*>(p);auto *self=a.self;
   self->releaseDefaultSurface();
   self->installBootDimensions(self->config.mode.width,self->config.mode.height);
   if(!self->installDefaultSurface(self->config.mode.width,self->config.mode.height)||!self->publishMode())return kIOReturnNoMemory;
   if(!self->identity){
    auto *object=OSMetaClass::allocClassWithName("AppleDisplay");self->identity=OSDynamicCast(IOService,object);
    if(!self->identity||!self->identity->init()||!self->identity->attach(self)){OSSafeReleaseNULL(object);self->identity=nullptr;return kIOReturnNoMemory;}
    self->identity->setName("B5qExternalDisplayIdentity");
   }
   if(!self->syncIdentity())return kIOReturnError;
   self->identity->registerService();
   __atomic_store_n(&self->closing,0u,__ATOMIC_RELEASE);self->live=true;
   OriginalLegacyStateRequest state={1,0,0,1,1,{}};self->applyStateRequest(&state,false);
   native_legacy_set_refresh_properties(self);native_legacy_hotplug_notify(self,1);
   a.ok=true;return kIOReturnSuccess;
  };
  auto *loop=getWorkLoop();if(!loop)return false;
  const IOReturn result=loop->runAction(action,this,&args);
  if(result!=kIOReturnSuccess||!args.ok){disconnect();return false;}
  IOLog("B5qDP: IOMFB attached %ux%u refresh_mHz=%u persistent=1\n",config.mode.width,config.mode.height,config.mode.refreshMilliHz());return true;
 }
 bool disconnectFailed(const char *step,IOWorkLoop *loop,IOReturn status){
  uint32_t count=__atomic_load_n(&disconnectFailures,__ATOMIC_RELAXED);
  while(count<4&&!__atomic_compare_exchange_n(&disconnectFailures,&count,count+1,false,__ATOMIC_RELAXED,__ATOMIC_RELAXED)){}
  if(count<4)IOLog("B5qDP: disconnect=retained step=%s workLoop=%p status=0x%x count=%u live=%u closing=%u\n",
   step,loop,unsigned(status),count+1,unsigned(live),unsigned(isClosing()));
  return false;
 }
 bool disconnect(){
  // The scanout owner calls this outside the family gate and without its
  // hardware mutex: an in-flight IRQ worker may need the family gate.
  __atomic_store_n(&closing,1u,__ATOMIC_RELEASE);if(fenceTimer)fenceTimer->cancelTimeout();
  if(config.context&&!config.drain(config.context))return disconnectFailed("drain",getWorkLoop(),kIOReturnNotReady);
  struct Args{B5qDpDisplay *self;}args={this};
  auto action=[](OSObject *,void *p,void *,void *,void *)->IOReturn{
   auto *self=static_cast<Args*>(p)->self;self->live=false;self->offered=nullptr;self->offeredTag=0;
   for(auto &v:self->validated)v=nullptr;self->fenceFor=nullptr;
   self->cancelPendingSwaps();
   native_legacy_hotplug_notify(self,0);OriginalLegacyStateRequest state={1,0,0,0,1,{}};self->applyStateRequest(&state,false);
   self->config.context=nullptr;self->config.present=nullptr;self->config.drain=nullptr;
   if(self->identity){self->identity->terminate(kIOServiceSynchronous);if(self->identity->getProvider()==self)self->identity->detach(self);OSSafeReleaseNULL(self->identity);}
   self->releaseDefaultSurface();self->installBootDimensions(0,0);return kIOReturnSuccess;
  };
  IOWorkLoop *loop=getWorkLoop();if(!loop)return disconnectFailed("work-loop",nullptr,kIOReturnNotReady);
  const IOReturn status=loop->runAction(action,this,&args);
  return status==kIOReturnSuccess||disconnectFailed("run-action",loop,status);
 }
 void stop(IOService *provider)override{
  if(resourcesStopped)return;
  // Normal teardown is preceded by successful disconnect. Unexpected
  // stop retains the allocation/context until the DMA owner drains it.
  if(live&&!disconnect()){if(!teardownPinned){retain();teardownPinned=true;}IOLog("B5qDP: IOMFB teardown retained\n");return;}
  resourcesStopped=true;
  if(fenceTimer){fenceTimer->cancelTimeout();if(auto *loop=getWorkLoop())loop->removeEventSource(fenceTimer);OSSafeReleaseNULL(fenceTimer);}
  if(identity){identity->terminate(kIOServiceSynchronous);if(identity->getProvider()==this)identity->detach(this);OSSafeReleaseNULL(identity);}
  if(logicalPM){PMstop();logicalPM=false;}
  releaseDefaultSurface();IOMobileFramebufferLegacy::stop(provider);
  if(teardownPinned){teardownPinned=false;release();}
 }
 void free()override{releaseDefaultSurface();IOMobileFramebufferLegacy::free();}
 bool isMainDisplay()override{return false;}
 void registerService(IOOptionBits options=0)override{
  IOService::registerService(options);
  if(!__atomic_exchange_n(&hotplugPublished,1u,__ATOMIC_RELAXED))native_legacy_hotplug_notify(this,live?1:0);
 }
 IOReturn newUserClient(task_t task,void *security,UInt32 type,IOUserClient **client)override{
  const bool first=!__atomic_exchange_n(&firstUserClient,1u,__ATOMIC_RELAXED);
  const IOReturn status=IOMobileFramebufferLegacy::newUserClient(task,security,type,client);
  if(first)IOLog("B5qDP: firstUserClient type=%u status=0x%x client=%u live=%u closing=%u\n",
   type,unsigned(status),unsigned(status==kIOReturnSuccess&&client&&*client),unsigned(live),unsigned(isClosing()));
  return status;
 }
 bool getRefreshAttributes(uint64_t *words,bool fixed)override{
  if(!words||!IOMobileFramebufferLegacy::getRefreshAttributes(words,fixed))return false;
  if(!live||!config.mode.pixelKHz)return true;
  uint64_t total=uint64_t(config.mode.totalWidth())*config.mode.totalHeight();
  uint64_t interval=((total<<32)+uint64_t(config.mode.pixelKHz)*500)/(uint64_t(config.mode.pixelKHz)*1000);
  uint64_t absolute=0;nanoseconds_to_absolutetime((interval*1000000000)>>32,&absolute);
  words[0]=words[2]=interval;words[1]=words[3]=absolute;return true;
 }
 IOReturn getDotPitch(uint32_t *pitch)override{if(!pitch)return kIOReturnBadArgument;*pitch=0;return kIOReturnUnsupported;}
 IOReturn supportedFrameInfo(uint32_t index,uint32_t *count,char *key,uint32_t *mask)override{
  if(!count||!key||!mask)return kIOReturnBadArgument;*count=3;*mask=0;bzero(key,64);
  static const char keys[3][24]={"Presentation_time","Presentation_delta","Requested_presentation"};
  if(index>=3)return kIOReturnBadArgument;memcpy(key,keys[index],sizeof(keys[index]));return kIOReturnSuccess;
 }
 bool refuseSwap(const OriginalLegacySwapRequest *r,const char *reason){
  uint32_t count=__atomic_load_n(&swapRefusals,__ATOMIC_RELAXED);
  while(count<8&&!__atomic_compare_exchange_n(&swapRefusals,&count,count+1,false,__ATOMIC_RELAXED,__ATOMIC_RELAXED)){}
  if(count>=8)return false;
  uint32_t dims[2]{},masks[3]{},options[3]{};OSObject *surfaces[4]{};
  if(r){const auto *bytes=reinterpret_cast<const uint8_t*>(r);
   memcpy(dims,bytes+kRequestDims,sizeof dims);memcpy(masks,bytes+kRequestMasks,sizeof masks);
   memcpy(options,bytes+kRequestOptions,sizeof options);memcpy(surfaces,bytes+kRequestSurfaces,sizeof surfaces);
  }
  const bool surface=surfaces[0]&&surfaces[0]->metaCast("IOSurface");unsigned layers=0;
  for(unsigned i=0;i<4;i++)if(surfaces[i])layers|=1u<<i;
  IOLog("B5qDP: validateSwap refused #%u reason=%s request=%u live=%u closing=%u dims=%ux%u expected=%ux%u surface=%u layers=0x%x src=%llux%llu fmt=%08x planes=%u stride=%llu masks=%x/%x/%x options=%x/%x/%x\n",
   count+1,reason,unsigned(r!=nullptr),unsigned(live),unsigned(isClosing()),dims[0],dims[1],config.mode.width,config.mode.height,unsigned(surface),layers,
   surface?(unsigned long long)native_legacy_surface_width(surfaces[0]):0ULL,surface?(unsigned long long)native_legacy_surface_height(surfaces[0]):0ULL,
   surface?native_legacy_surface_format(surfaces[0]):0,surface?native_legacy_surface_planes(surfaces[0]):0,
   surface?(unsigned long long)native_legacy_surface_stride(surfaces[0]):0ULL,masks[0],masks[1],masks[2],options[0],options[1],options[2]);
  return false;
 }
 bool validateSwap(const OriginalLegacySwapRequest *r)override{
  if(!r||!live||isClosing()){if(r)forget(r);return refuseSwap(r,"inactive");}const auto *bytes=reinterpret_cast<const uint8_t*>(r);
  auto word=[&](unsigned off){uint32_t value;memcpy(&value,bytes+off,4);return value;};
  OSObject *surfaces[4]{};memcpy(surfaces,bytes+kRequestSurfaces,sizeof surfaces);
  bool valid=!surfaces[1]&&!surfaces[2]&&!surfaces[3]&&word(kRequestDims)==config.mode.width&&word(kRequestDims+4)==config.mode.height;
  for(unsigned off=kRequestOptions;off<=kRequestOptions+8;off+=4)valid=valid&&!word(off);
  if(!surfaces[0])valid=valid&&native_legacy_blank_state(word(kRequestMasks),word(kRequestMasks+4),word(kRequestMasks+8));
  else{
   auto *surface=surfaces[0];valid=valid&&surface->metaCast("IOSurface")&&
    native_legacy_single_layer_state(word(kRequestMasks),word(kRequestMasks+4),word(kRequestMasks+8));
   const unsigned rects[]={kRequestRect0,kRequestRect1};
   for(unsigned off:rects)valid=valid&&!word(off)&&!word(off+4)&&word(off+8)==config.mode.width&&word(off+12)==config.mode.height;
   if(valid){auto *memory=native_legacy_surface_descriptor(surface);const uint64_t stride=native_legacy_surface_stride(surface);
    const uint64_t bytes=native_legacy_surface_allocation(surface),height=config.mode.height,width=config.mode.width;
    valid=memory&&native_legacy_surface_format(surface)==0x42475241&&!native_legacy_surface_planes(surface)&&
     native_legacy_surface_width(surface)>=width&&native_legacy_surface_height(surface)>=height&&stride>=width*4&&
     stride<=UINT64_MAX/height&&stride*height<=bytes&&bytes<=memory->getLength();
   }
  }
  if(valid&&remember(r))return true;forget(r);return refuseSwap(r,valid?"queue-full":"layout");
 }
 void kickSwapQueue()override{
  if(kicking){rekick=true;return;}kicking=true;do{rekick=false;kickOnce();}while(rekick&&!offered);kicking=false;
 }
 bool cancelSwapsAfterTimeout()override{
  pendingSwapTime=0;if(fenceTimer)fenceTimer->cancelTimeout();for(auto &v:validated)v=nullptr;offered=nullptr;offeredTag=0;fenceFor=nullptr;return false;
 }
 void frame(uint64_t tag,uint32_t counter,uint64_t timestamp){
  struct Args{B5qDpDisplay *self;uint64_t tag;uint32_t counter;uint64_t time;}args={this,tag,counter,timestamp};
  auto action=[](OSObject *,void *p,void *,void *,void *)->IOReturn{
   auto &a=*static_cast<Args*>(p);auto *self=a.self;if(!self->live||self->isClosing())return kIOReturnNotReady;
   self->frames++;uint64_t interval=0;nanoseconds_to_absolutetime(uint64_t(self->config.mode.totalWidth())*self->config.mode.totalHeight()*1000000/self->config.mode.pixelKHz,&interval);
   native_legacy_vsync_notify(self,a.time,mach_continuous_time(),interval);
   if(a.tag&&a.tag==self->offeredTag){const auto *r=self->offered;
    self->offered=nullptr;self->offeredTag=0;
    if(r&&self->known(r)&&self->pendingSwapRequest()==r&&self->activateOnlyPendingSwap(r)){
     self->forget(r);self->retired++;self->pendingSwapTime=a.time?a.time:mach_absolute_time();
     self->IOMobileFramebufferLegacy::completeCurrentSwap();self->pendingSwapTime=0;
    }
   }
   self->kickSwapQueue();return kIOReturnSuccess;
  };
  if(auto *loop=getWorkLoop())loop->runAction(action,this,&args);
 }
 IOReturn setDigitalOutMode(uint32_t color,uint32_t timing)override{
  if(color!=kDisplayColorID||timing!=kDisplayTimingID)return kIOReturnBadArgument;
  setProperty("DPTimingModeId",timing,32);return kIOReturnSuccess;
 }
 IOReturn setDisplayDevice(uint32_t)override{return kIOReturnSuccess;}
 IOReturn setGammaTable(void *)override{return kIOReturnUnsupported;}
 IOReturn setColorRemapMode(uint32_t mode)override{return mode==6?kIOReturnSuccess:kIOReturnUnsupported;}
 IOReturn getColorRemapMode(uint32_t *mode)override{if(!mode)return kIOReturnBadArgument;*mode=6;return kIOReturnSuccess;}
 IOReturn swapSetColorMatrix(void *,uint32_t,uint32_t)override{return kIOReturnUnsupported;}
    struct SwapInfo {uint32_t swapID,pad;uint64_t words[5];};
    static_assert(sizeof(SwapInfo)==48,"IOMobileFramebufferLegacy::SwapInfoBlob");
    static constexpr unsigned kSwapInfoRing=6;
    SwapInfo swapInfo[kSwapInfoRing];   // no initializers: IOKit objects are allocated zeroed (see validatedAt)
    unsigned swapInfoRead,swapInfoWrite;
    IOReturn collectCompletionReports(uint32_t swapID,void *,uint32_t *,uint32_t) override {
        auto self=reinterpret_cast<unsigned char *>(this);
        const unsigned char *swap=nullptr;memcpy(&swap,self+kLegacyCurrentSwap,sizeof(swap));
        uint32_t dropped=0;
        if(swap)memcpy(&dropped,swap+kRequestDropReasons,4);
        if(!swap || dropped)return kIOReturnUnsupported;
        SwapInfo &info=swapInfo[swapInfoWrite];
        info={};info.swapID=swapID;
        info.words[0]=pendingSwapTime; // Confirmed DP frame, never the VBL ISR pair.
        memcpy(&info.words[2],swap+kRequestSwapInfoA,8);
        uint32_t second=0;memcpy(&second,swap+kRequestSwapInfoB,4);info.words[3]=second;
        uint16_t held=0;memcpy(&held,self+kLegacySwapInfoHeld,2);
        if(held){const unsigned next=(swapInfoWrite+1)%kSwapInfoRing;if(next==swapInfoRead)swapInfoRead=(swapInfoRead+1)%kSwapInfoRing;swapInfoWrite=next;return kIOReturnSuccess;}
        for(;swapInfoRead!=swapInfoWrite;swapInfoRead=(swapInfoRead+1)%kSwapInfoRing)native_legacy_swap_info_dispatch(this,&swapInfo[swapInfoRead]);
        native_legacy_swap_info_dispatch(this,&info);
        return kIOReturnSuccess;
    }
    // The client's async result: the mask, the swap ID and each word the mask asks for (word 1 is the time since its previous
    // notification), as 64-bit values or, with mask bit 31, 32-bit halves; at most 12 values.
    IOReturn doSwapInfoNotify(void *request,const void *blob) override {
        auto r=static_cast<unsigned char *>(request);
        auto info=static_cast<const SwapInfo *>(blob);
        uint32_t mask=0;memcpy(&mask,r+kNotifyMask,4);
        uint64_t last=0;memcpy(&last,r+kNotifyLastTime,8);
        io_user_reference_t args[12]={mask,info->swapID};
        unsigned count=2;
        for(unsigned word=0;word<5;++word) {
            if(!(mask>>word&1))continue;
            const uint64_t value=word==1?((last&&info->words[0]>=last)?info->words[0]-last:0):info->words[word];
            const unsigned need=mask>>31?2:1;
            if(count+need>12){IOLog("IOMFB Packer put: ran out of space\n");continue;}
            if(need==2){args[count++]=uint32_t(value);args[count++]=value>>32;}
            else args[count++]=value;
        }
        if(info->words[0])memcpy(r+kNotifyLastTime,&info->words[0],8);
        return nativeSendAsyncResult(reinterpret_cast<io_user_reference_t *>(r+kNotifyAsyncReference),kIOReturnSuccess,args,count,
                                     kIOUserNotifyOptionCanDrop);
    }
    // Swap info notifications (type 3) keep their word mask in the request; the display has no other notification type.
    IOReturn setNotifyTagMaskGated(uint32_t type,void *request,uint32_t mask) override {
        if(type!=3)return kIOReturnBadArgument;
        memcpy(static_cast<unsigned char *>(request)+kNotifyMask,&mask,4);return kIOReturnSuccess;
    }
    // No factory calibration, frame-info trace or CRC on a GOP scanout.
    IOReturn factoryPortal(void *,task_t) override {return kIOReturnUnsupported;}
    IOReturn executeFactoryConfigurations() override {return kIOReturnUnsupported;}
    bool finfoSupportIOSharedQueue() override {return false;}
    IOReturn setFrameInfoNotificationState(void *request,bool enable) override {
        if(!enable&&request){auto *r=static_cast<unsigned char *>(request);uint32_t mask=0;uint64_t time=0;memcpy(r+kNotifyMask,&mask,4);memcpy(r+kNotifyLastTime,&time,8);}
        return kIOReturnSuccess;
    }
    IOReturn notifyCrcReady(uint32_t) override {return kIOReturnSuccess;}

};
OSDefineMetaClassAndStructors(B5qDpDisplay,IOMobileFramebufferLegacy)
static bool prepareExternalDisplay(){
 if(externalDisplay)return true;if(!externalProvider)return false;
 static bool initialized=false;
 if(!initialized){auto *handle=OSMetaClass::preModLoad(g_kernel_kmod_info.name);if(!handle)return false;
  b5q_dp_display_static_init();if(OSMetaClass::postModLoad(handle))return false;initialized=true;}
 const auto graphics=OSKextLoadKextWithIdentifier("com.apple.iokit.IOGraphicsFamily");
 if(graphics!=kOSReturnSuccess&&graphics!=kOSKextReturnStartStopError)return false;
 auto *display=new B5qDpDisplay;if(!display)return false;
 if(!display->init()||!display->attach(externalProvider)){display->release();return false;}
 if(!display->start(externalProvider)){display->detach(externalProvider);display->release();return false;}
 externalDisplay=display;display->registerService();return true;
}
extern "C" IOService *b5q_dp_display_create(IOService *provider,const B5qDpDisplayConfig *config){
 if(!provider||!config||!prepareExternalDisplay())return nullptr;
 auto *display=OSDynamicCast(B5qDpDisplay,externalDisplay);
 if(!display||!display->attachOnline(*config))return nullptr;
 display->retain();return display;
}
extern "C" bool b5q_dp_display_disconnect(IOService *display){
 auto *self=OSDynamicCast(B5qDpDisplay,display);return self&&self->disconnect();
}
extern "C" void b5q_dp_display_frame(IOService *display,uint64_t tag,uint32_t frame,uint64_t time){
 if(auto *self=OSDynamicCast(B5qDpDisplay,display))self->frame(tag,frame,time);
}
