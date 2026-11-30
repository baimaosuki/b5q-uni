#!/usr/bin/env python3
"""Exercise Data readiness, read-only charging and terminal VT frame replies."""
from pathlib import Path
import hashlib,json,os,subprocess,sys,tempfile,tomllib
R=Path(__file__).resolve().parents[2]
W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-review25-3-3-local'));W.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
from b5q_audio import prepare_service
from b5q_video import prepare

def function(source,signature):
 a=source.index(signature);b=source.index('{',a)+1;depth=1
 while depth:depth+=(source[b]=='{')-(source[b]=='}');b+=1
 return source[a:b]
with tempfile.TemporaryDirectory(prefix='b5q-r2533-')as tmp:
 t=Path(tmp);prepare_service(R/'sources/UniXNU-sheng',t/'audio')
 audio=(t/'audio/AudioProbe.cpp').read_text()
 assert audio.index('waitUp(60000)',audio.index('stage=ADSP-wait begin'))<audio.index('stage(40);')<audio.index('b5q_audio_amps_prepare()')
 # Reuse already hash-qualified Linux dependencies, never modify protected sources.
 generated=R/'artifacts/b5q-p4-work/target/generated-video'
 prepare(R/'sources/UniXNU-sheng',R/'sources/UniXNU-sm8550-common/kits/Sm8550Platform',generated,fetch=False)
 video=(generated/'VtHost.cpp').read_text();media=(generated/'IrisMedia.cpp').read_text()
 worker=function(video,'void workerMain(')
 assert worker.count('if (s->allocationError || s->stopping')==2
 assert 'if(s->allocationError)break;\n            answerFinish(s);'in worker
 assert 'if(allocationError)failOutstanding(s,allocationError);else dropOutstanding(s);'in worker
 assert 'replyStatus(s->client,h,allocationError)'in worker and 'closeDevice(s);'in worker
 assert 'failed(52,r);s->allocationError=-12904;'in video and 'failed(8,r);s->allocationError=-12904;'in video
 assert 'unmapQueue(m, true);'in media and 'unmapQueue(m, false);'in media
 harness=r'''
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>
#include "B5qAudioReady.h"
#include "B5qMax77705.h"
#include "B5qUsbHostEvent.h"
struct Io {unsigned calls=0,fail=999;std::vector<unsigned>reads;
 bool read(uint8_t a,uint8_t r,uint8_t &v){reads.push_back(unsigned(a)<<8|r);if(calls++==fail)return false;v=r;return true;}
};
struct Lock{bool held=false;};void IOLockLock(Lock *p){assert(!p->held);p->held=true;}void IOLockUnlock(Lock*p){assert(p->held);p->held=false;}
struct Session{Lock storage;Lock *lock=&storage;unsigned syncReplyCount=0,outstandingCount=0;uint64_t nextHostRequest=1;uint8_t uuid[16]{};
 struct Reply{int64_t frame;uint64_t request,demt;bool async;}syncReplies[32];int64_t outstanding[32];void *client=nullptr;};
struct Writer{int32_t error=0;int64_t frame=0;uint64_t request=0;unsigned inf=0;Writer(uint8_t*,unsigned){}
 void header(unsigned,unsigned,uint8_t*,uint64_t r){request=r;}void s64(unsigned,int64_t v){frame=v;}void s32(unsigned,int32_t v){error=v;}void u32(unsigned,unsigned v){inf=v;}};
unsigned cc(const char*){return 1;}constexpr unsigned FlagHostRequest=1;
struct Answer{uint64_t request;int64_t frame;int32_t error;bool async;};std::vector<Answer> replies,completions;
void answerRequest(Session*,uint64_t request,int32_t error,bool async){replies.push_back({request,0,error,async});}
unsigned asyncOut(Session*){assert(false);return 0;}constexpr unsigned AsyncInFlight=4;
void sendToGuest(void*,Writer &w,uint8_t*){completions.push_back({w.request,w.frame,w.error,bool(w.inf&1)});}
FUNCTIONS
int main(){
 unsigned waited=0,calls=0,sleeps=0;
 for(unsigned ready:{0u,1u,119u,120u,121u}){
  calls=sleeps=0;int rc=B5qAudioReady::open([&]{return calls++<ready?ENOENT:0;},[&](unsigned ms){assert(ms==250);sleeps++;},ENOENT,waited);
  assert(rc==(ready>120?ENOENT:0)&&waited==sleeps*250&&waited<=30000&&calls<=121);
 }
 calls=0;assert(B5qAudioReady::open([&]{calls++;return EACCES;},[](unsigned){assert(false);},ENOENT,waited)==EACCES&&calls==1&&!waited);
 for(unsigned fail=0;fail<=8;fail++){Io io;io.fail=fail;B5qMax77705::ChargeDiagnostic d;d.read(io);
  assert(io.reads==std::vector<unsigned>({0x69b3,0x69b4,0x69b5,0x69b7,0x69b9,0x69c0,0x69c3,0x250c}));
  assert(d.valid==uint8_t(255u^(fail<8?1u<<fail:0u)));
 }
 using S=B5qMax77705::ChargeState;
 for(unsigned upper=0;upper<256;upper+=16)for(unsigned low=0;low<16;low++){
  const S got=B5qMax77705::chargeState(upper|low);
  assert(got==(low<=2?S::Charging:low<=4?S::Full:low<=7?S::NotCharging:low==8||low==10||low==11?S::Discharging:S::Unknown));
 }
 B5qUsbHostEvent::Interrupter ir;
 assert(B5qUsbHostEvent::interrupter(0x1000,2,0x10000,[](unsigned){return 0u;},ir));
 assert(!B5qUsbHostEvent::interrupter(0x1000,3,0x10000,[](unsigned){return 0u;},ir));
 for(unsigned count:{0u,1u,16u,32u}){
  Session s;replies.clear();completions.clear();s.syncReplyCount=s.outstandingCount=count;
  for(unsigned i=0;i<count;i++){s.outstanding[i]=i+1;s.syncReplies[i]={int64_t(i+1),100+i,0,bool(i&1)};}
  failOutstanding(&s,-12904);assert(!s.syncReplyCount&&!s.outstandingCount&&replies.size()==count&&completions.size()==count);
  for(auto row:replies)assert(row.error==-12904);for(auto row:completions)assert(row.error==-12904);
  failOutstanding(&s,-12904);assert(replies.size()==count&&completions.size()==count);
 }
 puts("PASS Data ENOENT deadline/nonretryable faults; all charge states/read-only diagnostic fault matrix; IR2 bounds; actual VT sync+async immediate terminal replies/idempotence ASanUBSan");
}
'''
 names=['bool syncFrame(Session *s, int64_t frame) {', 'void answerFrame(', 'void releaseAsync(Session *s, int32_t error, bool all) {','void answerAllFrames(', 'void failOutstanding(']
 harness=harness.replace('FUNCTIONS','\n'.join(function(video,n)for n in names))
 (t/'test.cpp').write_text(harness)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-O1','-g','-I'+str(R/'UniXNU-b5q/package'),str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 subprocess.run([str(t/'test')],check=True)
board=tomllib.loads((R/'UniXNU-b5q/board.toml').read_text());line=' '.join(board['payload']['kernel_args']).encode();assert len(line)<=1023
for name in ['UniXNU-b5q/board.toml','UniXNU-b5q/package/B5qBootPolicy.c']:
 assert (R/name).read_bytes()==subprocess.check_output(['git','show','68e23a1:'+name],cwd=R)
(W/'review25-3-3-tests.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,board_and_bootpolicy_unchanged=True,kernel_argument_bytes=len(line),scope='audio/charge/VT terminal paths; DP/USB/pool exercised by host suite'),indent=2)+'\n')
