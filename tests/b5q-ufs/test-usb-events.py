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
