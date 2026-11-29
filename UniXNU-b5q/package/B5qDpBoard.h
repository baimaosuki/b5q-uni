/* SPDX-License-Identifier: GPL-2.0-only */
/* b5q.dts dp_aux_* pinctrl + original secdp_power_set/unset_gpio.
 * No PS5169, USB GPIO11 guess, or alternate board pin is used. */
#pragma once
#include <stdint.h>
namespace B5qDp {
struct AuxPins {
 static constexpr unsigned select=180,enable=183;
 uint32_t config[2]{},out[2]{};bool owned=false;uint8_t inMismatch=0;
 template<class Io>bool output(Io &io,unsigned pin,bool high){
  const uint32_t oldCfg=io.gpioRead(pin,0);
  const uint32_t value=(io.gpioRead(pin,4)&~2u)|(high?2u:0u);
  io.gpioWrite(pin,4,value);
  // GPIO function0, bias-disable, drive2mA, OE=1; unrelated bits retained.
  // Samsung pinctrl-msm: EGPIO_PRESENT(11) requires EGPIO_ENABLE(12)
  // for APSS pad ownership, as in the board's WCN GPIO implementation.
  uint32_t nextCfg=(oldCfg&~0x3ffu)|0x200u;
  if(oldCfg&(1u<<11))nextCfg|=1u<<12;
  io.gpioWrite(pin,0,nextCfg);
  io.gpioWrite(pin,4,value); // Drive the pad again after ownership changes.
  const uint32_t readCfg=io.gpioRead(pin,0);
  const bool cfg=(readCfg&0x3ffu)==0x200u&&
   (!(oldCfg&(1u<<11))||(readCfg&(1u<<12)));
  const bool out=bool(io.gpioRead(pin,4)&2u)==high;
  const bool in=bool(io.gpioRead(pin,4)&1u)==high;
  if(!in)inMismatch|=uint8_t(pin==select?1u:pin==enable?2u:0u);
  // IN mismatch remains diagnostic; CFG/OUT must include EGPIO ownership.
  return cfg&&out;
 }
 template<class Io>bool begin(Io &io,bool reverse){
  if(owned)return false;
  inMismatch=0;
  config[0]=io.gpioRead(select,0);out[0]=io.gpioRead(select,4);
  config[1]=io.gpioRead(enable,0);out[1]=io.gpioRead(enable,4);owned=true;
  if(!output(io,enable,true)||!output(io,select,reverse)||
     (io.delay(100),!output(io,enable,false))){
   // A failed ownership/output readback must not poison later insertions.
   // Best effort isolation precedes unconditional restoration, even if the
   // same hardware failure also prevents end() from taking its normal path.
   (void)output(io,enable,true);io.delay(100);
   io.gpioWrite(select,4,out[0]);io.gpioWrite(select,0,config[0]);
   io.gpioWrite(enable,4,out[1]);io.gpioWrite(enable,0,config[1]);
   owned=false;return false;
  }
  io.delay(100);
  inMismatch=0;
  if(bool(io.gpioRead(select,4)&1u)!=reverse)inMismatch|=1;
  if(bool(io.gpioRead(enable,4)&1u)!=false)inMismatch|=2;
  return true;
 }
 template<class Io>bool end(Io &io){
  if(!owned)return true;
  if(!output(io,enable,true))return false;io.delay(100);
  io.gpioWrite(select,4,out[0]);io.gpioWrite(select,0,config[0]);
  io.gpioWrite(enable,4,out[1]);io.gpioWrite(enable,0,config[1]);owned=false;return true;
 }
};
}
