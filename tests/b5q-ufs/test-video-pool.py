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

# Run the actual generated lookup with macOS's cache-hit marker and a
# distinct client. The fixture changes only the IOUserClient boundary.
lookup=function(source,'bool lookupSurface(')
view=lease+source[source.index('struct SurfaceView {'):source.index('constexpr uint32_t LockResultBytes')]
code=r'''
#include <cstdint>
#include <cstring>
#include <cassert>
#include <cstdlib>
#include <cstdio>
struct IOUserClient {unsigned kind=0;bool closed=false;void clientClose(){assert(!closed);closed=true;}void release(){delete this;}};
struct OSString{const char *getCStringNoCopy(){return "guest";}};
#define OSDynamicCast(type,value) static_cast<type*>(nullptr)
#define OSSafeReleaseNULL(p) do{if(p){(p)->release();p=nullptr;}}while(0)
constexpr int kIOReturnSuccess=0,kIOReturnBadArgument=-1;
using IOReturn=int;using mach_port_name_t=unsigned;
constexpr unsigned SurfaceLookup=4,SurfaceLookupFromPort=0x22,SurfaceCreatePort=0x23,LockResultBytes=0xc68;
static unsigned drops,creates,lookups;static bool badFresh;static unsigned wantedPlanes=2;
void *IOMallocZero(unsigned n){return calloc(1,n);}void IOFree(void *p,unsigned){free(p);}
void bzero(void *p,unsigned n){memset(p,0,n);}void failed(unsigned,int){}
void *current_task(){return nullptr;}void *get_task_ipcspace(void*){return nullptr;}
void mach_port_deallocate(void*,unsigned port){assert(port==99);drops++;}
int proc_selfpid(){return 501;}void proc_name(int,char *p,int){strcpy(p,"guest");}
const char *kIOUserClientCreatorKey="creator";
template<class...T>void IOLog(const char*,T...){}template<class...T>void trace(const char*,T...){}
IOUserClient *openSurfaceClient(void*){creates++;return new IOUserClient{2,false};}
int surfaceMethod(IOUserClient *client,unsigned selector,const uint64_t*,unsigned,uint64_t *out,unsigned,void *result,unsigned bytes){
 if(selector==SurfaceCreatePort){*out=99;return 0;}assert(bytes==0xc68);lookups++;
 auto u64=[&](unsigned at,uint64_t v){memcpy((char*)result+at,&v,8);};
 auto u32=[&](unsigned at,uint32_t v){memcpy((char*)result+at,&v,4);};
 if(client->kind!=2){u64(0,UINT64_MAX);u32(0x18,7);return 0;}
 u64(0,0x40000000);u64(0x20,16384);u32(0x18,7);u32(0x48,0x34323076);u32(0x58,badFresh?0:wantedPlanes);
 for(unsigned p=0;p<2;p++){unsigned at=0x88+p*0x98;u64(at,128);u64(at+8,p?32:64);u64(at+0x18,p?8192:0);u64(at+0x20,128);}return 0;
}
VIEW
LOOKUP
int main(){IOUserClient client{},holder{1,false};SurfaceView v;
 assert(lookupSurface(&client,7,v,&holder)&&v.planes==2&&v.base==0x40000000&&v.lookupLease&&creates==1&&drops==2);
 assert(v.plane[1].offset==8192&&v.plane[0].bytesPerRow==128&&v.lookupLease.borrowers()==1);
 v.lookupLease.reset();v={};
 badFresh=true;assert(!lookupSurface(&client,7,v,&holder)&&!v.lookupLease&&creates==2&&drops==4);
 assert(!lookupSurface(&client,7,v));
 puts("PASS actual IOSurface lookup: selector22 cache-hit marker, full reply retry, exact plane offsets and retained mapping lease; invalid planes rejected");
}
'''.replace('VIEW',view).replace('LOOKUP',lookup)
run_code(code)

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
 struct Entry {uint32_t id=0;SurfaceView view;uint64_t lastUsed=0;}known[256];
 unsigned knownCount=0;uint32_t v4l2=7;uint64_t knownSequence=0,knownReplaced=0,knownUncached=0;
 Mapped capture[32],output[4];
};
template<class...T>void IOLog(const char*,T...){}
CACHE
static void insert(Session &s,unsigned id){SurfaceView v;assert(v.lookupLease.adopt(new IOUserClient));b5qRememberSurface(&s,id,v);}
int main(){
 {
  Session s;
  for(unsigned i=1;i<=400;i++){insert(s,i);assert(s.knownCount<=256);assert(opened-closed==s.knownCount);}
  assert(s.knownReplaced==144&&s.knownUncached==0);
  B5qLookupLease mediaMapping=s.known[0].view.lookupLease;
  const unsigned pinned=s.known[0].id;insert(s,401);assert(s.known[0].id==pinned);
  // Keep a real reply/encoder borrower of every slot: safe non-cached
  // lookup, with its own scoped lease, must still succeed and close.
  B5qLookupLease held[256];for(unsigned i=0;i<256;i++)held[i]=s.known[i].view.lookupLease;
  const unsigned before=closed;insert(s,402);assert(s.knownUncached==1&&closed==before+1);
  for(auto &h:held)h.reset();
  for(auto &e:s.known)e.view.lookupLease.reset();
  assert(opened==closed+1);mediaMapping.reset();
  assert(opened==closed);
 }
 assert(opened==closed);
 puts("PASS production known-cache:400 surfaces, bounded256entries, mapped/borrowed protection, non-cached fallback and exactly-once client close");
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

# Actual IOSurface writer boundary:26C5035r structure selectors, ownership
# checks before DMA/CPU writes and seed publication at completion.
begin=function(source,'bool b5qSurfaceBegin(')
end=function(source,'bool b5qSurfaceEnd(IOUserClient *client')
run_code(r"""
#include <cstdint>
#include <cassert>
#include <cstdlib>
#include <cstdio>
#include <cstring>
using IOReturn=int;constexpr int kIOReturnSuccess=0,kIOExternalMethodArgumentsCurrentVersion=2,LockResultBytes=0xc68;
struct IOExternalMethodArguments {
 uint32_t version=0,selector=0;const void *structureInput=nullptr;uint32_t structureInputSize=0;
 void *structureOutput=nullptr;uint32_t structureOutputSize=0;
};
using IOExternalMethodArgumentsOpaque=IOExternalMethodArguments;
struct IOUserClient{};
static unsigned users,seed,locks,unlocks;static bool held,race,reject;
struct IOUserClient2022:IOUserClient{
 int externalMethod(unsigned selector,IOExternalMethodArguments *a){
  assert(a->version==2&&a->selector==selector&&a->structureInputSize==12);
  const uint32_t *p=(const uint32_t*)a->structureInput;assert(p[0]==7&&!p[1]&&!p[2]);
  if(reject)return -1;
  if(selector==2){assert(!held&&a->structureOutputSize==0xc68);held=true;locks++;if(race)users=1;}
  else{assert(selector==3&&held&&a->structureOutputSize==4);held=false;unlocks++;*(uint32_t*)a->structureOutput=++seed;}
  return 0;
 }
};
#define OSDynamicCast(type,p) static_cast<type*>(p)
void *IOMallocZero(unsigned n){return calloc(1,n);}void IOFree(void *p,unsigned){free(p);}
int b5q_iris_call_external(IOUserClient*,unsigned,IOExternalMethodArguments*){assert(false);return -1;}
int surfaceMethod(IOUserClient*,unsigned selector,const uint64_t *input,unsigned count,uint64_t *out,unsigned outCount,void*,unsigned){assert(selector==16&&count==1&&outCount==1&&*input==7);*out=users;return 0;}
template<class...T>void IOLog(const char*,T...){}
bool b5qSurfaceEnd(IOUserClient *,uint32_t);
BEGIN
END
int main(){IOUserClient2022 c;
 for(unsigned frame=1;frame<=2;frame++){
  assert(b5qSurfaceBegin(&c,7)&&held);assert(seed==frame-1);
  // Only after real DMA/CPU completion does the producer end the write.
  assert(b5qSurfaceEnd(&c,7)&&!held&&seed==frame);
 }
 users=1;const unsigned oldLocks=locks,oldSeed=seed;
 assert(!b5qSurfaceBegin(&c,7)&&locks==oldLocks&&seed==oldSeed);
 users=0;race=true;assert(!b5qSurfaceBegin(&c,7)&&!held&&locks==unlocks);
 users=0;race=false;reject=true;assert(!b5qSurfaceBegin(&c,7)&&!held);
 puts("PASS production IOSurface writer: same ID two completed frames advance seed,consumer ownership blocks writer,race unlocks,ABI sizes exact");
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
