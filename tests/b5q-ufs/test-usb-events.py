from pathlib import Path
import subprocess,tempfile
root=Path(__file__).resolve().parents[2]
with tempfile.TemporaryDirectory(prefix='b5q-usb-events-')as td:
 out=Path(td)/'test'
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-I',str(root/'UniXNU-b5q/package'),str(Path(__file__).with_suffix('.cpp')),'-o',str(out)],check=True)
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
