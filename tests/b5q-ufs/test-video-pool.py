#!/usr/bin/env python3
"""Exercise real dynamic Iris MMU/CB ownership and IOSurface lookup lifetimes."""
from pathlib import Path
import subprocess,tempfile,sys
R=Path(__file__).resolve().parents[2]
kit=R/'UniXNU/kits/ArmSmmu4K';iris=R/'sources/UniXNU-sheng/drivers/QcomIris'
with tempfile.TemporaryDirectory(prefix='b5q-iris-live-')as td:
 t=Path(td);objects=[]
 flags=['-O1','-g','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-I'+str(kit),'-I'+str(iris/'include'),'-I'+str(R/'UniXNU-b5q/package')]
 for p in [iris/'src/IrisMmu.c',iris/'src/IrisIova.c',*[kit/n for n in ['ArmSmmu4K.c','ArmSmmu4KContext.c','ArmSmmu4KProgram.c','ArmSmmu4KLive.c']]]:
  obj=t/(p.stem+'.o');subprocess.run(['cc','-std=c11',*flags,'-c',str(p),'-o',str(obj)],check=True);objects.append(str(obj))
 subprocess.run(['c++','-std=c++17',*flags,'-Wno-misleading-indentation',str(R/'tests/b5q-ufs/test-media-dma.cpp'),*objects,'-o',str(t/'test')],check=True)
 subprocess.run([t/'test'],check=True)

# Exercise the actual generated host request decoder, including malformed
# metadata and bounded logging. The installed kernel owns all surface IDs.
import importlib.util,json,os,sys
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
from b5q_video import prepare
def function(text,signature):
 a=text.index(signature);b=text.index('{',a)+1;depth=1
 while depth:depth+=(text[b]=='{')-(text[b]=='}');b+=1
 return text[a:b]
def run_code(code,suffix='cpp'):
 with tempfile.TemporaryDirectory(prefix='b5q-2535-test-')as td:
  t=Path(td);p=t/('test.'+suffix);p.write_text(code)
  subprocess.run(['c++'if suffix=='cpp'else'cc','-std=c++17'if suffix=='cpp'else'-std=gnu11','-Wall','-Wextra','-Werror','-Wno-format','-Wno-misleading-indentation','-Wno-sign-compare','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-I'+str(R/'UniXNU-b5q/package'),'-I'+str(R/'sources/UniXNU-sheng/drivers/QcomIris/kernel'),str(p),'-o',str(t/'test')],check=True)
  subprocess.run([t/'test'],check=True)
with tempfile.TemporaryDirectory(prefix='b5q-vt2535-')as td:
 t=Path(td);(t/'linux').symlink_to(R/'artifacts/b5q-p4-work/target/generated-video/linux',target_is_directory=True)
 prepare(R/'sources/UniXNU-sheng',R/'sources/UniXNU-sm8550-common/kits/Sm8550Platform',t,fetch=False)
 lease_header=(t/'B5qVideoLookupLease.h').read_text();lease=lease_header[lease_header.index('class B5qLookupLease {'):lease_header.index('int b5q_iris_media_qbuf(')]
 media_source=(t/'IrisMedia.cpp').read_text()
 source=(t/'VtHost.cpp').read_text();unknown=function(source,'void b5qUnknownMessage(')
 assert 'replyStatus(c,h,s?-12782:-12903)'in source
 assert 'lookupSelector=SurfaceCreatePort'in source and 'lookupSelector=SurfaceLookupFromPort'in source
code=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <vector>
#include <string>
#include "B5qUsbHostEvent.h"
#include "VtWire.h"
using namespace vtwire;
std::vector<std::string> messages;
template<class... T>void IOLog(const char *format,T... values){char line[512];snprintf(line,sizeof line,format,values...);messages.emplace_back(line);}
UNKNOWN
int main(){
 uint8_t message[256]{};uint8_t uuid[16]{};Writer writer(message,sizeof message);
 writer.header(cc("dcap"),FlagRequest,uuid,1);writer.u32(cc(",ver"),6);writer.s32(cc(",cod"),int32_t(cc("hvc1")));
 Header header;assert(vtwire::header(message,writer.size(),header));b5qUnknownMessage(header,message,writer.size());
 bool version=false,codec=false;for(const auto &s:messages){version|=s.find("version_valid=1 version=6")!=std::string::npos;codec|=s.find("codec_valid=1 codec=68766331")!=std::string::npos;}assert(version&&codec);
 messages.clear();for(unsigned i=0;i<20;i++)b5qUnknownMessage(header,message,writer.size());
 unsigned details=0;for(const auto &s:messages)details+=s.find("request-details")!=std::string::npos;assert(details==15);
 memset(message,0,sizeof message);Writer tile(message,sizeof message);tile.header(cc("dsts"),FlagRequest,uuid,2);
 assert(vtwire::header(message,tile.size(),header));b5qUnknownMessage(header,message,tile.size());
 puts("PASS production Hub control/failed-status/no-cookie reads, four dequeue TRBs/bounds and real VT version/codec parser/bounds");
}
'''.replace('UNKNOWN',unknown)
run_code(code)

# Real generated lookup + release + LRU under a strict client-handle model.
# Lookup handles live in client+0x108; selector1 searches a different array.
# Last client destruction must remove every mapping, including restricted clients. No guest-owned reference may ever be released.
lookup=function(source,'bool lookupSurface(')
cache=function(source,'void b5qRememberSurface(')
forget=function(source,'void forgetSurfaces(')
view=lease+source[source.index('struct SurfaceView {'):source.index('constexpr uint32_t LockResultBytes')]
run_code(r"""
#include <cstdint>
#include <cstring>
#include <cassert>
#include <cstdlib>
#include <cstdio>
#include <algorithm>
#include "VtWire.h"
using namespace vtwire;
static unsigned opened,closed,lookups,releases,refs,maps,ports,portId,mode;
static bool restricted;static unsigned forbiddenCalls;
struct Gate{bool held=false;unsigned locks=0;}surfaceGate,replyGate;
void IOLockLock(Gate *g){assert(!g->held);g->held=true;g->locks++;}
void IOLockUnlock(Gate *g){assert(g->held);g->held=false;}
void unlocked(){assert(!surfaceGate.held&&!replyGate.held);}
struct IOUserClient{
 unsigned id=0;bool done=false,owned=false;
 void clientClose(){unlocked();assert(owned&&!done);done=true;closed++;}
 void release(){unlocked();assert(owned&&done);if(id){assert(refs&&maps);refs--;maps--;releases++;}delete this;}
};
struct OSString{const char *getCStringNoCopy(){return "guest";}};
#define OSDynamicCast(type,value) static_cast<type*>(nullptr)
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
constexpr int kIOReturnSuccess=0,kIOReturnBadArgument=-1;
using IOReturn=int;using mach_port_name_t=unsigned;
constexpr unsigned SurfaceLookup=4,SurfaceLookupFromPort=0x22,SurfaceCreatePort=0x23,LockResultBytes=0xc68,MaxCaptureBuffers=32;
void *IOMallocZero(unsigned n){return calloc(1,n);}void IOFree(void *p,unsigned){free(p);}
void failed(unsigned,int){}void *current_task(){return nullptr;}void *get_task_ipcspace(void*){return nullptr;}
void mach_port_deallocate(void*,unsigned port){assert(port==99&&ports);ports--;}
int proc_selfpid(){return 501;}void proc_name(int,char *p,int){strcpy(p,"guest");}
const char *kIOUserClientCreatorKey="creator";
template<class...T>void IOLog(const char*,T...){}template<class...T>void trace(const char*,T...){}
IOUserClient *openSurfaceClient(void*){opened++;auto *c=new IOUserClient;c->owned=true;return c;}
int surfaceMethod(IOUserClient *client,unsigned selector,const uint64_t *input,unsigned count,uint64_t *out,unsigned outCount,void *result,unsigned bytes){
 assert(client&&!client->done&&count==1+(selector==SurfaceCreatePort));
 if(selector==SurfaceCreatePort){assert(!client->owned&&outCount==1&&!result&&!bytes);*out=99;portId=*input;ports++;return 0;}
 assert(client->owned);
 if(selector==1){forbiddenCalls++;return int(0xe00002c2u);} // Separate created-surface array is empty.
 if(restricted&&(selector==4||selector==16)){forbiddenCalls++;return int(0xe00002e2u);}
 assert(!client->id&&bytes==0xc68&&!outCount);
 const unsigned id=selector==SurfaceLookupFromPort?portId:*input;
 assert(selector==SurfaceLookup||selector==SurfaceLookupFromPort);
 if(mode==3)return -99;
 auto u64=[&](unsigned at,uint64_t v){memcpy((char*)result+at,&v,8);};
 auto u32=[&](unsigned at,uint32_t v){memcpy((char*)result+at,&v,4);};
 if(mode==2){u64(0,UINT64_MAX);u32(0x18,id);return 0;}
 lookups++;refs++;maps++;client->id=id;
 u64(0,0x40000000);u64(0x20,16384);u32(0x18,id);u32(0x48,0x34323076);u32(0x58,mode==1?0:2);
 for(unsigned plane=0;plane<2;plane++){unsigned at=0x88+plane*0x98;u64(at,128);u64(at+8,plane?32:64);u64(at+0x18,plane?8192:0);u64(at+0x20,128);}return 0;
}
VIEW
LOOKUP
struct Client{};
struct Session{
 struct Entry{uint32_t id=0;SurfaceView view;uint64_t lastUsed=0;}known[48];
 unsigned knownCount=0;uint32_t v4l2=7;uint64_t knownSequence=0,knownReplaced=0,knownUncached=0,nextHostRequest=0;
 Gate *surfaceLock=&surfaceGate,*lock=&replyGate;bool replyHasSurface=false;uint8_t replyUuid[16]{},uuid[16]{};SurfaceView replySurface;Client *client=nullptr;
};
void sendToGuest(Client*,Writer&,const uint8_t*){unlocked();}
CACHE
FORGET
int main(){
 IOUserClient caller{},holder{};SurfaceView v;
 restricted=true;
 uint64_t input=7,out=0;uint8_t reply[0xc68]{};
 // Prove the mock enforces the actual restricted table before production runs.
 auto *probe=openSurfaceClient(nullptr);
 assert(surfaceMethod(probe,4,&input,1,nullptr,0,reply,sizeof reply)==int(0xe00002e2u));
 assert(surfaceMethod(probe,16,&input,1,&out,1,nullptr,0)==int(0xe00002e2u));
 assert(surfaceMethod(probe,1,&input,1,nullptr,0,nullptr,0)==int(0xe00002c2u));
 probe->clientClose();probe->release();forbiddenCalls=0;
 assert(lookupSurface(&caller,7,v,&holder)&&v.id==7&&v.planes==2&&v.lookupLease&&ports==0&&refs==1);
 assert(v.plane[1].offset==8192&&v.plane[0].bytesPerRow==128);v={};assert(refs==0&&maps==0&&lookups==releases);
 for(mode=1;mode<=3;mode++){assert(!lookupSurface(&caller,8,v,&holder)&&!v.lookupLease);assert(!refs&&!maps&&!ports&&lookups==releases&&opened==closed);}
 mode=0;
 for(bool sandbox:{false,true}){restricted=sandbox;
 {Session session;B5qLookupLease dma[6];
  for(unsigned id=1;id<=10000;id++){
   SurfaceView value;assert(lookupSurface(&caller,id,value,sandbox?&holder:nullptr));memcpy(value.poolUuid,&id,4);
   B5qLookupLease retired;IOLockLock(session.surfaceLock);
   b5qRememberSurface(&session,id,value,retired);IOLockUnlock(session.surfaceLock);retired.reset();
   if(id<=6)dma[id-1]=value.lookupLease;
   assert(refs<=49&&maps==refs&&opened-closed==refs);
  }
  assert(session.knownReplaced&&lookups-releases==refs);
  // Returning the current pool surface removes its cache reference; a real
  // mapping/borrower still protects the lookup until successful DMA unmap.
  unsigned at=0;while(at<session.knownCount&&session.known[at].id<=6)at++;
  assert(at<session.knownCount);auto borrowed=session.known[at].view.lookupLease;
  uint8_t uuid[1][16];memcpy(uuid[0],session.known[at].view.poolUuid,16);
  unsigned before=refs;session.replyHasSurface=true;session.replySurface=session.known[at].view;memcpy(session.replyUuid,uuid[0],16);
  const auto replacements=session.knownReplaced;const auto oldCount=session.knownCount;
  const auto surfaceLocks=surfaceGate.locks,replyLocks=replyGate.locks;
  forgetSurfaces(&session,uuid,1);assert(refs==before&&!session.replyHasSurface&&!session.replySurface.lookupLease);
  assert(surfaceGate.locks==surfaceLocks+1&&replyGate.locks==replyLocks+1);
  borrowed.reset();assert(refs==before-1);
  SurfaceView hole;assert(lookupSurface(&caller,10001,hole,sandbox?&holder:nullptr));B5qLookupLease retired;
  IOLockLock(session.surfaceLock);b5qRememberSurface(&session,10001,hole,retired);IOLockUnlock(session.surfaceLock);
  assert(!retired&&session.knownCount==oldCount&&session.known[at].id==10001&&session.knownReplaced==replacements);hole={};
  for(auto &entry:session.known)entry={};for(auto &owner:dma)owner.reset();
 }
 }
 assert(!forbiddenCalls&&!refs&&!maps&&!ports&&lookups==releases&&opened==closed&&!caller.done&&!holder.done);
 puts("PASS actual restricted22/unrestricted4 + client destruction + known-cache:10000 churn each, bounded mappings/references, Dfub releases cache only, DMA owners delay release, separate reply gate,hole reuse,unlocked clientClose/final-release,zero leaks and no guest release");
}
""".replace('VIEW',view).replace('LOOKUP',lookup).replace('CACHE',cache).replace('FORGET',forget))

# Actual production cache/lease code: repeated surfaces beyond48, mapped
# entries, borrowed replies, full-cache non-cached fallback and final close.
cache=function(source,'void b5qRememberSurface(')

run_code(r'''
#include <cstdint>
#include <cassert>
#include <cstdio>
static unsigned opened,closed;
struct IOUserClient {bool done=false;IOUserClient(){opened++;}void clientClose(){assert(!done);done=true;closed++;}void release(){assert(done);delete this;}};
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
LEASE
struct SurfaceView {B5qLookupLease lookupLease;};
struct Mapped {uint32_t mappedSurface=0;};
struct Session {
 struct Entry {uint32_t id=0;SurfaceView view;uint64_t lastUsed=0;}known[48];
 unsigned knownCount=0;uint32_t v4l2=7;uint64_t knownSequence=0,knownReplaced=0,knownUncached=0;
 Mapped capture[32],output[4];
};
template<class...T>void IOLog(const char*,T...){}
CACHE
static void insert(Session &s,unsigned id){SurfaceView v;B5qLookupLease retired;assert(v.lookupLease.adopt(new IOUserClient));b5qRememberSurface(&s,id,v,retired);}
int main(){
 {
  Session s;
  for(unsigned i=1;i<=400;i++){insert(s,i);assert(s.knownCount<=48);assert(opened-closed==s.knownCount);}
  assert(s.knownReplaced==352&&s.knownUncached==0);
  B5qLookupLease mediaMapping=s.known[0].view.lookupLease;
  const unsigned pinned=s.known[0].id;insert(s,401);assert(s.known[0].id==pinned);
  // Keep a real reply/encoder borrower of every slot: safe non-cached
  // lookup, with its own scoped lease, must still succeed and close.
  B5qLookupLease held[48];for(unsigned i=0;i<48;i++)held[i]=s.known[i].view.lookupLease;
  const unsigned before=closed;insert(s,402);assert(s.knownUncached==1&&closed==before+1);
  for(auto &h:held)h.reset();
  for(auto &e:s.known)e.view.lookupLease.reset();
  assert(opened==closed+1);mediaMapping.reset();
  assert(opened==closed);
 }
 assert(opened==closed);
 puts("PASS production known-cache:400 surfaces, bounded48entries, mapped/borrowed protection, non-cached fallback and exactly-once client close");
}
'''.replace('LEASE',lease).replace('CACHE',cache))


# Run actual release + slot cleanup: an MMU error must preserve the prepared
# descriptor and its lease; a later successful retry closes exactly once.
unmap_slot=function(media_source,'void unmapSlot(')
with tempfile.TemporaryDirectory(prefix='b5q-release-source-')as td:
 t=Path(td);(t/'linux').symlink_to(R/'artifacts/b5q-p4-work/target/generated-video/linux',target_is_directory=True)
 prepare(R/'sources/UniXNU-sheng',R/'sources/UniXNU-sm8550-common/kits/Sm8550Platform',t,fetch=False)
 release=function((t/'VideoProbe.cpp').read_text(),'void QcomIrisDeviceRelease(')
run_code(r'''
#include <cstdint>
#include <cassert>
#include <cstdio>
static unsigned closed,released,completed,unmapCalls;static int error;
struct IOUserClient {void clientClose(){closed++;}void release(){delete this;}};
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
LEASE
struct Memory {void complete(int){completed++;}void release(){released++;}};
struct QcomIrisBuffer {Memory *memory=nullptr;uint32_t iova=4096;uint64_t bytes=4096;};
struct Slot {B5qLookupLease lookupLease;QcomIrisBuffer map;bool mapped=false;};
struct {int mmu;}v;static uint32_t native_video_stats[18];constexpr int kIODirectionInOut=0;
int qcom_iris_mmu_unmap(int*,uint32_t,uint64_t){unmapCalls++;return error;}
RELEASE
UNMAP
int main(){
 for(int failure:{0,-12,-5}){
  const unsigned before=closed,wasReleased=released,wasCompleted=completed;
  Memory memory;Slot slot;B5qLookupLease cache;assert(cache.adopt(new IOUserClient));
  slot.lookupLease=cache;slot.mapped=true;slot.map.memory=&memory;cache.reset();
  error=failure;unmapSlot(slot);
  if(failure){assert(closed==before&&released==wasReleased&&completed==wasCompleted&&slot.lookupLease&&slot.map.memory);error=0;unmapSlot(slot);}
  assert(closed==before+1&&released==wasReleased+1&&completed==wasCompleted+1&&!slot.lookupLease);
  unsigned calls=unmapCalls;unmapSlot(slot);assert(unmapCalls==calls&&closed==before+1);
 }
 puts("PASS real media mapping retains lease through DeviceRelease; ENOMEM/EIO keep wired owner and retry closes exactly once");
}
'''.replace('RELEASE',release).replace('LEASE',lease).replace('UNMAP',unmap_slot).replace('#include <cstdio>','#include <cstdio>\n#include <initializer_list>'))

# Exercise the production in-place Media reset with outstanding cache leases.
open_media=function(media_source,'int iris_media_open(')
run_code(r'''
#include <cstdint>
#include <cassert>
#include <cstdio>
#include <cstring>
static unsigned closed;
struct IOUserClient {void clientClose(){closed++;}void release(){delete this;}};
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
LEASE
struct Slot {B5qLookupLease lookupLease;};
struct Media {bool used=false;uint32_t id=0;Slot in[36],out[32];uint8_t scratch[13000]{};}gTable[2];
static uint32_t gNextId=1,iris_media_stats[18];constexpr int Enodev=19,Ebusy=16;
bool iris_media_is_up(unsigned d){return d==0;}void *lock(){return nullptr;}
void IOLockLock(void*){}void IOLockUnlock(void*){}
OPEN
int main(){
 assert(gTable[0].in[0].lookupLease.adopt(new IOUserClient));
 assert(gTable[0].out[0].lookupLease.adopt(new IOUserClient));
 uint32_t id=0;assert(iris_media_open(0,&id)==0&&id==1&&closed==2);
 assert(!gTable[0].in[0].lookupLease&&!gTable[0].out[0].lookupLease);
 assert(iris_media_open(0,&id)==0&&id==2);assert(iris_media_open(0,&id)==Ebusy);
 puts("PASS actual Media open resets in place and releases stale leases exactly once");
}
'''.replace('LEASE',lease).replace('OPEN',open_media))

# Actual arm64e objects test both halves of the permanent stack gate.
from b5q_peripherals import check_kernel_stack
with tempfile.TemporaryDirectory(prefix='kernel-stack-gate-')as td:
 t=Path(td);asm=t/'test.s';obj=t/'IrisMedia.o'
 llvm=R/'tools/llvm21/usr/lib/llvm-21/bin'
 env=dict(os.environ,LD_LIBRARY_PATH=str(R/'tools/llvm21/usr/lib/x86_64-linux-gnu'))
 def compile_stack(body):
  asm.write_text('.text\n.space 4\n.globl __Z15iris_media_openjPj\n__Z15iris_media_openjPj:\n'+body)
  subprocess.run([str(llvm/'clang'),'-target','arm64e-apple-macos27.0','-c',str(asm),'-o',str(obj)],env=env,check=True)
 def inspect():
  before=os.environ.get('LD_LIBRARY_PATH');os.environ['LD_LIBRARY_PATH']=env['LD_LIBRARY_PATH']
  try:return check_kernel_stack(obj,llvm)
  finally:
   if before is None:os.environ.pop('LD_LIBRARY_PATH',None)
   else:os.environ['LD_LIBRARY_PATH']=before
 compile_stack('sub sp, sp, #96\nadd sp, sp, #96\nret\n')
 assert inspect()['iris_media_open_frame_bytes']==96
 for body in ['sub sp, sp, #1024\nadd sp, sp, #1024\nret\n','sub sp, sp, #96\nbl ___chkstk_darwin\nret\n','sub sp, sp, #96\nbl ___chkstk_darwin_probe\nret\n']:
  compile_stack(body)
  try:inspect()
  except ValueError:pass
  else:raise AssertionError('unsafe actual kernel stack object was accepted')
 print('PASS actual arm64e stack gate: small frame accepted; >=1024 and both stack probe references rejected')

# Native dcan uses ,fds and returns the signed 32-bit ,can key (26C5035r
# guest1972fbdc4 and host19733f124). Capability queries make no hardware claims.
format_query=function(source,'void b5qFormatQuery(')
decodable=function(source,'bool decodableFormat(')
run_code(r'''
#include <cstdint>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>
#include "VtWire.h"
using namespace vtwire;
struct Client{};std::vector<uint8_t> response;
struct Session{uint32_t codec=cc("avc1"),width=1920,height=1080;uint8_t *startMessage=nullptr;uint32_t startSize=0;};
void sendToGuest(Client*,const Writer &w,const uint8_t *p){assert(w.ok());response.assign(p,p+w.size());}
DECODABLE
QUERY
int main(){Client c;Session s;Header h;h.type=cc("dcan");h.request=91;
 uint8_t request[192]{};Writer w(request,sizeof request);w.header(h.type,FlagRequest,h.uuid,h.request);unsigned n=w.size();
 put32(request+n,16+98);put32(request+n+4,cc("para"));put32(request+n+8,cc(",fds"));put32(request+n+12,cc("=fds"));
 auto *d=request+n+16;put32(d,98);put32(d+4,cc("avc1"));d[32]=1920>>8;d[33]=1920&255;d[34]=1080>>8;d[35]=1080&255;
 put32(d+86,12);put32(d+90,cc("avcC"));d[94]=1;d[95]=100;n+=114;
 s.startMessage=request;s.startSize=n;
 b5qFormatQuery(&c,&s,h,request,n);int32_t accepted=-1;Header reply;assert(header(response.data(),response.size(),reply)&&reply.type==h.type&&reply.flags==FlagReply&&reply.request==91);
 assert(paramS32(response.data(),response.size(),cc(",can"),accepted)&&accepted==1);
 auto changed=std::vector<uint8_t>(request,request+n);changed[48+16+95]=77;
 b5qFormatQuery(&c,&s,h,changed.data(),changed.size());assert(paramS32(response.data(),response.size(),cc(",can"),accepted)&&!accepted);
 b5qFormatQuery(&c,nullptr,h,request,n);assert(paramS32(response.data(),response.size(),cc(",can"),accepted)&&!accepted);
 h.type=cc("dcap");b5qFormatQuery(&c,nullptr,h,request,n);int32_t error=-1;assert(paramS32(response.data(),response.size(),cc(",err"),error)&&!error);
 puts("PASS production VT format queries: native ,can reply and request ID,exact live configuration accepted,changed/missing rejected,empty optional capabilities");}
'''.replace('DECODABLE',decodable).replace('QUERY',format_query))

# Actual 26C5035r writer ABI: no global use-count query is permitted here.
# The binary increments seed at lock, and unlock returns that same seed.
begin=function(source,'bool b5qSurfaceBegin(')
end=function(source,'bool b5qSurfaceEnd(IOUserClient *client')
run_code(r"""
#include <cstdint>
#include <cassert>
#include <cstdlib>
#include <cstdio>
#include <cstring>
#include <cstdarg>
#include <string>
#include <vector>
using IOReturn=int;constexpr int kIOReturnSuccess=0,kIOReturnBadArgument=-2,kIOReturnNoMemory=-12,kIOExternalMethodArgumentsCurrentVersion=2,LockResultBytes=0xc68;
struct IOExternalMethodArguments {
 uint32_t version=0,selector=0;const void *structureInput=nullptr;uint32_t structureInputSize=0;
 void *structureOutput=nullptr;uint32_t structureOutputSize=0;
};
using IOExternalMethodArgumentsOpaque=IOExternalMethodArguments;
struct IOUserClient{};
static unsigned seed,locks,unlocks;static bool held,rejectLock;
std::vector<std::string> logs;
struct IOUserClient2022:IOUserClient{
 int externalMethod(unsigned selector,IOExternalMethodArguments *a){
  assert(a->version==2&&a->selector==selector&&a->structureInputSize==12);
  const uint32_t *p=(const uint32_t*)a->structureInput;assert(p[0]==7&&!p[1]&&!p[2]);
  if(selector==2){if(rejectLock)return -42;assert(!held&&a->structureOutputSize==0xc68);held=true;locks++;seed++;}
  else{assert(selector==3&&held&&a->structureOutputSize==4);held=false;unlocks++;*(uint32_t*)a->structureOutput=seed;}
  return 0;
 }
};
#define OSDynamicCast(type,p) static_cast<type*>(p)
void *IOMallocZero(unsigned n){return calloc(1,n);}void IOFree(void *p,unsigned){free(p);}
int b5q_iris_call_external(IOUserClient*,unsigned,IOExternalMethodArguments*){assert(false);return -1;}
[[maybe_unused]] int surfaceMethod(IOUserClient*,unsigned,const uint64_t*,unsigned,uint64_t*,unsigned,void*,unsigned){assert(false&&"writer must never call restricted selector16");return int(0xe00002e2u);}
void IOLog(const char *format,...){char text[512];va_list args;va_start(args,format);vsnprintf(text,sizeof text,format,args);va_end(args);logs.emplace_back(text);}
bool b5qSurfaceEnd(IOUserClient *,uint32_t);
BEGIN
END
int main(){IOUserClient2022 c;IOReturn error=-1;
 for(unsigned frame=0;frame<8;frame++){
   const unsigned before=seed;assert(b5qSurfaceBegin(&c,7,&error)&&error==0&&held&&seed==before+1);
   assert(b5qSurfaceEnd(&c,7)&&!held&&seed==before+1);
 }
 assert(locks==unlocks&&seed==8);
 rejectLock=true;assert(!b5qSurfaceBegin(&c,7,&error)&&error==-42&&!held);rejectLock=false;
 bool lockLog=false;
 for(const auto &line:logs){lockLog|=line.find("step=lock selector=2 status=ffffffd6 id=7")!=std::string::npos;}
 assert(lockLog);
 puts("PASS production writer ABI:no forbidden use-count query, seed advances once per write lock, unlock publishes it, precise bounded failure diagnostics");
}
""".replace('BEGIN',begin).replace('END',end))

# Actual direct surface return/cleanup: no Dfub while its writer is held,
# close exactly once even when give-back is followed by normal slot cleanup.
return_surfaces=function(source,'void giveSurfacesBack(')
unmap_host=function(source,'void unmapBuffer(').replace('Session *s,','Session *s [[maybe_unused]],')
run_code(r"""
#include <cstdint>
#include <cassert>
#include <cstdio>
#include <cstring>
static unsigned holds=0,ends=0,completed=0,released=0,returned=0;
struct IOUserClient{void release(){released++;}};
struct Memory{void complete(){completed++;}void release(){released++;}};
struct Lease{void reset(){}};
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
constexpr unsigned MaxCaptureBuffers=2;
struct Mapped{Lease lookupLease;Memory *buffer=nullptr,*memory=nullptr,*sg=nullptr;bool sharedSg=false;uint8_t *bytes=nullptr;uint8_t uuid[16]{};IOUserClient *writeClient=nullptr;uint32_t surfaceId=0;};
struct Session{Mapped capture[MaxCaptureBuffers];unsigned captureCount=MaxCaptureBuffers;};
bool b5qSurfaceEnd(IOUserClient*,uint32_t id){assert(id&&holds);holds--;ends++;return true;}
void giveSgList(Memory*){}
void forgetSurfaces(Session*,uint8_t (*)[16],unsigned n){assert(!holds);returned+=n;}
RETURN
UNMAP
int main(){
 Session s;IOUserClient c[2];Memory m[2];
 for(unsigned i=0;i<2;i++){s.capture[i].writeClient=&c[i];s.capture[i].surfaceId=i+1;s.capture[i].memory=&m[i];holds++;}
 giveSurfacesBack(&s);assert(!holds&&ends==2&&returned==2);
 for(auto &slot:s.capture)unmapBuffer(&s,slot);
 assert(ends==2&&completed==2&&released==4);
 for(auto &slot:s.capture)unmapBuffer(&s,slot);
 assert(ends==2&&completed==2&&released==4);
 puts("PASS actual direct shutdown: writers unlock before Dfub, subsequent unmap is balanced and idempotent");
}
""".replace('RETURN',return_surfaces).replace('UNMAP',unmap_host))

# The selected upstream refresh policy itself consumes the producer's seed.
ycbcr=(R/'UniXNU/drivers/AdrenoMetal/bridge/NativeMetalYCbCr.rs').read_text()
refresh=function(ycbcr,'fn decide_refresh(')
with tempfile.TemporaryDirectory(prefix='b5q-ycbcr-seed-')as td:
 t=Path(td);p=t/'test.rs';p.write_text(r"""
#[derive(Clone,Copy,Debug)]struct RefreshState{last_seed:Option<u32>,last_use_tag:u64,fresh_from_create:bool}
REFRESH
fn main(){
 let s=RefreshState{last_seed:Some(0),last_use_tag:1,fresh_from_create:false};
 let (go,s)=decide_refresh(&s,Some(1),2);assert!(go);
 let (go,s)=decide_refresh(&s,Some(2),3);assert!(go);
 let (go,_)=decide_refresh(&s,Some(2),4);assert!(!go);
 println!("PASS actual mainline decide_refresh: new decoded seed refreshes twice; unchanged pixels skip");
}
""".replace('REFRESH',refresh))
 subprocess.run(['rustc','--edition=2021','-Dwarnings',str(p),'-o',str(t/'test')],check=True)
 subprocess.run([t/'test'],check=True)

# Execute production CPU-copy and direct delivery bodies, not a separate
# seed-policy model. Pixel visibility/unlock must precede every Demt.
copy_frame=function(source,'bool copyFrame(')
emit_frame=function(source,'bool emitFrame(')
run_code(r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <vector>
#include "VtWire.h"
using namespace vtwire;
using IOReturn=int;
constexpr int kIOExternalMethodArgumentsCurrentVersion=2,LockResultBytes=0xc68,kIOReturnBadArgument=-2;
constexpr int kIOReturnSuccess=0,kIOReturnNoMemory=-12,kIODirectionInOut=1,kIOMapAnywhere=1,kIOMemoryIncoherentIOFlush=1;
static bool held,flushed,rejectBegin,rejectEnd;static unsigned seed,delivered,dbufs,dfubs,closes,completed;static int lastError;
void *kernel_task=nullptr;
struct IOExternalMethodArguments{
 uint32_t version=0,selector=0;const void *structureInput=nullptr;uint32_t structureInputSize=0;
 void *structureOutput=nullptr;uint32_t structureOutputSize=0;
};
using IOExternalMethodArgumentsOpaque=IOExternalMethodArguments;
static bool restrictedClient;
struct IOUserClient{
 void release(){closes++;}
 int externalMethod(unsigned selector,IOExternalMethodArguments *a){
  if(restrictedClient&&(selector==4||selector==16))return int(0xe00002e2u);
  assert((selector==2||selector==3)&&a->selector==selector&&a->version==2&&a->structureInputSize==12);
  const auto *input=static_cast<const uint32_t*>(a->structureInput);assert(input[0]==7&&!input[1]&&!input[2]);
  if(selector==2){assert(a->structureOutputSize==0xc68&&!held);if(rejectBegin)return -42;held=true;flushed=false;seed++;return 0;}
  assert(held&&flushed&&a->structureOutputSize==4);if(rejectEnd)return -43;held=false;*static_cast<uint32_t*>(a->structureOutput)=seed;return 0;
 }
}client;
using IOUserClient2022=IOUserClient;
#define OSDynamicCast(type,p) static_cast<type*>(p)
void *IOMallocZero(unsigned n){return calloc(1,n);}void IOFree(void *p,unsigned){free(p);}
int b5q_iris_call_external(IOUserClient *c,unsigned selector,IOExternalMethodArguments *a){return c->externalMethod(selector,a);}
void IOLog(const char*,...){}

struct IOMemoryMap{uint8_t *bytes;uintptr_t getVirtualAddress(){return uintptr_t(bytes);}void release(){delete this;}};
struct IOMemoryDescriptor{
 uint8_t *bytes=nullptr;unsigned length=0;
 static IOMemoryDescriptor *withAddressRange(uint64_t base,uint64_t size,int,void*){return new IOMemoryDescriptor{reinterpret_cast<uint8_t*>(base),unsigned(size)};}
 int prepare(){return 0;}void complete(){completed++;}void release(){delete this;}
 IOMemoryMap *createMappingInTask(void*,unsigned,int){return new IOMemoryMap{bytes};}
 void performOperation(int op,unsigned,uint64_t n){assert(op==1&&n<=length);flushed=true;}
};
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
struct SurfaceView{
 uint64_t base=0,size=12;uint32_t id=7,format=cc("420v");
 struct Plane{uint64_t width,height,offset,bytesPerRow;}plane[2]={{4,2,0,4},{4,1,8,4}};
};
struct Mapped{IOMemoryDescriptor *memory=nullptr,*buffer=nullptr;uint8_t *bytes=nullptr;uint64_t length=12;IOUserClient *writeClient=nullptr;uint32_t surfaceId=7;uint8_t uuid[16]{};};
constexpr unsigned FrameTimes=8,DbufPauseMs=2000;
struct Session{
 struct FrameTime{int64_t frame=1,ptsUs=0;}frameTimes[FrameTimes];
 Mapped capture[6];uint8_t uuid[16]{},replyUuid[16]{};SurfaceView replySurface;
 struct Client{void *task=nullptr;}connection,*client=&connection;
 bool direct=true,replyHasSurface=true,captureP010=false;uint64_t nextHostRequest=1,lastOutAt=0,dbufPauseUntil=0;
 unsigned captureWidth=4,captureHeight=2,captureStride=4,deliveryLimitFps=0,statOut=0;
 int64_t lastShownUs=INT64_MIN;int allocationError=0,replyError=0;
};
uint64_t vt_host_frames_out=0;
uint64_t mach_absolute_time(){return 1;}void nanoseconds_to_absolutetime(uint64_t v,uint64_t *out){*out=v;}
bool syncFrame(Session*,int64_t){return false;}
void failed(unsigned stage,int error){assert(stage==60||stage==61||stage==31);lastError=error;}
void handOverDropped(Session*,int64_t){assert(false);}
IOUserClient *b5qSurfaceClient(Session*,const SurfaceView&){return &client;}
bool b5qSurfaceEnd(IOUserClient *,uint32_t);
REAL_BEGIN
REAL_END
bool hostRequest(Session*,const Writer &w,const uint8_t *message,uint64_t){Header h;assert(header(message,w.size(),h)&&h.type==cc("Dbuf"));dbufs++;return true;}
void forgetSurfaces(Session*,const uint8_t (*)[16],unsigned n){dfubs+=n;}
bool sendDemt(Session*,const Writer &w,const uint8_t *message,uint64_t,int64_t,bool){
 assert(!held&&flushed);Header h;int32_t error=-1;assert(header(message,w.size(),h)&&h.type==cc("Demt"));
 assert(paramS32(message,w.size(),cc(",err"),error)&&!error);delivered++;return true;
}
COPY
EMIT
int main(){for(bool sandbox:{false,true}){
 restrictedClient=sandbox;held=flushed=rejectBegin=rejectEnd=false;seed=delivered=dbufs=dfubs=closes=completed=0;
 uint8_t input[12]={1,2,3,4,5,6,7,8,9,10,11,12},output[12]{};
 Session s;s.replySurface.base=uint64_t(output);s.capture[0].bytes=input;
 IOMemoryDescriptor memory{input,12};s.capture[0].memory=&memory;
 for(unsigned frame=0;frame<2;frame++){
  IOReturn error=0;assert(b5qSurfaceBegin(&client,7,&error));s.capture[0].writeClient=&client;s.capture[0].surfaceId=7;
  assert(emitFrame(&s,0,1,12)&&!held&&!s.capture[0].writeClient&&!s.allocationError);
 }
 assert(delivered==2&&seed==2&&closes==2&&!dbufs&&!dfubs);
 s.direct=false;
 for(unsigned frame=0;frame<2;frame++){
  memset(output,0,sizeof output);assert(!emitFrame(&s,0,1,12)&&!held&&!s.allocationError);
  assert(!memcmp(input,output,sizeof output));
 }
 assert(delivered==4&&seed==4&&dbufs==2&&completed==2);
 rejectBegin=true;assert(!emitFrame(&s,0,1,12)&&s.allocationError==-12904&&lastError==-42);
 assert(delivered==4&&dbufs==3&&dfubs==1&&!held);rejectBegin=false;
 s.direct=true;s.allocationError=0;IOReturn error=0;assert(b5qSurfaceBegin(&client,7,&error));
 s.capture[0].writeClient=&client;s.capture[0].surfaceId=7;rejectEnd=true;
 assert(emitFrame(&s,0,1,12)&&s.allocationError==-12904&&held&&s.capture[0].writeClient==&client);
 assert(delivered==4&&dfubs==1);rejectEnd=false;assert(b5qSurfaceEnd(&client,7));
 }
 puts("PASS actual restricted/unrestricted direct/copy frame delivery:pixel copy/cache flush/unlock before Demt,seed per frame,no stale delivery on error,actual selector2/3,seed per reused surface,failed direct writer retained for teardown ASanUBSan");
}
'''.replace('REAL_BEGIN',begin).replace('REAL_END',end).replace('COPY',copy_frame).replace('EMIT',emit_frame))

# Run the exact worker's post-emit branch: on publish failure it must leave
# this frame outstanding for failOutstanding, instead of forgetting it first.
a=source.index('                handedOver = emitFrame(s, e.index, e.sec, e.bytesused);')
b=source.index('\n            } else if ((e.flags',a)
worker_delivery=source[a:b]
run_code(r'''
#include <cassert>
#include <cstdio>
struct Session{int allocationError=0,lock=0;unsigned pendingFrames=1;};
struct Event{unsigned index=0,sec=1,bytesused=12;}e;
unsigned forgotten;bool fail;
bool emitFrame(Session *s,unsigned,unsigned,unsigned){s->allocationError=fail?-12904:0;return true;}
void forgetFrame(Session*,unsigned){forgotten++;}
void IOLockLock(int &lock){assert(!lock);lock=1;}
void IOLockUnlock(int &lock){assert(lock);lock=0;}
void step(Session *s){bool handedOver=false;unsigned iterations=0;for(;;){
 IOLockLock(s->lock);iterations++;
 if(s->allocationError){assert(iterations==2&&s->pendingFrames==1&&!forgotten);break;}
 if(iterations==2){assert(!fail);break;}
 IOLockUnlock(s->lock);
WORKER
}assert(handedOver);IOLockUnlock(s->lock);assert(iterations==2);}
int main(){Session s;fail=true;step(&s);assert(!forgotten&&s.pendingFrames==1&&!s.lock);
 s={};fail=false;step(&s);assert(forgotten==1&&!s.pendingFrames&&!s.lock);
 puts("PASS actual worker publish-error branch:two top-lock iterations,error exit unlocked,current frame remains for error Demt,no requeue/forget ASanUBSan");}
'''.replace('WORKER',worker_delivery))

# Real reply/reset/teardown bodies with non-recursive gates and a guarded
# reply flag. Last-handle release must never run inside either session gate
# (or the reply caller's client-list gate).
host_request=function(source,'bool hostRequest(')
clear_surfaces=function(source,'void b5qClearSurfaces(')
a=source.index('        IOLockLock(s->lock);',source.index('int vt_host_message('))
b=source.index('        IOLockWakeup(s->lock, &s->replied, false);',a)
reply_update=source[a:b]
run_code(r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <thread>
#include <atomic>
#include "VtWire.h"
using namespace vtwire;
thread_local unsigned held;
struct Gate{std::mutex mutex;unsigned bit;};
Gate replyGate{{},1},surfaceGate{{},2},listGate{{},4};
void IOLockLock(Gate *g){assert(!(held&g->bit));g->mutex.lock();held|=g->bit;}
void IOLockUnlock(Gate *g){assert(held&g->bit);held&=~g->bit;g->mutex.unlock();}
std::atomic<unsigned> opened{},closed{},released{};
struct IOUserClient{
 IOUserClient(){opened++;}void clientClose(){assert(!held);closed++;}void release(){assert(!held);released++;delete this;}
};
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
LEASE
struct SurfaceView{B5qLookupLease lookupLease;uint8_t poolUuid[16]{};};
struct ReplyFlag{bool value=false;operator bool()const{assert(held&1);return value;}void operator=(bool v){assert(held&1);value=v;}};
struct Client{};
struct Session{
 Gate *surfaceLock=&surfaceGate,*lock=&replyGate;IOUserClient *surfaces=nullptr;
 struct{uint32_t id=0;SurfaceView view;}known[48];unsigned knownCount=0;
 struct{SurfaceView view;}frames[64];SurfaceView replySurface;ReplyFlag replyHasSurface;
 uint8_t replyUuid[16]{},uuid[16]{};Client *client=nullptr;
 uint64_t nextHostRequest=1,awaitedRequest=1;bool replied=false,stopping=false,evict=false;int replyError=0;
};
using AbsoluteTime=uint64_t;
constexpr unsigned kMillisecondScale=1,THREAD_UNINT=0,THREAD_TIMED_OUT=1,MaxCaptureBuffers=32;
void clock_interval_to_deadline(unsigned,unsigned,AbsoluteTime *out){*out=1;}
int IOLockSleepDeadline(Gate*,bool *done,uint64_t,unsigned){*done=true;return 0;}
bool sendOk=false;
bool sendToGuest(Client*,const Writer&,const uint8_t*){assert(!held);return sendOk;}
void failed(unsigned,int){}
HOST
FORGET
CLEAR
SurfaceView makeView(unsigned id){SurfaceView v;assert(v.lookupLease.adopt(new IOUserClient));memcpy(v.poolUuid,&id,4);return v;}
void receive(Session *s,const SurfaceView &incoming,bool surface){
 B5qLookupLease retiredReply;SurfaceView view=incoming;
 Header h{};h.request=1;int error=0;struct{const uint8_t *value;}uuid{view.poolUuid};
 IOLockLock(&listGate);
REPLY
 IOLockUnlock(&listGate);
}
int main(){
 Session s;uint8_t message[128]{};Writer w(message,sizeof message);w.header(cc("Dbuf"),FlagHostRequest,s.uuid,1);
 {auto first=makeView(1);receive(&s,first,true);}
 unsigned before=closed;assert(!hostRequest(&s,w,message,1));assert(closed==before+1&&!s.replySurface.lookupLease&&!held);
 sendOk=true;assert(hostRequest(&s,w,message,1)&&!held);s.awaitedRequest=1;
 {auto old=makeView(2);receive(&s,old,true);}before=closed;
 {auto next=makeView(3);receive(&s,next,true);}assert(closed==before+1&&!held);
 receive(&s,SurfaceView{},false);assert(!s.replySurface.lookupLease&&!held);
 // Concurrent actual reply replacement and Dfub cleanup. ReplyFlag rejects
 // all accesses protected only by surfaceLock, even under ASan/UBSan.
 std::thread writer([&]{for(unsigned i=1;i<=1000;i++){auto v=makeView(i);receive(&s,v,true);}});
 std::thread returning([&]{for(unsigned i=1;i<=1000;i++){uint8_t uuid[1][16]{};memcpy(uuid[0],&i,4);forgetSurfaces(&s,uuid,1);}});
 writer.join();returning.join();assert(!held);
 for(unsigned i=0;i<48;i++){s.known[i].id=i+1;s.known[i].view=makeView(i+1);}s.knownCount=48;
 for(unsigned i=0;i<64;i++)s.frames[i].view=makeView(100+i);
 s.surfaces=new IOUserClient;b5qClearSurfaces(&s);
 assert(!s.knownCount&&!s.surfaces&&!s.replySurface.lookupLease&&!held);
 for(auto &e:s.known)assert(!e.id&&!e.view.lookupLease);for(auto &f:s.frames)assert(!f.view.lookupLease);
 assert(opened==closed&&released==closed);
 puts("PASS production hostRequest/reply/Dfub/session cleanup:1000 concurrent replacements and returns,reply gate enforced,all clientClose/final-release outside session/client-list gates,zero leaks ASanUBSan");
}
'''.replace('LEASE',lease).replace('HOST',host_request).replace('FORGET',forget).replace('CLEAR',clear_surfaces).replace('REPLY',reply_update))


# dfin before lazy capture setup must wait, not send an invalid V4L2 STOP.
finish=function(source,'void answerFinish(')
run_code(r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include "VtWire.h"
using namespace vtwire;
struct Gate{bool held=true;};
void IOLockLock(Gate *g){assert(!g->held);g->held=true;}
void IOLockUnlock(Gate *g){assert(g->held);g->held=false;}
struct Session{Gate gate;Gate *lock=&gate;bool finishWanted=true,draining=false,outputStreaming=false,captureStreaming=false,finished=false;
 unsigned pendingFrames=2,inputHead=0,inputTail=0,pendingAtDeadline=2,outstandingCount=0,finishRequest=1;uint64_t finishDeadline=100;uint8_t uuid[16]{};void *client=nullptr;};
unsigned stops=0,replies=0,errors=0;int stopResult=0;uint64_t now=0;
constexpr unsigned DecCmdStop=1,FinishMs=2000,kMillisecondScale=1;
uint64_t mach_absolute_time(){return now;}
int decoderCommand(Session *s,unsigned command){assert(!s->gate.held&&s->outputStreaming&&s->captureStreaming&&command==DecCmdStop);stops++;return stopResult;}
void failed(int stage,int code){assert(stage==55&&code==stopResult);errors++;}
void clock_interval_to_deadline(unsigned,unsigned,uint64_t *t){*t=now+100;}
void discardInputs(Session *s,void*,unsigned){assert(s->gate.held);}
void dropOutstanding(Session *s){assert(!s->gate.held);s->outstandingCount=0;}
void replyStatus(void*,const Header &h,int status){assert(h.type==cc("dfin")&&!status);replies++;}
FINISH
int main(){
 Session s;for(unsigned i=0;i<10000;i++){answerFinish(&s);assert(!stops&&!replies&&s.gate.held);}
 s.outputStreaming=true;answerFinish(&s);assert(!stops&&!replies);
 s.captureStreaming=true;answerFinish(&s);assert(stops==1&&s.draining&&s.gate.held);
 answerFinish(&s);assert(stops==1);s.pendingFrames=0;answerFinish(&s);assert(replies==1&&s.finished&&s.gate.held);
 Session bad;bad.outputStreaming=bad.captureStreaming=true;stopResult=22;answerFinish(&bad);assert(stops==2&&errors==1&&!bad.draining);
 Session deadline;now=1000;answerFinish(&deadline);assert(replies==2&&deadline.finished&&deadline.gate.held);
 puts("PASS actual dfin:10000 pre-stream calls send no STOP;both streams drain once;real error and deadline replies preserved");
}
""".replace('FINISH',finish))
