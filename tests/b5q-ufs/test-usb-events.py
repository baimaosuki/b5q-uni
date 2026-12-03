from pathlib import Path
import subprocess,tempfile
root=Path(__file__).resolve().parents[2]
with tempfile.TemporaryDirectory(prefix='b5q-usb-events-')as td:
 out=Path(td)/'test'
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-I',str(root/'UniXNU-b5q/package'),str(Path(__file__).with_suffix('.cpp')),'-o',str(out)],check=True)
 subprocess.run([str(out)],check=True)

# Decode the submitted command, not the completion-event flags. BSR is bit9
# of Address Device's command control; Slot Context follows Samsung xhci.h.
fixture=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <map>
#include "B5qUsbHostEvent.h"
int main(){
 using namespace B5qUsbHostEvent;
 for(unsigned stride:{32u,64u})for(unsigned bsr:{0u,1u}){
  std::map<uint64_t,uint64_t> ram;
  const uint32_t control=(2u<<24)|(11u<<10)|(bsr<<9)|1u;
  ram[0x1000]=0x2000;ram[0x1008]=uint64_t(control)<<32;
  for(unsigned i=0;i<3;i++){ram[0x2000+i*stride]=0;ram[0x2008+i*stride]=0;}
  ram[0x2000+stride]=(1u<<20)|(1u<<27); // FS child, one endpoint context
  ram[0x2008+stride]=(uint64_t((2u<<27)|2u)<<32)|(2u<<8)|1u;
  auto read=[&](uint64_t pa,uint64_t &out){auto i=ram.find(pa);if(i==ram.end())return false;out=i->second;return true;};
  InputContext in;assert(inputContext(0x1000,stride,2,read,in));
  assert(in.type==11&&in.commandControl==control&&bool(in.commandControl&(1u<<9))==bool(bsr));
  const SlotFields child(in.slot);
  assert(child.entries==1&&child.speed==1&&!child.hub&&!child.mtt);
  assert(child.ttHub==1&&child.ttPort==2&&child.address==2&&child.state==2);
  assert(!inputContext(0x1001,stride,2,read,in));
  assert(!inputContext(0x1000,16,2,read,in));
  assert(!inputContext(0x1000,stride,3,read,in));
  ram[0x1000]=UINT64_MAX-63;assert(!inputContext(0x1000,stride,2,read,in));
  ram[0x1000]=0x2000;ram.erase(0x2008+2*stride);assert(!inputContext(0x1000,stride,2,read,in));
 }
 // Captured HS Single-TT hub: entries31 and thinkTime3 are encoded fields,
 // not evidence that either is the cause of an EP0 STALL.
 const uint64_t words[]={0xfc300000ull,3u<<16};const SlotFields hub(words);
 assert(hub.entries==31&&hub.speed==3&&hub.hub&&!hub.mtt&&hub.thinkTime==3);
 const uint64_t multi[]={0xfe300000ull,0};assert(SlotFields(multi).mtt);
 Event e{};e.type=32;e.slot=2;e.completion=27;assert(!hubTransferFailure(e));
 e.completion=6;assert(hubTransferFailure(e));
 puts("PASS command BSR/32+64-byte Slot Context/Single-TT/STALL/bounds ASanUBSan");
}
'''
with tempfile.TemporaryDirectory(prefix='b5q-usb-command-')as td:
 p=Path(td)/'command.cpp';p.write_text(fixture);out=p.with_suffix('')
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-I',str(root/'UniXNU-b5q/package'),str(p),'-o',str(out)],check=True)
 subprocess.run([str(out)],check=True)

# Exercise the actual periodic sampler: counters/frame numbers must not turn
# idle Device mode into two log lines per second. Lifecycle changes stay immediate.
source=(root/'UniXNU-b5q/package/QcomDwc3.cpp').read_text()
a=source.index('void deviceStats() {');b=source.index('\nvoid retryDevicePower()',a)
stats=source[a:b]
fixture=r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
unsigned logs;uint64_t now;
template<class... T>void IOLog(const char*,T...){logs++;}
uint64_t mach_absolute_time(){return now;}
void nanoseconds_to_absolutetime(uint64_t value,uint64_t *out){*out=value;}
constexpr int kRoleDevice=1;bool gDmaReady=true;int gRoleApplied=kRoleDevice;
uint32_t regs[0x800/4]{},native_usb_stats[40]{};
struct {volatile uint32_t *va=regs;}gGlobals;
uint32_t gIrqStormed,gDeviceStackAllowed,gXdciDesiredCalls,gXdciDesired,gXdciCableCalls;
struct Controller{unsigned power=4;unsigned getPowerState(){return power;}}controller,*gController=&controller;
STATS
int main(){
 deviceStats();assert(logs==2);
 for(unsigned i=0;i<10000;i++){
  now+=1000000;native_usb_stats[11]++;regs[0x70c/4]++;regs[0x40c/4]++;
  deviceStats();assert(logs==2);
 }
 now=30000000000ull;deviceStats();assert(logs==4);
 gDeviceStackAllowed=1;deviceStats();assert(logs==6);deviceStats();assert(logs==6);
 gController->power=0;deviceStats();assert(logs==8);
 gRoleApplied=2;now+=30000000000ull;deviceStats();assert(logs==8);
 gRoleApplied=kRoleDevice;deviceStats();assert(logs==10);
 puts("PASS actual Device stats:10000 activity-only samples silent,30s heartbeat,lifecycle/power transitions immediate ASanUBSan");
}
'''.replace('STATS',stats)
with tempfile.TemporaryDirectory(prefix='b5q-usb-device-stats-')as td:
 p=Path(td)/'stats.cpp';p.write_text(fixture);out=p.with_suffix('')
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(p),'-o',str(out)],check=True)
 subprocess.run([str(out)],check=True)


# Setup-stage STALL must retain the following Data+Status TRBs, not just
# unrelated entries before the Setup. Commands with no Input Context count.
fixture=r"""
#include <cassert>
#include <cstdint>
#include <map>
#include <cstdio>
#include "B5qUsbHostEvent.h"
int main(){
 using namespace B5qUsbHostEvent;std::map<uint64_t,uint64_t> memory;
 auto read=[&](uint64_t pa,uint64_t &v){auto i=memory.find(pa);if(i==memory.end())return false;v=i->second;return true;};
 memory[0x1000]=0x0008000001000680ull;memory[0x1008]=uint64_t((2u<<10)|(1u<<6)|1u)<<32;
 memory[0x1010]=0x9000;memory[0x1018]=(uint64_t((3u<<10)|(1u<<16)|1u)<<32)|8u;
 memory[0x1020]=0;memory[0x1028]=uint64_t((4u<<10)|1u)<<32;
 for(unsigned stage=0;stage<3;stage++){
  Event e{0x1000+16u*stage,0x06000008,(2u<<24)|(1u<<16),6,32,2,1,0};ControlTd td;
  assert(controlTd(e,read,td)&&td.setup==0x1000&&td.mask==7&&td.trbs[1][0]==0x9000);
  assert(((td.trbs[2][1]>>42)&63u)==4u);
  e.control|=4;assert(!controlTd(e,read,td));
 }
 memory.erase(0x1028);Event e{0x1000,0,(2u<<24)|(1u<<16),6,32,2,1,0};ControlTd td;
 assert(controlTd(e,read,td)&&td.mask==3);e.parameter=UINT64_MAX-15;assert(!controlTd(e,read,td));
 for(unsigned type:{9u,10u,11u,13u,14u,15u,16u,17u,23u}){
  memory[0x4000]=0x1230;memory[0x4008]=(uint64_t((2u<<24)|(1u<<16)|(type<<10)|1u)<<32)|31u;
  Event completion{0x4000,0,0,1,33,2,0,0};Command c;
  assert(command(completion,read,c)&&c.type==type&&c.parameter==0x1230&&c.status==31);
  completion.slot=1;assert(!command(completion,read,c));
 }
 for(unsigned normal:{1u,13u,26u,27u}){e.completion=normal;assert(!hubTransferFailure(e));}
 puts("PASS full3TRB TD/Setup+Data+Status failure positions/ED cookie/bounds/all slot2 commands/normal short+stop ASanUBSan");
}
"""
with tempfile.TemporaryDirectory(prefix='b5q-usb-full-control-')as td:
 p=Path(td)/'control.cpp';p.write_text(fixture);out=p.with_suffix('')
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-I',str(root/'UniXNU-b5q/package'),str(p),'-o',str(out)],check=True)
 subprocess.run([str(out)],check=True)

# Execute production role-switch order using the actual body with only
# its register/repeater dependencies mocked. Every hard reset re-inits PHY.
text=(root/'UniXNU-b5q/package/QcomDwc3.cpp').read_text()
a=text.index('bool setCoreRole(');b=text.index('\n// Lanes follow',a);method=text[a:b]
fixture=r"""
#include <cassert>
#include <cstdint>
#include <vector>
#include <cstdio>
constexpr int kRoleHost=2,kRoleDevice=1;int gCoreRole;bool gDeviceStackAllowed,repeaterOk=true;
constexpr uint32_t kGctlDisableClockGating=1,kUsb2SuspendPhy=64,kUsb2EnableLpm=256,kUsb3SuspendPhy=1u<<17;
uint32_t regs[0x300/4]{};struct {uint32_t *va=regs;}gGlobals;
std::vector<unsigned>events;
struct QcomDwc3Nub{static void route(void*){events.push_back(1);}};
void barrier(){}void IOSleep(unsigned ms){events.push_back(ms==100?2:ms==1?3:8);}
void restoreHostGlobals(){events.push_back(4);}
bool repeater(bool init,bool host){assert(!init);events.push_back(host?5:6);return repeaterOk;}
void phyInit(){events.push_back(7);}
METHOD
int main(){
 for(int role:{kRoleHost,kRoleDevice}){
  events.clear();assert(setCoreRole(role)&&gCoreRole==role);
  std::vector<unsigned>want={1,2,3};if(role==kRoleHost)want.push_back(4);want.push_back(role==kRoleHost?5:6);want.push_back(7);want.push_back(8);
  assert(events==want);
 }
 events.clear();repeaterOk=false;assert(!setCoreRole(kRoleHost));assert(events.back()==5);
 puts("PASS production role switch:core reset/repeater then PHY init+settle,failed repeater stops before PHY");
}
""".replace('METHOD',method)
with tempfile.TemporaryDirectory(prefix='b5q-role-phy-order-')as td:
 p=Path(td)/'role.cpp';p.write_text(fixture);out=p.with_suffix('')
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(p),'-o',str(out)],check=True)
 subprocess.run([str(out)],check=True)


# Run actual hold teardown: PMstop disables callouts and queues detach itself;
# a new asynchronous power request immediately before it races termination.
s=(root/'UniXNU-b5q/package/QcomDwc3.cpp').read_text()
a=s.index('void releaseHostPortPowerHolds() {');b=s.index('\nstatic void setHostPortHoldOwner',a)
release=s[a:b]
h=r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
namespace B5qUsbHostRole{constexpr unsigned kPortPowerHoldSlots=4;}
int gate=0;using IOLock=int;IOLock *hostPortHoldLock(){return &gate;}void IOLockLock(int *p){assert(!*p);*p=1;}void IOLockUnlock(int *p){assert(*p);*p=0;}
unsigned calls=0,holdReleases=0,portReleases=0,waited=0;int remaining=0;constexpr int gIOPowerPlane=1;
struct IORegistryEntry{void release(){}}parent;
struct IOService{void release(){assert(!gate);portReleases++;}};
struct B5qUsbPortPowerHold{
 bool stopped=false;void PMstop(){assert(!gate);stopped=true;calls++;}
 IORegistryEntry *copyParentEntry(int){assert(stopped);return remaining-->0?&parent:nullptr;}
 void release(){assert(stopped&&!gate);holdReleases++;}
 void changePowerStateTo(unsigned){assert(false&&"must not enqueue a fresh callout during teardown");}
};
struct HostPortHold{IOService *port;B5qUsbPortPowerHold *hold;bool busy;};
HostPortHold gHostPortHolds[4]{};IOService *gHostPortHoldOwner;
void IOSleep(unsigned ms){assert(ms==1);waited++;}void IOLog(const char*,...){}
RELEASE
int main(){for(int delay:{0,3,100}){IOService port;B5qUsbPortPowerHold hold;gHostPortHolds[0]={&port,&hold,false};gHostPortHoldOwner=&port;remaining=delay;unsigned before=waited;releaseHostPortPowerHolds();assert(!gHostPortHoldOwner&&!gHostPortHolds[0].port);assert(waited-before==unsigned(delay<50?delay:50));releaseHostPortPowerHolds();}assert(calls==3&&holdReleases==3&&portReleases==3);puts("PASS production PM hold teardown:PMstop without fresh callout,async detach0/3ms and bounded50ms timeout,balanced releases,idempotent");}
""".replace('RELEASE',release).replace('#include <cstdio>','#include <cstdio>\n#include <initializer_list>')
with tempfile.TemporaryDirectory(prefix='b5q-pm-stop-')as td:
 t=Path(td);(t/'test.cpp').write_text(h)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie',str(t/'test.cpp'),'-o',str(t/'test')],check=True);subprocess.run([str(t/'test')],check=True)
