#!/usr/bin/env python3
"""Test the actual native Owner lifecycle; transport/session have separate tests."""
from pathlib import Path
import os,subprocess,tempfile
R=Path(__file__).resolve().parents[2]
s=(R/'UniXNU-b5q/package/B5qDpLink.cpp').read_text()
def method(signature):
 start=s.index(signature,s.index('struct Owner {'));brace=s.index('{',start);depth=0
 for at in range(brace,len(s)):
  depth+=(s[at]=='{')-(s[at]=='}')
  if not depth:return s[start:at+1]
body="""struct Owner {
 Hardware io;B5qDp::Session<Hardware> session;uint32_t generation=0;
 uint64_t retryAt=0;bool accepted=false,startPass=true,poolPass=true,drainPass=true;
 uint32_t unstableRates=0;unsigned retryFailures=0,stopFailures=0;
 B5qDpPortState observed{};bool haveObserved=false;
 struct {uint64_t PoolBytes=0x1f00000;}dma;
 struct {void close(){}}pool;
 struct {B5qDp::Dpu dpu;bool stalled=false;template<class T>bool timedOut(T&){return stalled;}}presentation;
 struct Scan {Hardware &io;uint32_t read(unsigned off){return io.read(Block::Dpu,off);}}scan{io};int lock=0;int *scanLock=&lock;
 IOService *display=nullptr,*provider=nullptr;
 Owner():session(io){}
 bool poolReady(){return poolPass;}
 bool startDisplay(){return startPass;}
 static bool drain(Owner *p){return p->drainPass;}
"""+method(' bool stopFailed(')+method(' bool stop(bool keepAux=false){')+method(' void retry(){')+method(' void update(')+'};'
closeStart=s.index(' bool close(bool keepAux=false){',s.index('struct Hardware {'));closeBrace=s.index('{',closeStart);depth=0
for at in range(closeBrace,len(s)):
 depth+=(s[at]=='{')-(s[at]=='}')
 if not depth:nativeClose=s[closeStart:at+1].replace('bool close(', 'bool closeHardware(',1);break
auxStart=s.index(' bool prepareAux(',s.index('struct Hardware {'));auxBrace=s.index('{',auxStart);depth=0
for at in range(auxBrace,len(s)):
 depth+=(s[at]=='{')-(s[at]=='}')
 if not depth:nativeAux=s[auxStart:at+1];break
traceStart=s.index(' void trace(',s.index('struct Hardware {'));traceBrace=s.index('{',traceStart);depth=0
for at in range(traceBrace,len(s)):
 depth+=(s[at]=='{')-(s[at]=='}')
 if not depth:nativeTrace=s[traceStart:at+1];break
usb=(R/'UniXNU-b5q/package/QcomDwc3.cpp').read_text()
start=usb.index('        if(dpEnabled&&!b5q_dp_link_stop()){');brace=usb.index('{',start);depth=0
for at in range(brace,len(usb)):
 depth+=(usb[at]=='{')-(usb[at]=='}')
 if not depth:roleGate=usb[start:at+1];break
assert start<usb.index('        leaveRole(__atomic_load_n(&gRoleApplied,__ATOMIC_ACQUIRE));',start)
h=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <initializer_list>
#include <string>
#include <vector>
#include "B5qDpDpu.h"
#include "B5qDpBoard.h"
#include "B5qDpPort.h"
#include "B5qDpModes.h"
#include "B5qDpAux.h"
#include "B5qMax77705.h"
using B5qDp::Block;
uint64_t tick=0;uint64_t nowUs(){return tick;}
std::vector<std::string> logs;
template<class...Args>void log(const char *fmt,Args...args){char text[1024];if constexpr(sizeof...(args))snprintf(text,sizeof(text),fmt,args...);else snprintf(text,sizeof(text),"%s",fmt);logs.emplace_back(text);}
#define IOLog(...) log(__VA_ARGS__)
#define OSSafeReleaseNULL(p) do{if(p)(p)->release();p=nullptr;}while(0)
unsigned ccPower=2;bool canStop=true,attached=true;unsigned transitions=0,powerOffs=0,sleeps=0;
bool b5q_dp_link_stop(){return canStop;}
bool b5q_usb_cable_state(B5qMax77705::Cable *c){c->valid=true;c->cc0=attached?uint8_t(0x40|ccPower):0;return true;}
bool b5q_usb_otg(bool value){assert(!value);powerOffs++;return true;}
void IOSleep(unsigned ms){assert(ms==100);sleeps++;}
constexpr unsigned kIOServiceSynchronous=1;
struct IOService{bool disconnectPass=true;unsigned released=0;IOService *getProvider(){return nullptr;}void detach(IOService *){}void release(){released++;}void stop(IOService *){}void terminate(unsigned){}void *getWorkLoop(){return this;}};
bool b5q_dp_display_disconnect(IOService *p){return p->disconnectPass;}
void b5q_dp_lid_online(bool){}
void IOLockLock(int*){}void IOLockUnlock(int*){}
struct Hardware {
 bool opened=false,mxOwned=false,fault=false,openPass=true,closePass=true,online=true,cablePresent=false;
 unsigned wantedReverse=0,opens=0,closes=0,auxChanges=0,gpioWrites=0;B5qDp::AuxPins pins;bool &auxOwned=pins.owned;
 struct Window {uint32_t words[2]{};uint32_t *va=nullptr;bool open(uint64_t,unsigned){va=words;return true;}void close(){va=nullptr;}}sel,en,dpu,dp,phy,disp,gcc,cmd,rsc;
 uint32_t gpioRead(unsigned pin,unsigned offset){auto &w=pin==180?sel:en;assert(w.va);uint32_t n=w.words[offset/4];return offset?(n&~1u)|((n>>1)&1u):n;}
 void gpioWrite(unsigned pin,unsigned offset,uint32_t value){auto &w=pin==180?sel:en;assert(w.va);gpioWrites++;if(pin==183&&offset==4&&(w.words[1]&2)&&!(value&2))auxChanges++;w.words[offset/4]=value;}
 void delay(unsigned us){assert(us==100);}
 AUX
 bool connected(){return opened&&online;}
 uint32_t read(B5qDp::Block,unsigned){return 0;}
 bool open(bool reverse){opens++;if(!prepareAux(reverse))return false;opened=true;dpu.va=reinterpret_cast<uint32_t*>(1);return openPass;}
 CLOSE
 bool close(bool keepAux=false){closes++;return closePass&&closeHardware(keepAux);}

};
namespace B5qDp {
template<class Io>struct Session {
 Io &io;bool stopPass=true,discoverPass=true,trainPass=true,healthy=true,auxPass=true,streaming=false,auxOn=true;
 unsigned stops=0,discovers=0,trains=0,lanes=2,rate=20,attempts=1,lastRate=0,lastLanes=0,clockLast=0,videoStage=0;
 uint8_t edid[128]{},trainStatus[6]{};uint32_t auxFailRegs[10]{};bool haveAuxFailRegs=false;
 struct{unsigned failed=0,last=0;}clock,phy,controller;Modes modes;
 unsigned discoverStep=6,trainError=0,edidBytes=128;uint8_t dpcd[16]{};
 struct{unsigned revision=0x14,rate=20,lanes=2;bool enhanced=true;}caps;
 unsigned error=0;Mode selected{148500,1920,1080,280,45,88,44,4,5,true,true};
 struct Aux {Session &s;AuxError error=AuxError::None;unsigned reads=0,lastStatus=0,transactions=0;
  bool dpcd(bool read,unsigned address,uint8_t *out,unsigned size){
   assert(read&&address==0x202&&size==6);reads++;memset(out,0,size);
   if(s.healthy){out[0]=out[1]=0x77;out[2]=1;}error=s.auxPass?AuxError::None:AuxError::Nack;return s.auxPass;
  }
 }aux;
 explicit Session(Io &i):io(i),aux{*this}{assert(modes.advertisedVic(16)&&modes.advertisedVic(4));}
 bool stop(){stops++;return stopPass;}
 bool discover(unsigned n,bool){discovers++;lanes=n;return discoverPass;}
 bool train(uint32_t below=0,uint32_t unstable=0){trains++;const Mode *mode=modes.best(lanes,caps.rate,below);if(!mode)return false;selected=*mode;
  for(unsigned pass=0;pass<2;pass++)for(unsigned r:{6u,10u,20u,30u})if(r<=caps.rate&&mode->fits(lanes,r)&&bool(unstable&(1u<<r))==bool(pass)){rate=r;return trainPass;}
  return false;
 }
};
}
'''
h=h.replace('AUX',nativeAux).replace('CLOSE',nativeClose)
trace='struct TraceHardware {uint32_t traceCount=0;'+nativeTrace+'};\n'
gate='void roleTransition(bool dpEnabled){for(unsigned once=0;once<1;once++){'+roleGate+'transitions++;}}\n'
test=r'''
int main(){
unsigned cases=0;
 {TraceHardware io;logs.clear();for(unsigned i=0;i<256;i++)io.trace("state-change");
  assert(logs.size()==128);for(const auto &line:logs)assert(line=="B5qDP: trace step=state-change\n");cases++;}
 auto port=[](){B5qDpPortState p{};p.attached=p.configured=p.hpd=true;p.lanes=2;p.reverse=0;p.generation=1;p.pin=8;return p;};
 {Owner o;auto p=port();p.hpd=false;o.update(p);
  assert(!o.io.opened&&o.io.auxOwned&&o.io.auxChanges==1&&!o.accepted);
  for(unsigned i=0;i<10000;i++)o.update(p);
  assert(o.io.auxChanges==1&&!o.io.opens);
  const auto writes=o.io.gpioWrites;
  p.hpd=true;o.update(p);assert(o.accepted&&o.io.opened&&o.io.auxOwned&&o.io.auxChanges==1&&o.io.gpioWrites==writes);
  o.session.healthy=false;o.update(p);assert(o.accepted&&o.io.auxOwned&&o.io.auxChanges==1&&o.io.gpioWrites==writes);o.session.healthy=true;
  p.hpd=false;o.update(p);assert(!o.io.opened&&o.io.auxOwned&&o.io.auxChanges==1&&o.io.gpioWrites==writes);
  p.attached=false;o.update(p);assert(!o.io.auxOwned&&!o.io.opened);}

 {Owner o;auto p=port();o.update(p);assert(o.accepted&&o.io.opens==1&&o.session.trains==1);
  o.update(p);assert(o.accepted&&o.io.opens==1&&o.session.trains==1&&o.session.aux.reads==2);
  o.session.healthy=false;o.update(p);assert(o.accepted&&o.io.opens==2&&o.session.trains==2);
  assert(o.session.selected.pixelKHz==148500&&o.unstableRates==(1u<<10)&&o.session.rate==20);
  o.session.healthy=true;p.hpdIrq=true;o.update(p);assert(o.accepted&&o.io.opens==3);
  p.hpdIrq=false;p.hpd=false;o.update(p);assert(!o.accepted&&!o.io.opened);
  p.hpd=true;p.reverse=1;o.update(p);assert(o.accepted&&o.io.wantedReverse==1);cases++;}
 for(unsigned invalid=0;invalid<6;invalid++){
  Owner o;auto p=port();if(invalid==0)p.attached=false;if(invalid==1)p.configured=false;
  if(invalid==2)p.hpd=false;if(invalid==3)p.reverse=-1;if(invalid==4)p.reverse=2;if(invalid==5)p.lanes=1;
  o.update(p);assert(!o.accepted&&!o.io.opens);cases++;
 }
 {Owner o;auto p=port();o.update(p);assert(o.accepted);o.session.stopPass=false;p.generation++;
  auto opens=o.io.opens,closes=o.io.closes;o.update(p);assert(!o.accepted&&o.io.opened&&o.io.opens==opens&&o.io.closes==closes);
  o.session.stopPass=true;o.update(p);assert(o.io.opens==opens);tick+=1000000;o.update(p);assert(o.accepted&&o.io.opens==opens+1);cases++;}
 for(unsigned failure=0;failure<4;failure++){
  Owner o;auto p=port();if(!failure)o.io.openPass=false;if(failure==1)o.session.discoverPass=false;
  if(failure==2)o.session.trainPass=false;if(failure==3)o.io.fault=true;
  o.update(p);assert(!o.accepted&&!o.io.opened&&o.io.opens==1);o.update(p);assert(o.io.opens==1);
  o.io.openPass=o.session.discoverPass=o.session.trainPass=true;o.io.fault=false;tick+=1000000;
  o.update(p);assert(o.accepted&&o.io.opened&&o.io.opens==2);cases++;
 }
 {Owner o;auto p=port();o.update(p);o.io.closePass=false;assert(!o.stop()&&!o.accepted&&o.io.opened);
  o.io.closePass=true;assert(o.stop()&&!o.io.opened);cases++;}
 for(bool enabled:{false,true})for(bool stop:{false,true})for(bool present:{false,true}){
  canStop=stop;attached=present;transitions=powerOffs=sleeps=0;roleTransition(enabled);
  const bool held=enabled&&!stop;
  assert(transitions==unsigned(!held)&&sleeps==unsigned(held)&&powerOffs==unsigned(held&&!present));cases++;
 }
 {Owner o;auto p=port();o.poolPass=false;o.update(p);assert(!o.accepted&&!o.io.opens);o.poolPass=true;tick+=1000000;o.startPass=false;o.update(p);assert(!o.accepted);o.startPass=true;tick+=2000000;o.update(p);assert(o.accepted);cases++;}
 {Owner o;IOService display;o.display=&display;display.disconnectPass=false;auto closes=o.io.closes;assert(!o.stop()&&o.display==&display&&o.io.closes==closes);display.disconnectPass=true;assert(o.stop()&&!o.display&&display.released==1);cases++;}
 // Execute the actual update loss diagnostics for each independent
 // cause, including an AUX failure and a connected but stalled scanout.
 for(unsigned reason=0;reason<5;reason++){
  Owner o;auto p=port();o.update(p);assert(o.accepted);logs.clear();
  if(reason==0)o.io.online=false;if(reason==1)o.presentation.stalled=true;
  if(reason==2)o.session.auxPass=false;if(reason==3||reason==4)o.session.healthy=false;
  if(reason==4)p.hpdIrq=true;
  o.session.stopPass=false;const auto reads=o.session.aux.reads;o.update(p);
  assert(!o.accepted&&o.unstableRates==(1u<<10)&&o.io.opened);
  assert(o.session.aux.reads==reads+unsigned(reason!=0));
  bool logged=false;for(const auto &line:logs)if(line.find("link-status lost")!=std::string::npos){
   logged=true;assert(line.find(reason==0?"connected=0":"connected=1")!=std::string::npos);
   assert(line.find(reason==1?"stalled=1":"stalled=0")!=std::string::npos);
   assert(line.find(reason==1||reason==2?"dpcd202=77 77 01 00 00 00":"dpcd202=00 00 00 00 00 00")!=std::string::npos);
   assert(line.find(reason==0||reason==2?"aux_ok=0":"aux_ok=1")!=std::string::npos);
   assert(line.find("retry_rates=00000400 same_mode=1920x1080")!=std::string::npos);
  }assert(logged);
  o.io.online=o.session.auxPass=o.session.healthy=o.session.stopPass=true;o.presentation.stalled=false;
  p.hpdIrq=false;p.hpd=false;o.update(p);assert(!o.accepted&&o.unstableRates==(1u<<10)); // HPD pulse retains rate history
  p.hpd=true;tick+=1000000;o.update(p);assert(o.accepted&&o.session.selected.pixelKHz==148500&&o.session.rate==20);
  p.attached=false;o.update(p);assert(!o.unstableRates);
  p.attached=true;o.update(p);assert(o.accepted&&o.session.selected.pixelKHz==148500);cases++;
 }
 // Every Owner stop false path names its step and bounds repeated logs.
 for(unsigned failure=0;failure<4;failure++){
  Owner o;IOService display;const char *step="";
  if(failure==0){o.display=&display;display.disconnectPass=false;step="display-disconnect";}
  if(failure==1){o.drainPass=false;step="scanout-drain";}
  if(failure==2){o.session.stopPass=false;step="session";}
  if(failure==3){o.io.closePass=false;step="hardware-close";}
  logs.clear();for(unsigned i=0;i<256;i++)assert(!o.stop());
  assert(logs.size()==6);for(const auto &line:logs){assert(line.find(step)!=std::string::npos);
   for(const char *field:{"flush=","reset=","timing=","status=","workLoop="})assert(line.find(field)!=std::string::npos);}
  display.disconnectPass=o.drainPass=o.session.stopPass=o.io.closePass=true;assert(o.stop());cases++;
 }
 // Consecutive failures back off 1s -> 2s -> 5s, then remain bounded.
 {Owner o;auto p=port();o.session.trainPass=false;
  for(unsigned seconds:{1u,2u,5u,5u}){
   const auto before=tick;o.update(p);assert(!o.accepted&&o.retryAt==before+uint64_t(seconds)*1000000);
   const auto attempts=o.session.trains;tick=o.retryAt-1;o.update(p);assert(o.session.trains==attempts);tick++;
  }
  o.session.trainPass=true;o.update(p);assert(o.accepted&&!o.retryFailures);
  o.session.healthy=false;o.update(p);assert(o.accepted&&o.session.selected.height==1080&&o.session.rate==20);
  p.generation++;o.session.healthy=true;o.update(p);assert(o.accepted&&!o.unstableRates&&o.session.rate==10);cases++;
 }
 ccPower=1;attached=true;canStop=false;unsigned previousPowerOffs=powerOffs;roleTransition(true);assert(powerOffs==previousPowerOffs+1);cases++;
 printf("PASS actual native DP Owner %u attach/HPD/polarity/linkloss/retry/failure/stop-retention cases\n",cases);
}
'''
if os.environ.get('B5Q_DP_PORT_TRACE'):
 rows=[tuple(map(int,line.split()))for line in os.environ['B5Q_DP_PORT_TRACE'].splitlines()]
 assert all(len(row)==6 for row in rows)
 replay=r'''
 {Owner o;unsigned online=0;const int rows[][6]={ROWS};
  for(const auto &row:rows){B5qDpPortState p{};
   p.attached=row[0];p.configured=row[1];p.hpd=row[2];p.reverse=row[3];p.lanes=row[4];p.generation=row[5];
   tick+=1000000;o.update(p);
   if(p.attached&&p.configured&&p.hpd){assert(o.accepted&&o.io.opened&&o.io.wantedReverse==unsigned(p.reverse));online++;}
   else assert(!o.accepted&&!o.io.opened);
  }
  assert(online&&o.stop()&&!o.io.opened);
  puts("PASS production PDIC trace -> native Owner:HPD gating/orientation/replug/online/stop ASanUBSan");
 }
'''.replace('ROWS',','.join('{'+','.join(map(str,row))+'}'for row in rows))
 test=test.replace(' ccPower=1;',replay+' ccPower=1;')
with tempfile.TemporaryDirectory(prefix='b5q-dp-owner-')as td:
 t=Path(td);(t/'test.cpp').write_text(h+body+trace+gate+test)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-I'+str(R/'UniXNU-b5q/package'),str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 subprocess.run([str(t/'test')],check=True)
