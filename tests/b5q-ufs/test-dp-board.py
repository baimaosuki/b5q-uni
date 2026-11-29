#!/usr/bin/env python3
"""Actual native AUX switch helper: CC polarity, active-low enable, restoration."""
from pathlib import Path
import hashlib,subprocess,tempfile
R=Path(__file__).resolve().parents[2]
D=R/'artifacts/b5q-p4-work/samsung-source/full/qcom/opensource/display-drivers/msm/dp/dp_power.c'
s=D.read_text()
assert 'void secdp_power_set_gpio(bool flip)'in s and 'gpio_direction_output(config->gpio, 0);'in s
dts=(R/'uefi-b5q/Resources/DTBs/b5q.dts').read_text()
assert 'qcom,aux-en-gpio = <0x7d 0xb7 0x00>;'in dts and 'qcom,aux-sel-gpio = <0x7d 0xb4 0x00>;'in dts
assert 'secdp,aux-sel-inv;'not in dts
h=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <vector>
#include <tuple>
#include <random>
#include "B5qDpBoard.h"
using namespace B5qDp;
struct Io {
 uint32_t cfg[2]{},out[2]{};bool stuck=false,failEnable=false,sticky=false;unsigned elapsed=0;
 std::vector<std::tuple<unsigned,unsigned,uint32_t>>writes;
 unsigned index(unsigned pin){assert(pin==180||pin==183);return pin==183;}
 uint32_t gpioRead(unsigned pin,unsigned off){unsigned i=index(pin);assert(off==0||off==4);
  if(!off)return cfg[i];return (out[i]&~1u)|uint32_t(stuck?1:((cfg[i]&0x200)&&(!(cfg[i]&0x800u)||(cfg[i]&0x1000u))?((out[i]>>1)&1u):1));}
 void gpioWrite(unsigned pin,unsigned off,uint32_t value){unsigned i=index(pin);assert(off==0||off==4);
  if(off)out[i]=value&~1u;else if(failEnable&&pin==183){if(!sticky)failEnable=false;return;}else cfg[i]=value;writes.emplace_back(pin,off,value);}
 void delay(unsigned us){elapsed+=us;}
};
int main(){
 {Io io;io.cfg[0]=io.cfg[1]=0x0a00;io.out[0]=0x10;io.out[1]=0x20;const auto before=io;
  io.failEnable=io.sticky=true;AuxPins p;assert(!p.begin(io,true)&&!p.owned);
  for(unsigned i=0;i<2;i++)assert(io.cfg[i]==before.cfg[i]&&io.out[i]==before.out[i]);
  io.failEnable=false;assert(p.begin(io,true)&&p.end(io));}
unsigned cases=0;std::mt19937 rng(0x180183);
 // Before APSS ownership, the output latch changes but the input stays high.
 {Io io;io.cfg[0]=0x0a00;io.gpioWrite(180,4,0);assert(io.gpioRead(180,4)&1u);
  io.gpioWrite(180,0,0x1a00);io.gpioWrite(180,4,0);assert(!(io.gpioRead(180,4)&1u));}
 for(uint32_t initial:{0x0a00u,0u})for(bool reverse:{false,true})for(bool fail:{false,true}){
  Io io;io.cfg[0]=io.cfg[1]=initial;const auto before=io;io.failEnable=fail;
  AuxPins p;assert(p.begin(io,reverse)==!fail);
  if(!fail){
   assert(p.inMismatch==0&&bool(io.gpioRead(180,4)&1u)==reverse&&!(io.gpioRead(183,4)&1u));
   const auto n=io.writes.size();assert(p.end(io));
   // Close AUX while APSS still owns the output; restore only after the delay.
   assert(std::get<0>(io.writes[n])==183&&std::get<1>(io.writes[n])==4&&(std::get<2>(io.writes[n])&2u));
  }
  assert(!p.owned);for(unsigned i=0;i<2;i++)assert(io.cfg[i]==before.cfg[i]&&io.out[i]==before.out[i]);cases++;
 }
 for(unsigned n=0;n<4096;n++)for(bool reverse:{false,true}){
  Io io;for(unsigned i=0;i<2;i++){io.cfg[i]=rng();io.out[i]=rng()&~1u;}
  const auto before=io;AuxPins p;assert(p.begin(io,reverse)&&p.owned&&io.elapsed==200);
  assert((io.cfg[0]&0x3ff)==0x200&&(io.cfg[1]&0x3ff)==0x200);
  assert(bool(io.gpioRead(180,4)&1)==reverse&&!(io.gpioRead(183,4)&1));
  for(unsigned i=0;i<2;i++){
   assert((io.cfg[i]&~0x13ffu)==(before.cfg[i]&~0x13ffu));
   assert(!(before.cfg[i]&0x800u)||(io.cfg[i]&0x1000u));
  }
  // First disable AUX, then change selection, then enable it low.
  assert(std::get<0>(io.writes[0])==183&&std::get<1>(io.writes[0])==4&&(std::get<2>(io.writes[0])&2));
  auto writes=io.writes.size();assert(!p.begin(io,!reverse)&&io.writes.size()==writes);
  assert(p.end(io)&&!p.owned&&io.elapsed==300);
  for(unsigned i=0;i<2;i++)assert(io.cfg[i]==before.cfg[i]&&io.out[i]==before.out[i]);
  writes=io.writes.size();assert(p.end(io)&&io.writes.size()==writes);cases++;
 }
 {Io io;io.stuck=true;AuxPins p;assert(p.begin(io,false)&&p.owned);assert(p.inMismatch==3);
  assert(p.end(io)&&!p.owned);assert(p.begin(io,true)&&p.end(io));cases++;}
 {Io io;io.failEnable=true;io.cfg[0]=0xaaaa;io.cfg[1]=0xbbbb;io.out[0]=0x11111110;io.out[1]=0x22222220;
  const auto before=io;AuxPins p;assert(!p.begin(io,false)&&!p.owned);
  for(unsigned i=0;i<2;i++)assert(io.cfg[i]==before.cfg[i]&&io.out[i]==before.out[i]);cases++;}
 printf("PASS native DP AUX switch %u GPIO180/183 cases/CC1CC2/active-low/latch/readback/rollback/noGPIO11 ASanUBSan\n",cases);
}
'''
with tempfile.TemporaryDirectory(prefix='b5q-dp-board-')as td:
 t=Path(td);(t/'test.cpp').write_text(h)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-I'+str(R/'UniXNU-b5q/package'),str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 subprocess.run([str(t/'test')],check=True)
