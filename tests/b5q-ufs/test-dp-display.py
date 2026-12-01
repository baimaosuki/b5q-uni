#!/usr/bin/env python3
"""Actual external IOMFB validator, producer fence, tag and completion bodies."""
from pathlib import Path
import json,os,shlex,subprocess,tempfile
R=Path(__file__).resolve().parents[2]
CXX=shlex.split(os.environ.get('CXX','c++'))
s=(R/'UniXNU-b5q/package/B5qDpDisplay.cpp').read_text()
original=(R/'sources/UniXNU/drivers/GopFramebuffer/NativeLegacyDisplay.cpp').read_text()
a=original.index('    struct SwapInfo {');b=original.index('#else\n    IOReturn collectCompletionReports',a)
# Review28 qualifies the precise completion-time/notification delta below;
# preserve byte identity for all other inherited notification code.
qualified=s
qualified=qualified.replace('info.words[0]=pendingSwapTime; // Confirmed DP frame, never the VBL ISR pair.', 'memcpy(&info.words[0],self+kLegacySwapInfoTime,8);')
qualified=qualified.replace('if(held){const unsigned next=(swapInfoWrite+1)%kSwapInfoRing;if(next==swapInfoRead)swapInfoRead=(swapInfoRead+1)%kSwapInfoRing;swapInfoWrite=next;return kIOReturnSuccess;}', 'if(held){swapInfoWrite=(swapInfoWrite+1)%kSwapInfoRing;return kIOReturnSuccess;}')
qualified=qualified.replace('word==1?((last&&info->words[0]>=last)?info->words[0]-last:0):info->words[word]', 'word==1?info->words[0]-last:info->words[word]')
qualified=qualified.replace('if(info->words[0])memcpy(r+kNotifyLastTime,&info->words[0],8);','memcpy(r+kNotifyLastTime,&info->words[0],8);')
qualified=qualified.replace('bool finfoSupportIOSharedQueue() override {return false;}\n    IOReturn setFrameInfoNotificationState(void *request,bool enable) override {\n        if(!enable&&request){auto *r=static_cast<unsigned char *>(request);uint32_t mask=0;uint64_t time=0;memcpy(r+kNotifyMask,&mask,4);memcpy(r+kNotifyLastTime,&time,8);}\n        return kIOReturnSuccess;\n    }', 'IOReturn setFrameInfoNotificationState(void *,bool) override {return kIOReturnSuccess;}')
assert original[a:b] in qualified,'Notification change beyond the exact Review28 delta'

def method(name):
 start=s.index(name);brace=s.index('{',start);depth=0
 for at in range(brace,len(s)):
  depth+=(s[at]=='{')-(s[at]=='}')
  if not depth:return s[start:at+1].replace('override','')
methods='\n'.join(method(n)for n in ['bool known(', 'void forget(', 'bool remember(', 'bool producerComplete(', 'bool refuseSwap(',
 'void kickOnce(', 'bool validateSwap(', 'void kickSwapQueue(', 'bool cancelSwapsAfterTimeout(', 'void frame('])
fixture=json.loads((R/'UniXNU-b5q/scripts/legacy-display-26C5035r.json').read_text())
r=fixture['request'];constants='\n'.join(f'constexpr unsigned {name}={r[key]};'for name,key in [
 ('kRequestRect0','rect0'),('kRequestRect1','rect1'),('kRequestMasks','masks'),('kRequestOptions','options'),('kRequestDims','dims'),('kRequestSurfaces','surfaces')])
h=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cstdarg>
#include <string>
#include <vector>
#include "B5qDpDisplay.h"
#include "NativeLegacyRequest.h"
using IOReturn=int;using OSObject=void;
constexpr int kIOReturnSuccess=0,kIOReturnNotReady=1;
std::vector<std::string> logs;
void IOLog(const char *format,...){char text[1024];va_list args;va_start(args,format);vsnprintf(text,sizeof text,format,args);va_end(args);logs.emplace_back(text);}
struct OriginalLegacySwapRequest{uint8_t bytes[4096]{};};
class IOMemoryDescriptor{public:uint64_t length=1920*1080*4;uint64_t getLength(){return length;}};
struct Surface {
 IOMemoryDescriptor memory;uint64_t width=1920,height=1080,stride=1920*4,bytes=1920*1080*4;
 unsigned format=0x42475241,planes=0;bool type=true;
 bool metaCast(const char *name){assert(!strcmp(name,"IOSurface"));return type;}
};
#undef OSObject
// Surface has precisely the source fields consumed by this adapter.
#define OSObject Surface
IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *s){return &s->memory;}
uint64_t native_legacy_surface_width(OSObject *s){return s->width;}
uint64_t native_legacy_surface_height(OSObject *s){return s->height;}
uint64_t native_legacy_surface_stride(OSObject *s){return s->stride;}
uint64_t native_legacy_surface_allocation(OSObject *s){return s->bytes;}
unsigned native_legacy_surface_format(OSObject *s){return s->format;}
unsigned native_legacy_surface_planes(OSObject *s){return s->planes;}
struct IOTimerEventSource{unsigned ticks=0,cancels=0;void setTimeoutUS(unsigned us){assert(us==200);ticks++;}void cancelTimeout(){cancels++;}};
struct IOWorkLoop {
 IOReturn runAction(IOReturn (*action)(OSObject *,void *,void *,void *,void *),void *,void *arg){return action(nullptr,arg,nullptr,nullptr,nullptr);}
};
unsigned vsyncs=0,producerSubmitted=5,producerDone=4;bool producerKnown=true;
bool native_adreno_fences(uint32_t *submitted,uint32_t *done){*submitted=producerSubmitted;*done=producerDone;return producerKnown;}
void native_legacy_vsync_notify(void *,uint64_t time,uint64_t continuous,uint64_t interval){assert(time&&continuous&&interval);vsyncs++;}
uint64_t mach_continuous_time(){return 1;}
uint64_t mach_absolute_time(){return 500;}
void nanoseconds_to_absolutetime(uint64_t ns,uint64_t *time){*time=ns;}
struct IOMobileFramebufferLegacy {
 const OriginalLegacySwapRequest *head=nullptr,*current=nullptr;unsigned completions=0;
 const OriginalLegacySwapRequest *pendingSwapRequest(){return head;}
 bool activateOnlyPendingSwap(const OriginalLegacySwapRequest *r){if(!r||r!=head||current)return false;current=head;head=nullptr;return true;}
 void completeCurrentSwap(){assert(current);current=nullptr;completions++;}
};
'''
# Override exists only in the actual source; the simple host base models
# only the original family's documented queue activation/completion.
decl=r'''
struct B5qDpDisplay:IOMobileFramebufferLegacy {
 struct Config{B5qDp::Mode mode;void *context;bool (*present)(void *,IOMemoryDescriptor *,uint64_t,bool,uint64_t);}config;
 IOTimerEventSource timer,*fenceTimer=&timer;IOWorkLoop loop;
 bool live=true,closing=false,kicking=false,rekick=false,fenceCaptured=false;
 const OriginalLegacySwapRequest *validated[8]{},*offered=nullptr,*fenceFor=nullptr;
 uint64_t generation=0,offeredTag=0,frames=0,retired=0,pendingSwapTime=0;uint32_t fenceTarget=0;
 uint32_t swapRefusals=0;
 IOWorkLoop *getWorkLoop(){return &loop;}bool isClosing(){return closing;}
'''
test=r'''
};
struct Backend {unsigned offers=0;bool accept=true;uint64_t tag=0;
 static bool present(void *context,IOMemoryDescriptor *memory,uint64_t stride,bool blank,uint64_t tag){
  auto &b=*static_cast<Backend*>(context);assert(tag);assert(blank?(!memory&&!stride):(memory&&stride>=1920*4));b.offers++;b.tag=tag;return b.accept;
 }
};
void word(OriginalLegacySwapRequest &r,unsigned off,uint32_t value){memcpy(r.bytes+off,&value,4);}
void setup(B5qDpDisplay &display,Backend &backend){display.config={{148500,1920,1080,280,45,88,44,4,5,true,true},&backend,Backend::present};}
OriginalLegacySwapRequest request(Surface *surface){
 OriginalLegacySwapRequest r;word(r,kRequestDims,1920);word(r,kRequestDims+4,1080);
 word(r,kRequestMasks,1);word(r,kRequestMasks+4,surface?0:1);
 for(unsigned off:{kRequestRect0,kRequestRect1}){word(r,off+8,1920);word(r,off+12,1080);}
 memcpy(r.bytes+kRequestSurfaces,&surface,8);return r;
}
int main(){unsigned cases=0;
 for(unsigned bad=0;bad<19;bad++){
  B5qDpDisplay d;Backend b;setup(d,b);Surface surface;auto r=request(&surface);
  if(bad==0)surface.planes=2;if(bad==1)surface.format=0x62336138;if(bad==2)surface.width=1919;
  if(bad==3)surface.height=1079;if(bad==4)surface.stride=1920*4-1;if(bad==5)surface.stride=UINT64_MAX;
  if(bad==6)surface.bytes=1;if(bad==7)surface.memory.length=1;if(bad==8)surface.type=false;
  if(bad==9)word(r,kRequestDims,640);if(bad==10)word(r,kRequestRect1+4,1);
  if(bad==11)word(r,kRequestOptions,1);if(bad==12)word(r,kRequestMasks,3);
  if(bad==13)word(r,kRequestMasks+8,1);if(bad==14)memcpy(r.bytes+kRequestSurfaces+8,&d.config.context,8);
  if(bad==15)d.live=false;if(bad==16)d.closing=true;if(bad==17)word(r,kRequestRect0+8,1919);
  if(bad==18)word(r,kRequestOptions+8,1);
  logs.clear();assert(!d.validateSwap(&r)&&!d.known(&r));assert(logs.size()==1);
  for(const char *field:{"live=","closing=","dims=","fmt=","planes=","stride=","masks=","options="})assert(logs[0].find(field)!=std::string::npos);
  if(bad==0)assert(logs[0].find("planes=2")!=std::string::npos);
  if(bad==1)assert(logs[0].find("fmt=62336138")!=std::string::npos);
  if(bad==9)assert(logs[0].find("dims=640x1080")!=std::string::npos);
  if(bad==15)assert(logs[0].find("live=0")!=std::string::npos);
  if(bad==16)assert(logs[0].find("closing=1")!=std::string::npos);
  d.head=&r;d.kickSwapQueue();assert(!b.offers&&!d.completions);cases++;
 }
 {B5qDpDisplay d;Backend b;setup(d,b);Surface surface;auto r=request(&surface);assert(d.validateSwap(&r));d.head=&r;
  producerKnown=false;d.kickSwapQueue();assert(!b.offers&&d.timer.ticks==1);
  producerKnown=true;producerSubmitted=5;producerDone=4;d.kickSwapQueue();assert(!b.offers&&d.fenceCaptured&&d.fenceTarget==5);
  producerDone=5;d.kickSwapQueue();assert(b.offers==1&&d.offered==&r&&d.offeredTag==b.tag&&!d.completions);
  auto tag=b.tag;d.frame(0,1,100);assert(!d.completions&&d.offered==&r);d.frame(tag,2,200);
  assert(d.completions==1&&d.retired==1&&!d.offered&&!d.known(&r));d.frame(tag,3,300);assert(d.completions==1);cases++;
 }
 {B5qDpDisplay d;Backend b;setup(d,b);auto r=request(nullptr);assert(d.validateSwap(&r));d.head=&r;
  d.kickSwapQueue();const auto old=b.tag;assert(!d.cancelSwapsAfterTimeout()&&!d.offered&&!d.known(&r));
  Surface surface;auto next=request(&surface);d.head=&next;assert(d.validateSwap(&next));d.kickSwapQueue();const auto current=b.tag;assert(current>old);
  d.frame(old,1,100);assert(!d.completions&&d.offeredTag==current);
  d.frame(current,2,200);assert(d.completions==1&&d.retired==1);cases++;
 }
 {B5qDpDisplay d;Backend b;setup(d,b);Surface surface;OriginalLegacySwapRequest r[9];
  logs.clear();for(unsigned i=0;i<9;i++){r[i]=request(&surface);assert(d.validateSwap(&r[i])==(i<8));}
  assert(logs.size()==1&&logs[0].find("reason=queue-full")!=std::string::npos);cases++;
 }
 {B5qDpDisplay d;Backend b;setup(d,b);Surface surface;auto r=request(&surface);logs.clear();
  assert(d.validateSwap(&r)&&logs.empty());d.closing=true;assert(!d.validateSwap(&r)&&!d.known(&r));d.closing=false;
  word(r,kRequestDims,640);for(unsigned i=0;i<40;i++)assert(!d.validateSwap(&r));
  assert(logs.size()==8&&d.swapRefusals==8&&logs.back().find("refused #8")!=std::string::npos);cases++;
 }
 {B5qDpDisplay d;Backend b;setup(d,b);logs.clear();
  assert(!d.validateSwap(nullptr)&&logs.size()==1&&logs[0].find("request=0")!=std::string::npos);cases++;
 }
 {B5qDpDisplay d;Backend b;setup(d,b);auto r=request(nullptr);assert(d.validateSwap(&r));d.head=&r;b.accept=false;
  d.kickSwapQueue();assert(!d.offered&&!d.completions);b.accept=true;d.kickSwapQueue();assert(d.offered);
  d.closing=true;auto n=vsyncs;d.frame(b.tag,1,100);assert(vsyncs==n&&!d.completions);cases++;
 }
 printf("PASS external IOMFB %u production validation/fence/latch-tag/cancel/stale-callback cases ASanUBSan; original 53-line notification packing preserved\n",cases);
}
'''
with tempfile.TemporaryDirectory(prefix='b5q-dp-display-')as td:
 t=Path(td);(t/'test.cpp').write_text(h+constants+decl+methods+test)
 subprocess.run([*CXX,'-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-Wno-address','-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-I'+str(R/'UniXNU-b5q/package'),'-I'+str(R/'sources/UniXNU/drivers/GopFramebuffer'),str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 subprocess.run([str(t/'test')],check=True)

# Execute the actual property builders and registration/client methods with
# retained IOKit containers. Allocation failures also check release paths.
property_methods='\n'.join(method(n)for n in [
 'static bool number(', 'static bool string(', 'static OSDictionary *point(', 'static bool putPoint(',
 'bool displayAttributes(', 'bool syncIdentity(', 'static void ident(', 'bool publishMode(', 'bool configure(',
 'bool startHardware(', 'bool start(IOService *provider)', 'void stop(IOService *provider)', 'bool disconnectFailed(', 'bool disconnect(', 'void registerService(', 'IOReturn newUserClient('])
properties=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cstdarg>
#include <map>
#include <string>
#include <vector>
#include "B5qDpDisplay.h"
#include "B5qDpIoav.h"
using IOReturn=int;using IOOptionBits=unsigned;using UInt32=uint32_t;using task_t=void *;
constexpr int kIOReturnSuccess=0,kIOReturnNotReady=1,kIOServiceSynchronous=1;
int liveObjects=0,allocationCountdown=-1;
bool allocation(){if(allocationCountdown<0)return true;if(!allocationCountdown)return false;allocationCountdown--;return true;}
struct OSObject {
 unsigned refs=1;OSObject(){liveObjects++;}virtual ~OSObject(){liveObjects--;}
 void retain(){refs++;}void release(){assert(refs);if(!--refs)delete this;}
};
static_assert(sizeof(OSObject)<=16);
struct OSBoolean:OSObject{bool value;explicit OSBoolean(bool v):value(v){}};
OSBoolean trueValue(true),falseValue(false);OSBoolean *kOSBooleanTrue=&trueValue,*kOSBooleanFalse=&falseValue;
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
#define OSDynamicCast(type,p) dynamic_cast<type*>(p)
struct OSNumber:OSObject {
 uint64_t value;explicit OSNumber(uint64_t v):value(v){}
 static OSNumber *withNumber(uint64_t v,unsigned bits){assert(bits==32);return allocation()?new OSNumber(v):nullptr;}
};
struct OSString:OSObject {
 std::string value;explicit OSString(const char *v):value(v){}
 static OSString *withCString(const char *v){return allocation()?new OSString(v):nullptr;}
};
struct OSDictionary:OSObject {
 std::map<std::string,OSObject*> values;
 ~OSDictionary(){for(auto &v:values)v.second->release();}
 static OSDictionary *withCapacity(unsigned){return allocation()?new OSDictionary:nullptr;}
 bool setObject(const char *key,OSObject *value){assert(value);value->retain();auto &slot=values[key];if(slot)slot->release();slot=value;return true;}
 OSObject *getObject(const char *key){auto it=values.find(key);return it==values.end()?nullptr:it->second;}
};
struct OSArray:OSObject {
 std::vector<OSObject*> values;~OSArray(){for(auto *v:values)v->release();}
 static OSArray *withCapacity(unsigned){return allocation()?new OSArray:nullptr;}
 bool setObject(OSObject *v){v->retain();values.push_back(v);return true;}
};
struct OSData:OSObject {
 std::vector<uint8_t> bytes;OSData(const void *p,unsigned n):bytes(static_cast<const uint8_t*>(p),static_cast<const uint8_t*>(p)+n){}
 static OSData *withBytes(const void *p,unsigned n){return allocation()?new OSData(p,n):nullptr;}
};
struct Element:OSObject {
 uint8_t storage[64]{};OSArray *colors=nullptr;~Element(){OSSafeReleaseNULL(colors);}
};
OSObject *native_legacy_ioav_timing(const void *,uint32_t,uint32_t){return allocation()?new Element:nullptr;}
OSObject *native_legacy_ioav_color(uint32_t,unsigned,unsigned,unsigned,unsigned,unsigned,bool,void*,void*,void*,void*){return allocation()?new Element:nullptr;}
void native_legacy_ioav_timing_colors(OSObject *o,OSArray *colors){auto *e=static_cast<Element*>(o);colors->retain();OSSafeReleaseNULL(e->colors);e->colors=colors;}
std::vector<std::string> events,logs;std::string failIdentityKey;bool identityAvailable=true;
void IOLog(const char *format,...){char text[512];va_list args;va_start(args,format);vsnprintf(text,sizeof text,format,args);va_end(args);logs.emplace_back(text);}
class IOService:public OSObject {
public:
 OSDictionary properties;bool framebuffer=false,registered=false,attached=false;
 IOService *parent=nullptr;unsigned terminations=0;
 bool init(){return true;}bool attach(IOService *p){assert(p);parent=p;attached=true;return true;}
 IOService *getProvider(){return parent;}
 void terminate(unsigned){terminations++;}
 void detach(IOService *){assert(attached);parent=nullptr;attached=false;}void setName(const char*){}
 bool setProperty(const char *key,OSObject *v){if(!framebuffer&&key==failIdentityKey)return false;return properties.setObject(key,v);}
 bool setProperty(const char *key,uint64_t v,unsigned bits){auto *n=OSNumber::withNumber(v,bits);bool ok=n&&setProperty(key,n);OSSafeReleaseNULL(n);return ok;}
 bool setProperty(const char *key,bool v){return setProperty(key,v?kOSBooleanTrue:kOSBooleanFalse);}
 OSObject *getProperty(const char *key){return properties.getObject(key);}
 void registerService(IOOptionBits=0){registered=true;events.push_back(framebuffer?"framebuffer-register":"identity-register");}
};
struct OSMetaClass{static OSObject *allocClassWithName(const char *name){assert(!strcmp(name,"AppleDisplay"));return identityAvailable?new IOService:nullptr;}};
struct IOTimerEventSource:OSObject {
 void cancelTimeout(){}
 static IOTimerEventSource *timerEventSource(OSObject *,void (*)(OSObject *,IOTimerEventSource *)){return new IOTimerEventSource;}
};
struct IOWorkLoop {
 IOReturn actionStatus=0;
 IOReturn runAction(IOReturn (*action)(OSObject *,void *,void *,void *,void *),OSObject *owner,void *arg){return actionStatus?actionStatus:action(owner,arg,nullptr,nullptr,nullptr);}
 IOTimerEventSource *timer=nullptr;
 int addEventSource(IOTimerEventSource *p){assert(!timer);timer=p;return 0;}
 void removeEventSource(IOTimerEventSource *p){assert(timer==p);timer=nullptr;}
};
struct IOUserClient{};IOUserClient fakeClient;
struct OriginalLegacyStateRequest{unsigned a,b,c,d,e;unsigned padding[1];};
struct IOMobileFramebufferLegacy:IOService {
 IOWorkLoop loop;bool defaultSurface=false,stopped=false,haveLoop=true;unsigned clientCalls=0;IOReturn clientStatus=0;
 IOMobileFramebufferLegacy(){framebuffer=true;}
 virtual bool startHardware()=0;
 bool start(IOService *){return startHardware();}void stop(IOService *){stopped=true;}
 IOWorkLoop *getWorkLoop(){return haveLoop?&loop:nullptr;}
 bool installDefaultSurface(unsigned w,unsigned h){assert(w==1920&&h==1080);defaultSurface=true;return true;}
 void installBootDimensions(unsigned w,unsigned h){assert(w==1920&&h==1080);}
 void releaseDefaultSurface(){defaultSurface=false;}
 void applyStateRequest(OriginalLegacyStateRequest *s,bool){assert(s->d<=1);events.push_back("state");}
 IOReturn newUserClient(task_t,void *,UInt32,IOUserClient **client){clientCalls++;if(!clientStatus&&client)*client=&fakeClient;return clientStatus;}
};
bool native_legacy_set_refresh_properties(void *){events.push_back("refresh");return true;}
void native_legacy_hotplug_notify(void *p,uint64_t connected){assert(static_cast<IOMobileFramebufferLegacy*>(p)->registered&&connected<=1);events.push_back(connected?"connected":"disconnected");}
struct B5qDpDisplay:IOMobileFramebufferLegacy {
 B5qDpDisplayConfig config{};B5qDp::Modes parsedModes;IOTimerEventSource *fenceTimer=nullptr;IOService *identity=nullptr;
 bool live=false,resourcesStopped=false,teardownPinned=false;uint32_t closing=0,hotplugPublished=0,firstUserClient=0,disconnectFailures=0;
 const void *offered=nullptr,*validated[8]{},*fenceFor=nullptr;uint64_t offeredTag=0;
 static constexpr uint64_t kDisplayColorID=100,kDisplayTimingID=1000;
 bool isClosing(){return closing!=0;}
 static void fenceFired(OSObject *,IOTimerEventSource *){}
 ~B5qDpDisplay(){if(identity){identity->detach(this);identity->release();}if(fenceTimer){loop.removeEventSource(fenceTimer);fenceTimer->release();}}
'''
property_tests=r'''
};
OSDictionary *dict(OSDictionary *d,const char *key){auto *v=dynamic_cast<OSDictionary*>(d->getObject(key));assert(v);return v;}
uint64_t num(OSDictionary *d,const char *key){auto *v=dynamic_cast<OSNumber*>(d->getObject(key));assert(v);return v->value;}
std::string str(OSDictionary *d,const char *key){auto *v=dynamic_cast<OSString*>(d->getObject(key));assert(v);return v->value;}
void checksum(uint8_t *e){e[127]=0;uint8_t sum=0;for(unsigned i=0;i<127;i++)sum+=e[i];e[127]=uint8_t(-sum);}
void configure(B5qDpDisplay &d,unsigned scenario=0){
 B5qDpDisplayConfig c{};c.context=&d;c.present=[](void*,IOMemoryDescriptor*,uint64_t,bool,uint64_t){return false;};c.drain=[](void*){return true;};
 c.mode={148500,1920,1080,280,45,88,44,4,5,true,true};c.edidBytes=128;
 auto *e=c.edid;const uint8_t magic[]={0,255,255,255,255,255,255,0};memcpy(e,magic,8);
 e[8]=0x4c;e[9]=0x2d;e[10]=0x34;e[11]=0x12;e[12]=0x44;e[13]=0x33;e[14]=0x22;e[15]=0x11;
 e[18]=1;e[19]=4;e[20]=128;e[21]=52;e[22]=29;e[23]=120;e[24]=0x80;
 const uint16_t xy[]={696,328,271,707,154,61,320,337};
 for(unsigned i=0;i<8;i++){e[27+i]=xy[i]>>2;e[25+i/4]|=(xy[i]&3)<<(6-2*(i%4));}
 const uint8_t dtd[]={0x02,0x3a,0x80,0x18,0x71,0x38,0x2d,0x40,0x58,0x2c,0x45,0,0xfd,0x1e,0x11,0,0,0x1e};memcpy(e+54,dtd,sizeof dtd);
 e[75]=0xfc;memcpy(e+77,"Test DP   \n  ",13);
 if(scenario==1){memset(e+25,0,10);e[23]=255;e[24]=0;}
 if(scenario==2){e[21]=0;e[24]|=4;}
 if(scenario==3){e[22]=0;e[23]=255;}
 if(scenario==4){e[126]=1;c.edidBytes=256;e[128]=2;e[129]=3;e[130]=8;e[132]=0xe3;e[133]=6;e[134]=4;e[135]=1;checksum(e+128);}
 if(scenario==5){e[8]=e[9]=0;memset(e+72,0,18);}
 if(scenario==6){memset(e+25,0,10);for(unsigned i=0;i<8;i++)e[27+i]=64;}
 if(scenario==7){e[27]=255;e[28]=255;}
 checksum(e);assert(d.configure(c));
}
void pointEquals(OSDictionary *d,const char *key,unsigned x,unsigned y){auto *p=dict(d,key);assert(num(p,"X")==x&&num(p,"Y")==y);}
int main(){const int baseline=liveObjects;unsigned cases=0;
 for(unsigned scenario=0;scenario<=7;scenario++){
  {B5qDpDisplay d;configure(d,scenario);assert(d.publishMode());auto *a=dict(&d.properties,"DisplayAttributes");
   assert(d.getProperty("IODisplayAttributes")==a&&!a->getObject("DisplayCSProfile"));
   assert(a->getObject("SupportsPQEOTF")==kOSBooleanFalse&&num(a,"ContinuousFrequencySupport")==0);
   assert(a->getObject("SupportsStandby")==((d.config.edid[24]&0x80)?kOSBooleanTrue:kOSBooleanFalse));
   assert(num(a,"NativeFormatHorizontalPixels")==1920&&num(a,"NativeFormatVerticalPixels")==1080);
   assert(num(a,"PreciseAspectRatio")==uint64_t(1920)*65536/1080);
   auto *p=dict(a,"ProductAttributes");assert(num(p,"ProductID")==0x1234&&num(p,"SerialNumber")==0x11223344);
   assert(str(p,"ManufacturerID")== (scenario==5?"UNK":"SAM"));assert(str(p,"ProductName")== (scenario==5?"DP Display":"Test DP"));
   const bool fallback=scenario==1||scenario==2||scenario==6||scenario==7;
   assert(a->getObject("DefaultColorSpaceIsSRGB")== (fallback?kOSBooleanTrue:kOSBooleanFalse));
   auto *chroma=dict(a,"Chromaticity"),*white=dict(a,"DefaultWhitePoint");
   if(fallback){pointEquals(chroma,"Red",41943,21627);pointEquals(chroma,"Green",19661,39322);pointEquals(chroma,"Blue",9830,3932);assert(num(white,"X")==20493&&num(white,"Y")==21561);}
   else{pointEquals(chroma,"Red",696*64,328*64);pointEquals(chroma,"Green",271*64,707*64);pointEquals(chroma,"Blue",154*64,61*64);assert(num(white,"X")==320*64&&num(white,"Y")==337*64);}
   assert(num(white,"Gamma")==144179);
   if(scenario==2||scenario==3)assert(!a->getObject("MaxHorizontalImageSize")&&!a->getObject("MaxVerticalImageSize"));
   else assert(num(a,"MaxHorizontalImageSize")==52&&num(a,"MaxVerticalImageSize")==29);
   auto *edid=dynamic_cast<OSData*>(d.getProperty("NativeDisplayEDID"));assert(edid&&edid->bytes.size()==d.config.edidBytes&&!memcmp(edid->bytes.data(),d.config.edid,d.config.edidBytes));
   assert(d.getProperty("IODisplayEDID")==edid);cases++;
  }assert(liveObjects==baseline);
 }
 {B5qDpDisplay d;configure(d);d.config.edid[23]=140;assert(d.publishMode());assert(num(dict(dict(&d.properties,"DisplayAttributes"),"DefaultWhitePoint"),"Gamma")==157286);cases++;}
 assert(liveObjects==baseline);
 {B5qDpDisplay d;configure(d);IOService provider;events.clear();assert(d.start(&provider)&&d.identity&&d.identity->registered&&!d.registered);
  assert((events==std::vector<std::string>{"identity-register","state","refresh"}));
  for(const char *key:{"DisplayAttributes","IODisplayAttributes","IODisplayEDID","DisplayVendorID","DisplayProductID"})assert(d.identity->getProperty(key)==d.getProperty(key));
  d.registerService(0);assert(events[events.size()-2]=="framebuffer-register"&&events.back()=="connected");
  d.registerService(0);unsigned connected=0;for(auto &e:events)connected+=e=="connected";assert(connected==1);
  logs.clear();IOUserClient *client=nullptr;assert(d.newUserClient(nullptr,nullptr,7,&client)==0&&client==&fakeClient);
  assert(logs.size()==1&&logs[0].find("firstUserClient type=7 status=0x0 client=1 live=1 closing=0")!=std::string::npos);
  d.clientStatus=-5;for(unsigned i=0;i<16;i++)assert(d.newUserClient(nullptr,nullptr,9,nullptr)==-5);
  assert(d.clientCalls==17&&logs.size()==1);
  auto *identity=d.identity;identity->retain();
  d.stop(&provider);assert(d.stopped&&d.resourcesStopped&&!d.live&&!d.identity&&!d.fenceTimer&&!d.defaultSurface);
  assert(identity->terminations==1&&!identity->getProvider());identity->release();
  const auto stoppedEvents=events;d.stop(&provider);assert(events==stoppedEvents);cases++;
 }
 assert(liveObjects==baseline);
 {B5qDpDisplay d;configure(d);d.clientStatus=-5;logs.clear();assert(d.newUserClient(nullptr,nullptr,9,nullptr)==-5);
  assert(logs.size()==1&&logs[0].find("client=0 live=0 closing=0")!=std::string::npos);cases++;}
 for(bool closing:{false,true}){B5qDpDisplay d;configure(d);d.live=closing;d.closing=closing;events.clear();d.registerService(0);assert(events==std::vector<std::string>{"framebuffer-register"});cases++;}
 for(const char *key:{"IODisplayEDID","DisplayVendorID","DisplayProductID","DisplayAttributes","IODisplayAttributes"}){
  {B5qDpDisplay d;configure(d);IOService provider;failIdentityKey=key;events.clear();assert(!d.start(&provider));failIdentityKey.clear();
   assert(!d.identity&&!d.fenceTimer&&!d.loop.timer&&!d.defaultSurface&&d.stopped&&events.empty());cases++;
  }assert(liveObjects==baseline);
 }
 {B5qDpDisplay d;configure(d);IOService provider;identityAvailable=false;assert(!d.start(&provider));identityAvailable=true;
  assert(!d.identity&&!d.fenceTimer&&!d.defaultSurface&&d.stopped);cases++;}
 assert(liveObjects==baseline);
 for(unsigned failure=0;failure<3;failure++){
  B5qDpDisplay d;configure(d);d.live=true;d.registered=true;logs.clear();events.clear();
  if(failure==0)d.config.drain=[](void*){return false;};
  if(failure==1)d.haveLoop=false;
  if(failure==2)d.loop.actionStatus=-7;
  for(unsigned i=0;i<12;i++)assert(!d.disconnect()&&d.live&&d.closing);
  assert(logs.size()==4&&d.disconnectFailures==4&&events.empty());
  const char *steps[]={"step=drain","step=work-loop","step=run-action"};
  for(auto &log:logs)assert(log.find(steps[failure])!=std::string::npos&&log.find("workLoop=")!=std::string::npos&&log.find("closing=1")!=std::string::npos);
  if(failure==2)assert(logs[0].find("status=0xfffffff9")!=std::string::npos);
  d.haveLoop=true;d.loop.actionStatus=0;d.config.drain=[](void*){return true;};assert(d.disconnect()&&!d.live);
  assert((events==std::vector<std::string>{"disconnected","state"}));cases++;
 }
 for(unsigned revision:{3u,4u}){B5qDpDisplay d;configure(d);d.config.edid[19]=revision;d.config.edid[24]|=1;
  assert(d.publishMode()&&num(dict(&d.properties,"DisplayAttributes"),"ContinuousFrequencySupport")==0);cases++;}
 assert(liveObjects==baseline);
 bool reachedSuccess=false;
 for(int failAt=0;failAt<256&&!reachedSuccess;failAt++){
  {B5qDpDisplay d;configure(d);allocationCountdown=failAt;reachedSuccess=d.publishMode();allocationCountdown=-1;}
  assert(liveObjects==baseline);cases++;
 }
 assert(reachedSuccess);
 printf("PASS external DP %u property/EDID/sRGB/identity/post-register-hotplug/first-client/allocation-failure cases ASanUBSan\n",cases);
}
'''
with tempfile.TemporaryDirectory(prefix='b5q-dp-properties-')as td:
 t=Path(td);(t/'test.cpp').write_text(properties+property_methods+property_tests)
 subprocess.run([*CXX,'-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-Wno-missing-field-initializers','-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-I'+str(R/'UniXNU-b5q/package'),str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 subprocess.run([str(t/'test')],check=True)
