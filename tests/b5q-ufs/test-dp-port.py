#!/usr/bin/env python3
"""Run the real serialized board port poll with cached Samsung mailbox events."""
from pathlib import Path
import os,subprocess,sys,tempfile
R=Path(__file__).resolve().parents[2]
source=(R/'UniXNU-b5q/package/B5qUsbBoard.cpp').read_text()
def function(name):
 start=source.index(name);at=source.index('{',start);depth=0
 for end in range(at,len(source)):
  depth+=(source[end]=='{')-(source[end]=='}')
  if not depth:return source[start:end+1]
poll=function('extern "C" bool b5q_dp_port_poll(')
stop=function('extern "C" void b5q_dp_port_stop(')
# The transport is mocked; the production orchestration and AltMode parser
# remain real. No synthetic implementation of the state transitions is tested.
poll=poll.replace('B5qDp::Mailbox<PdicIo>','TestMailbox')
stop=stop.replace('B5qDp::Mailbox<PdicIo>','TestMailbox')
h=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <array>
#include <map>
#include <vector>
#include "B5qMax77705.h"
#include "B5qDpPdic.h"
#include "B5qDpPort.h"
using namespace B5qDp;
uint64_t dpAttachedAt=0,dpQuietAt=0;bool otgOn=false;unsigned dpRecoveryAttempts=0,dpPower=0;bool dpRecovering=false;
uint64_t nowMs;uint64_t dpNow(){return nowMs;}
bool locked,openOk=true,sampleOk=true,interruptOk=true;
B5qMax77705::Cable cableSample;
uint8_t pdInterrupt,vdmInterrupt;
struct Max {
 int *lock=nullptr;
 bool read(uint8_t address,uint8_t reg,uint8_t &v){
  assert(locked&&address==0x25);if(!sampleOk)return false;
  if(reg==0x0a)v=cableSample.cc0;else if(reg==0x0b)v=cableSample.cc1;
  else if(reg==0x0d)v=cableSample.pd;else if(reg==8)v=cableSample.bc;
  else if(reg==4){if(!interruptOk)return false;v=pdInterrupt;pdInterrupt=0;}
  else if(reg==5){if(!interruptOk)return false;v=vdmInterrupt;vdmInterrupt=0;}
  else assert(false);return true;
 }
}maxInstance,*maxim=&maxInstance;
bool openMaxim(){return openOk;}void IOLockLock(int*){assert(!locked);locked=true;}
void IOLockUnlock(int*){assert(locked);locked=false;}
unsigned waitLogs=0;
template<class... A>void IOLog(const char *fmt,A...){if(strstr(fmt,"pdic-wait-hpd"))waitLogs++;}
struct PdicIo{};
unsigned enables,disables,gets;bool boxFail=false;bool detachStatus=false,detachStart=false;
std::map<unsigned,std::array<uint8_t,33>> replies;
std::vector<unsigned> requests,positions;
struct TestMailbox {
 PdError error=PdError::None;
 explicit TestMailbox(PdicIo&){}
 bool enable(bool on){assert(locked);if(on){enables++;if(detachStart){detachStart=false;error=PdError::Detached;return false;}}else disables++;error=boxFail?PdError::Io:PdError::None;return !boxFail;}
 bool request(unsigned cmd,unsigned pos=0,uint32_t=0,bool=false){assert(locked);requests.push_back(cmd);positions.push_back(pos);if(cmd==16&&detachStatus){error=PdError::Detached;return false;}error=boxFail?PdError::Io:PdError::None;return !boxFail;}
 bool get(unsigned id,uint8_t out[33]){assert(locked);gets++;if(boxFail||!replies.count(id)){error=PdError::Io;return false;}
  for(unsigned i=0;i<33;i++)out[i]=replies[id][i];return true;}
};
B5qDp::AltMode dpAlt;bool dpStarted=false,dpFailed=false;uint32_t dpCable=0,dpPending=0;uint64_t dpDeadline=0,dpRetryAt=0,dpStatusAt=0;unsigned dpStartAttempts=0,dpStatusAttempts=0;
uint32_t dpDeferSignature=~0u,dpIrqBits=0;
std::array<uint8_t,33> packet(unsigned id,uint32_t vdo=0,unsigned count=3){
 std::array<uint8_t,33>b{};b[0]=0x4b;b[1]=id;b[2]=count;
 put32(b.data()+4,(uint32_t(id<=2?0xff00:0xff01)<<16)|0x8000|(id==6?0:64)|id|((id==4||id==0x11)?256:0));put32(b.data()+8,vdo);return b;
}
'''
test=r'''
void tracePort(const B5qDpPortState &p){
 printf("PORT %u %u %u %d %u %u\n",p.attached,p.configured,p.hpd,p.reverse,p.lanes,p.generation);
}
void reset(bool powered=true){
 dpRecoveryAttempts=dpPower=0;dpRecovering=detachStatus=detachStart=false;dpAttachedAt=dpQuietAt=0;dpAlt={};dpStarted=dpFailed=false;dpCable=dpPending=0;dpDeadline=nowMs=dpRetryAt=dpStatusAt=0;dpStartAttempts=dpStatusAttempts=0;
 dpDeferSignature=~0u;dpIrqBits=0;
 locked=false;sampleOk=interruptOk=openOk=true;boxFail=false;enables=disables=gets=0;pdInterrupt=vdmInterrupt=0;requests.clear();positions.clear();
 cableSample={};cableSample.cc0=0x40|(powered?1:2);cableSample.pd=128;cableSample.bc=0x80;cableSample.valid=true;
 replies={{1,packet(1)},{2,packet(2,0xff01)},{3,packet(3,5|64|(28u<<16))},{4,packet(4,0,2)},
          {0x10,packet(0x10,2|128|16)},{0x11,packet(0x11,0,2)},{6,packet(6,2|128)}};
}
void active(B5qDpPortState &out){
 vdmInterrupt=15;pdInterrupt=12;assert(b5q_dp_port_poll(&out));assert(out.configured&&out.hpd&&out.lanes==2&&out.reverse==0);
 assert(dpAlt.phase==AltMode::Phase::Active&&dpStarted&&!dpFailed&&!locked);
}
int main(){unsigned cases=0;B5qDpPortState out{};
 // No optional DP mailbox operation may consume the initial Source->VBUS
 // window, including a native Source and the VCONN-only fallback.
 for(unsigned cc:{0x42u,0x48u,0x88u}){
  reset(false);cableSample.cc0=cc;cableSample.bc=0;boxFail=true;
  assert(b5q_dp_port_poll(&out)&&out.attached&&!out.configured&&!dpStarted&&!locked);
  assert(!enables&&!disables&&!gets&&requests.empty()&&!dpAlt.generation);
  cableSample.bc=0x80;boxFail=false;
  assert(b5q_dp_port_poll(&out)&&dpStarted&&enables==1);cases++;
 }
 for(bool powered:{false,true}){
  reset(powered);active(out);assert(enables==1&&disables==0&&gets==6);
  assert((requests==(powered?std::vector<unsigned>{1,4,17}:std::vector<unsigned>{4,17})));
  unsigned prior=gets;vdmInterrupt=15;pdInterrupt=8;assert(b5q_dp_port_poll(&out)&&out.configured&&gets==prior);cases++;
  uint32_t generation=out.generation;
  replies[6]=packet(6,2);pdInterrupt=16;assert(b5q_dp_port_poll(&out)&&out.configured&&!out.hpd&&out.lanes==2&&out.generation==generation);cases++;
  replies[6]=packet(6,2|128|256);pdInterrupt=16;assert(b5q_dp_port_poll(&out)&&out.configured&&out.hpd&&out.hpdIrq&&out.generation==generation);
  assert(b5q_dp_port_poll(&out)&&!out.hpdIrq&&out.hpd);cases++;
  replies[6]=packet(6,2|64);pdInterrupt=16;assert(b5q_dp_port_poll(&out)&&!out.configured&&!dpStarted&&dpFailed);unsigned before=enables;
  assert(b5q_dp_port_poll(&out)&&enables==before);cases++;
 }

 // Exhaust bounded status requests with HPD low, then accept a genuinely
 // late Attention interrupt without reopening Alt Mode or changing lanes.
 reset();active(out);replies[6]=packet(6,2);pdInterrupt=16;
 assert(b5q_dp_port_poll(&out)&&out.configured&&!out.hpd);
 replies[0x10]=packet(0x10,2);
 for(unsigned i=0;i<6;i++){nowMs+=500;assert(b5q_dp_port_poll(&out)&&out.configured&&!out.hpd);}
 assert(dpStatusAttempts==6);const unsigned requestsAfterSix=requests.size();
 nowMs+=60000;assert(b5q_dp_port_poll(&out)&&requests.size()==requestsAfterSix);
 const auto lateGeneration=out.generation;const auto lateLanes=out.lanes;
 replies[6]=packet(6,2|128|256);pdInterrupt=16;
 assert(b5q_dp_port_poll(&out)&&out.configured&&out.hpd&&out.hpdIrq&&out.lanes==lateLanes&&out.generation==lateGeneration);
 assert(requests.size()==requestsAfterSix&&enables==1&&!disables);
 assert(b5q_dp_port_poll(&out)&&out.hpd&&!out.hpdIrq);cases++;

 // Real board poll: brief detach, reverse orientation, delayed pd=90
 // Attention after all6 retries; do not inherit the previous attachment state.
 for(unsigned orientation:{0u,1u,0u,1u}){
  cableSample.cc0=0;nowMs+=25;assert(b5q_dp_port_poll(&out)&&!out.configured&&!out.hpd);
  tracePort(out);
  cableSample.cc0=uint8_t((orientation?0x80:0x40)|2|8);cableSample.pd=128;cableSample.bc=0x80;
  replies[0x10]=packet(0x10,2);vdmInterrupt=15;pdInterrupt=12;
  assert(b5q_dp_port_poll(&out)&&out.configured&&!out.hpd&&out.reverse==int(orientation)&&out.lanes==4&&dpStatusAttempts==0);
  tracePort(out);
  const auto generation=out.generation;
  for(unsigned i=0;i<6;i++){nowMs+=1000;assert(b5q_dp_port_poll(&out)&&out.configured&&!out.hpd);}
  assert(dpStatusAttempts==6);const auto before=requests.size();const auto beforeLogs=waitLogs;
  for(unsigned i=0;i<600;i++){nowMs+=100;assert(b5q_dp_port_poll(&out)&&!out.hpd);}
  assert(waitLogs==beforeLogs+2&&requests.size()==before);nowMs+=1000;
  replies[6]=packet(6,2|128);pdInterrupt=0x90;
  assert(b5q_dp_port_poll(&out)&&out.hpd&&out.configured&&out.reverse==int(orientation)&&out.lanes==4&&out.generation==generation&&requests.size()==before);
  tracePort(out);cases++;
 }

 // Captured PR_SWAP: source/reverse active8a, sink-transition99,
 // mid-command Detached/empty cached packet, stable sinkDFP b1.
 for(unsigned fault:{0u,1u,2u}){
  reset(false);cableSample.cc0=0x8a;replies[0x10]=packet(0x10,2);
  vdmInterrupt=15;pdInterrupt=12;assert(b5q_dp_port_poll(&out)&&out.configured&&out.reverse==1&&!out.hpd);
  if(fault==0){detachStatus=true;nowMs+=500;
   assert(!b5q_dp_port_poll(&out)&&!dpFailed&&dpRecovering&&out.error==unsigned(PdError::Detached));detachStatus=false;
  }else if(fault==1){replies[0x10]={};replies[0x10][0]=0x4b;replies[0x10][1]=0x10;nowMs+=500;
   assert(!b5q_dp_port_poll(&out)&&!dpFailed&&dpRecovering&&out.error==unsigned(PdError::Packet));
  }
  cableSample.cc0=0x99;nowMs+=10;assert(b5q_dp_port_poll(&out)&&!out.configured&&!dpFailed);
  const unsigned before=enables;nowMs=dpRetryAt-1;assert(b5q_dp_port_poll(&out)&&enables==before);
  // If the detach is visible between polls it is a fresh attachment. A
  // detach inside a mailbox command was exercised above and must recover too.
  if(fault==2){cableSample.cc0=0;assert(b5q_dp_port_poll(&out)&&!out.attached);}
  cableSample.cc0=0xb1;cableSample.pd=0x80;cableSample.bc=0x85;
  replies[0x10]=packet(0x10,2|128);nowMs+=2500;vdmInterrupt=15;pdInterrupt=12;
  assert(b5q_dp_port_poll(&out)&&out.configured&&out.hpd&&out.reverse==1&&out.lanes==4&&!dpFailed);
  assert(requests[requests.size()-3]==1); // sinkDFP explicitly restarts Discover
  cases++;
 }
 // A transient mailbox detach during the restart itself uses the same
 // bounded recovery budget, rather than permanently latching Failed.
 reset(false);active(out);cableSample.cc0=0x71;
 assert(b5q_dp_port_poll(&out)&&dpRecovering&&!dpFailed);
 nowMs=dpRetryAt;detachStart=true;
 assert(!b5q_dp_port_poll(&out)&&dpRecovering&&!dpFailed&&dpRecoveryAttempts==2);
 nowMs=dpRetryAt;vdmInterrupt=15;pdInterrupt=12;
 assert(b5q_dp_port_poll(&out)&&out.configured&&out.hpd&&!dpFailed);cases++;
 // A broken active session cannot restart unboundedly even if each new
 // negotiation succeeds then produces another stale Status packet.
 reset();active(out);replies[0x10]={};replies[0x10][0]=0x4b;replies[0x10][1]=0x10;
 for(unsigned attempt=0;attempt<4;attempt++){
  dpAlt.hpd=false;nowMs+=500;assert(!b5q_dp_port_poll(&out)&&!out.configured);
  if(attempt<3){assert(!dpFailed&&dpRecoveryAttempts==attempt+1);nowMs=dpRetryAt;
   replies[0x10]=packet(0x10,2|128);vdmInterrupt=15;pdInterrupt=12;
   assert(b5q_dp_port_poll(&out)&&out.configured);
   replies[0x10]={};replies[0x10][0]=0x4b;replies[0x10][1]=0x10;
  }else assert(dpFailed&&dpRecoveryAttempts==3);
 }
 {const unsigned before=enables;nowMs+=60000;assert(b5q_dp_port_poll(&out)&&enables==before);cases++;}

 // Real board event lengths must allow a second ModeVDO, and keep its
 // objectposition through Enter and Configure on later polls.
 reset();replies[3]=packet(3,2|(4u<<8),4);put32(replies[3].data()+12,5|64|(28u<<16));
 put32(replies[4].data()+4,le32(replies[4].data()+4)+256);
 put32(replies[0x11].data()+4,le32(replies[0x11].data()+4)+256);
 active(out);assert(dpAlt.modePosition==2&&(positions==std::vector<unsigned>{0,2,2}));cases++;
 reset();vdmInterrupt=7;replies[3]=packet(3,5|(4u<<8),4);put32(replies[3].data()+4,(0x04e8u<<16)|0x8000|64|3);
 assert(b5q_dp_port_poll(&out)&&dpAlt.phase==AltMode::Phase::Modes&&dpStarted&&dpAlt.modesRequested);
 replies[3]=packet(3,2|(4u<<8),4);put32(replies[3].data()+12,5|64|(28u<<16));
 put32(replies[4].data()+4,le32(replies[4].data()+4)+256);put32(replies[0x11].data()+4,le32(replies[0x11].data()+4)+256);
 vdmInterrupt=12;pdInterrupt=12;assert(b5q_dp_port_poll(&out)&&out.configured&&dpAlt.modePosition==2);cases++;
 // Coalesced/missed VDM interrupts are recovered in the native order.
 reset();vdmInterrupt=8;
 for(unsigned i=0;i<3;i++){assert(b5q_dp_port_poll(&out));nowMs+=50;}
 assert(dpAlt.phase==AltMode::Phase::Status&&gets==4);pdInterrupt=12;assert(b5q_dp_port_poll(&out)&&out.configured);cases++;
 // Early Attention/Status must wait for Enter, not reject and disable USB.
 reset();pdInterrupt=20;assert(b5q_dp_port_poll(&out)&&dpAlt.phase==AltMode::Phase::Identity&&dpStarted);
 vdmInterrupt=15;assert(b5q_dp_port_poll(&out)&&dpAlt.phase==AltMode::Phase::Configure);pdInterrupt=8;assert(b5q_dp_port_poll(&out)&&out.configured);cases++;
 reset();assert(b5q_dp_port_poll(&out));nowMs=3001;assert(!b5q_dp_port_poll(&out)&&out.error==unsigned(PdError::Timeout)&&!dpStarted&&!dpFailed);
 assert(dpStartAttempts==1&&dpPending==0&&dpRetryAt==4001);
 nowMs=4000;assert(b5q_dp_port_poll(&out)&&!dpStarted&&enables==1);
 nowMs=4001;assert(b5q_dp_port_poll(&out)&&dpStarted&&dpStartAttempts==2&&requests.back()==1);
 nowMs=7002;assert(!b5q_dp_port_poll(&out)&&!dpFailed&&!dpStarted);
 nowMs=8002;assert(b5q_dp_port_poll(&out)&&dpStarted&&dpStartAttempts==3);
 nowMs=11003;assert(!b5q_dp_port_poll(&out)&&dpFailed&&!dpStarted);
 const unsigned finalEnables=enables;nowMs=20000;assert(b5q_dp_port_poll(&out)&&enables==finalEnables);cases++;
 for(unsigned failure=0;failure<4;failure++){
  reset();active(out);if(failure==0)sampleOk=false;if(failure==1)cableSample.cc1=2;
  if(failure==2)cableSample.cc0=0;if(failure==3)interruptOk=false;
  (void)b5q_dp_port_poll(&out);assert(!out.configured&&!out.hpd&&!dpStarted&&!locked);cases++;
 }
 reset();replies[1][0]=0x4a;vdmInterrupt=1;assert(!b5q_dp_port_poll(&out)&&dpFailed&&!dpStarted);cases++;
 reset();boxFail=true;assert(!b5q_dp_port_poll(&out)&&dpFailed&&!locked);cases++;
 reset();active(out);b5q_dp_port_stop();assert(!dpStarted&&!dpFailed&&dpPending==0&&!locked);cases++;
 printf("PASS %u actual board PDIC polls:automaticVDM/poweredhub/missedIRQ/duplicates/HPD-pulse/lane-retention/exit/deadline/water/IO/malformed/lockownership ASanUBSan\n",cases);
}
'''
with tempfile.TemporaryDirectory(prefix='b5q-dp-port-')as td:
 t=Path(td);(t/'test.cpp').write_text(h+'\n'+poll+'\n'+stop+'\n'+test)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-I'+str(R/'UniXNU-b5q/package'),str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 result=subprocess.run([str(t/'test')],check=True,text=True,capture_output=True)
 print(result.stdout,end='')
 # Replay production parser outputs across the real Owner and persistent
 # display boundaries. Only mailbox/register/IOKit dependencies are mocked.
 trace='\n'.join(line[5:]for line in result.stdout.splitlines()if line.startswith('PORT '))
 assert trace
 for name in ('test-dp-link-owner.py','test-dp-display.py'):
  subprocess.run([sys.executable,str(Path(__file__).with_name(name))],check=True,
    env={**os.environ,'B5Q_DP_PORT_TRACE':trace})
