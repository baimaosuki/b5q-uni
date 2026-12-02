"""Execute the actual worker's delay and before/after probe instrumentation."""
from pathlib import Path
import subprocess,tempfile
root=Path(__file__).resolve().parents[2];s=(root/'UniXNU-b5q/package/LegacyDisplayProbe.cpp').read_text()
a=s.index('void b5qPeripheralWorker(void *,wait_result_t) {');b=s.index('\nvoid startB5qPeripherals()',a);body=s[a:b].replace('void b5qPeripheralWorker(void *,wait_result_t)','void run()')
functions=['sheng_cpufreq_probe','sheng_board_clock_probe','sheng_thermal_probe','sheng_thermal_level_probe','sheng_buttons_probe','native_hid_input_probe','b5q_touch_probe','sheng_dpu_probe','sheng_usb_probe','b5q_wifi_probe','b5q_bluetooth_probe']
stub=r'''
#include <cassert>
#include <cstdio>
#include <cstdarg>
#include <cstring>
#include <string>
#include <vector>
std::vector<std::string> events;
void IOSleep(unsigned ms){assert(ms==3000);events.emplace_back("sleep3000");}
void IOLog(const char *fmt,...){char b[256];va_list ap;va_start(ap,fmt);vsnprintf(b,sizeof(b),fmt,ap);va_end(ap);events.emplace_back(b);}
void *current_thread(){return nullptr;}
void thread_set_thread_name(void *t,const char *name){assert(!t&&!strcmp(name,"b5q-peripherals"));}
void thread_terminate(void *){events.emplace_back("terminated");}
'''
p4=['b5q_backlight_probe','b5q_daily_probe','sheng_adsp_probe','sheng_audio_probe','sheng_video_probe']
for fn in p4:stub+=f'void {fn}(){{events.emplace_back("{fn}:called");}}\n'
for fn in functions:stub+=f'void {fn}(){{events.emplace_back("{fn}:called");}}\n'
expected=['sleep3000','B5qPeripherals: stage=after-display\n']
for fn in functions:expected += ['B5qPeripherals: step='+fn+':before\n',fn+':called','B5qPeripherals: step='+fn+':after\n']
expected+=['B5qPeripherals: step=p4-start:before\n']+[fn+':called' for fn in p4]+['B5qPeripherals: step=p4-start:after\n','B5qPeripherals: stage=ready\n','terminated']
import json
test='int main(){run();std::vector<std::string> expected={'+','.join(json.dumps(x)for x in expected)+'};assert(events==expected);puts("PASS actual peripheral worker: 3s delay,11probes and unchanged5 P4 starts with ordered step logs");}\n'
with tempfile.TemporaryDirectory(prefix='b5q-peripheral-steps-')as td:
 p=Path(td)/'test.cpp';p.write_text(stub+body+test);out=p.with_suffix('')
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(p),'-o',str(out)],check=True)
 subprocess.run([str(out)],check=True)

# The production governor policy is shared by CPU/L3 and GMU DCVS.
with tempfile.TemporaryDirectory(prefix='b5q-thermal-governor-') as td:
 p=Path(td)/'test.cpp';p.write_text(r'''
#include "B5qPowerPolicy.h"
#include "ThermalLevel.h"
#include <cassert>
#include <cstdio>
int main(){
 const uint32_t cpu[]={307200,768000,1286400,1497600,1920000};
 const uint32_t gpu[]={0,124,220,295,348,401,475,550,615};
 for(unsigned level=0;level<4;level++)for(unsigned d=0;d<3;d++){
  assert(B5qPower::cpuTarget(cpu,5,d,level,0,false,false,60)==0);
  auto top=B5qPower::cpuTarget(cpu,5,d,level,4,true,true,60);
  assert(cpu[top]<=B5qPower::cpuCap(d,level));
  if(level)assert(B5qPower::cpuTarget(cpu,5,d,level,0,true,true,60)==0);
 }
 assert(B5qPower::cpuTarget(cpu,5,0,0,0,true,true,60)==0);
 assert(B5qPower::cpuTarget(cpu,5,1,0,0,true,false,60)==0);
 assert(B5qPower::cpuTarget(cpu,5,2,0,0,true,false,60)==0);
 assert(B5qPower::cpuTarget(cpu,5,1,0,0,false,true,60)<4);
 assert(gpu[B5qPower::gpuCeiling(gpu,9,2)]<=475);
 assert(gpu[B5qPower::gpuCeiling(gpu,9,3)]<=295);
 assert(B5qPower::gpuActivityFloor(1,20,100,7)==2);
 assert(B5qPower::gpuActivityFloor(1,19,100,7)==1);
 assert(B5qPower::gpuActivityFloor(1,0,100,0)==1);
 assert(B5qPower::gpuActivityFloor(1,50,100,1)==1);
 assert(B5qPower::gpuActivityFloor(3,25,100,7)==3);
 assert(B5qPower::l3Target(0,0)==0&&B5qPower::l3Target(1920000,0)==1920000);
 assert(B5qPower::l3Target(1920000,1)==1000000);
 assert(thermal_level_input(0,69999,thermal_level_cpu_trips)==0);
 assert(thermal_level_input(0,70000,thermal_level_cpu_trips)==1);
 assert(thermal_level_input(0,80000,thermal_level_cpu_trips)==2);
 assert(thermal_level_input(0,88000,thermal_level_cpu_trips)==3);
 assert(thermal_level_input(3,87000,thermal_level_cpu_trips)==3);
 assert(thermal_level_input(3,85000,thermal_level_cpu_trips)==2);
 puts("PASS production governor: idle minima,E-core no frame floor,35percent d1 floor,submax boost,thermal CPU/GPU/L3 ceilings and hysteresis");
}
''')
 out=p.with_suffix('');subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-I'+str(root/'UniXNU-b5q/package'),p,'-o',out],check=True);subprocess.run([out],check=True)
