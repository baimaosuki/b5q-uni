// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>
namespace B5qMax77705 {
constexpr uint8_t pmic=0x66,charger=0x69,muic=0x25;
// Samsung max77705-private.h DETAILS_01 (B4), not DETAILS_00 (B3).
enum class ChargeState {Unknown,Charging,Full,NotCharging,Discharging};
inline ChargeState chargeState(uint8_t detail) {
 switch(detail&15u){
 case 0:case 1:case 2:return ChargeState::Charging;
 case 3:case 4:return ChargeState::Full;
 case 5:case 6:case 7:return ChargeState::NotCharging;
 case 8:case 10:case 11:return ChargeState::Discharging;
 default:return ChargeState::Unknown;
 }
}
struct ChargeDiagnostic {
 uint8_t values[7]={255,255,255,255,255,255,255},pd0=255;
 uint8_t valid=0;
 template<class Io> void read(Io &io){
  static constexpr uint8_t registers[]={0xb3,0xb4,0xb5,0xb7,0xb9,0xc0,0xc3};
  for(unsigned i=0;i<7;i++)if(io.read(charger,registers[i],values[i]))valid|=1u<<i;
  if(io.read(muic,0x0c,pd0))valid|=128u;
 }
};
// Samsung max77705_chg_set_mode_state: preserve charger/buck state;
// UNO->OTG passes through buck for at least1ms.
// Native PDIC evidence: CC_STATUS0 0x0a bits7:6 are CCPinStat,
// bits2:0 are power role (1 sink,2 source). PD_STATUS1 0x0d bit7 is
// data role (0 UFP/device,1 DFP/host). Never infer data role from power.
struct Cable {
 uint8_t cc0=0,cc1=0,pd=0,bc=0;
 bool valid=false;
 bool water() const {return (cc1&2)!=0;}
 bool vconnCandidate() const {
  const unsigned pin=cc0>>6;
  return valid&&!water()&&!(cc0&7)&&(cc0&8)&&(pin==1||pin==2);
 }
 bool sourceCandidate() const {return vconnCandidate()&&(pd&0x80);}
 unsigned power() const {return valid&&!water()?((cc0&7)?(cc0&7):sourceCandidate()?2u:0u):0;}
 unsigned pollIntervalMs() const {
  // A quiet detached port still samples within the Source->VBUS window.
  return !valid?1000u:vconnCandidate()?50u:attached()?1000u:100u;
 }
 bool attached() const {return power()==1 || power()==2;}
 int role() const {return attached()?((pd&0x80)?2:1):0;}
 int orientation() const {
  const unsigned pin=cc0>>6;
  return attached()&&(pin==1||pin==2)?int(pin-1):-1;
 }
 bool sourceVbus(int requestedRole) const {return requestedRole!=0&&power()==2;}
 // VBUS is an output while sourcing OTG. Its BC_STATUS feedback is not
 // a cable/role change; CC power/data/orientation/water remain significant.
 uint32_t signature() const {
  return valid?0x80000000u|((cc0&0xc0u)|power())|(uint32_t(cc1&2)<<8)|
                     (uint32_t(pd&0x80)<<16):0;
 }
 // PR_Swap changes power without disconnecting the Alt Mode/data lanes.
 // Orientation, water, data role and validity still invalidate the session.
 uint32_t dpSessionSignature() const {
  return valid?0x80000000u|(cc0&0xc0u)|(uint32_t(cc1&2u)<<8)|
                     (uint32_t(pd&0x80u)<<16):0;
 }
};
template<class Io> bool readCable(Io &io,Cable &out){
 Cable next;uint8_t end=0;
 // Reading status leaves all read-to-clear interrupt registers untouched.
 const bool ok=io.read(muic,0x0a,next.cc0)&&io.read(muic,0x0b,next.cc1)&&
               io.read(muic,0x0d,next.pd)&&io.read(muic,0x08,next.bc)&&
               io.read(muic,0x0a,end)&&next.cc0==end;
 next.valid=ok;out=next;return ok;
}
// Samsung max77705.h: CCCTRL1 SrcSnk bit4, SnkSrc bit3, Detect bit0.
// Preserve bits7:5 (source current) and existing debug/audio configuration.
constexpr uint8_t ccDrpMask=0x19,ccControlRead=0x0b,ccControlWrite=0x0c;
struct DrpState {
 uint8_t before=0xff,after=0xff,requested=0xff,pd0=0xff;
 unsigned stage=0;bool wrote=false,deferred=false;
 Cable cable;
};
template<class Io,class M> bool configureDrp(Io &io,M &mailbox,DrpState &s){
 s={};uint8_t response[2]={};
 s.stage=1;
 if(!readCable(io,s.cable)||!io.read(muic,0x0c,s.pd0)||s.cable.water())return false;
 if(!mailbox.command(ccControlRead,nullptr,0,response,1))return false;
 s.before=s.after=response[1];s.requested=s.before|ccDrpMask;
 if((s.before&ccDrpMask)==ccDrpMask){s.stage=5;return true;}
 s.stage=2;
 // A cable can arrive while the opcode is pending: resample before any
 // role-policy write. Leave all live negotiated sessions and wet ports alone.
 if(!readCable(io,s.cable))return false;
 if(s.cable.attached()||s.cable.water()||(s.cable.bc&0x80)){
  s.deferred=true;return true;
 }
 s.stage=3;
 if(!mailbox.command(ccControlWrite,&s.requested,1,response,1))return false;
 s.wrote=true;s.stage=4;
 if(!mailbox.command(ccControlRead,nullptr,0,response,1))return false;
 s.after=response[1];
 // Require both role/detection bits and unchanged source current bits.
 if((s.after&ccDrpMask)!=ccDrpMask || (s.after&0xe0)!=(s.before&0xe0))return false;
 s.stage=5;return true;
}
template<class Io> bool update(Io &io,uint8_t reg,uint8_t mask,uint8_t value){
 uint8_t old=0,check=0;if(!io.read(charger,reg,old))return false;
 const uint8_t next=(old&~mask)|(value&mask);
 return (old==next||io.write(charger,reg,next))&&io.read(charger,reg,check)&&check==next;
}
// Samsung BC_STATUS ChgTyp[1:0]: SDP1/CDP2/DCP3; CC_STATUS0
// CCIStat[5:4]:1=default,2=1.5A,3=3A. PD_STATUS0 is a message ID,
// not a negotiated current contract: nonzero never authorizes more current.
struct ChargePolicy {
 unsigned stage=0,inputMa=500,chargeMa=500,reason=0;
 uint8_t before[3]={255,255,255},after[3]={255,255,255},details=255,pd0=255;
 bool changed=false,eligible=false;
};
inline unsigned sinkInputMa(const Cable &c,unsigned &reason){
 const unsigned cc=(c.cc0>>4)&3,bc=c.bc&3;
 if(cc>=2){reason=1;return 1500;}
 if(bc==2||bc==3){reason=2;return 1500;}
 reason=0;return 500;
}
template<class Io>bool sinkCharge(Io &io,bool sourceRequested,ChargePolicy &s){
 s={};Cable cable;
 s.stage=1;
 if(!readCable(io,cable)||!io.read(charger,0xb3,s.details)||!io.read(muic,0x0c,s.pd0))return false;
 const uint8_t regs[]={0xb7,0xb9,0xc0};
 for(unsigned i=0;i<3;i++)if(!io.read(charger,regs[i],s.before[i]))return false;
 for(unsigned i=0;i<3;i++)s.after[i]=s.before[i];
 const unsigned mode=s.before[0]&15;
 const bool sink=!sourceRequested&&cable.power()==1&&!cable.water()&&
                  (cable.bc&0x80)&&((s.details>>5)&3)==3;
 // Touch only normal BUCK/CHG modes; never convert UNO/boost/OTG into charging.
 if(!sink){
  if(mode==5){s.stage=2;s.changed=true;return update(io,0xb7,15,4)&&io.read(charger,0xb7,s.after[0]);}
  s.stage=8;return true;
 }
 if(mode!=0&&mode!=4&&mode!=5){s.stage=8;return true;}
 s.eligible=true;s.inputMa=sinkInputMa(cable,s.reason);s.chargeMa=s.inputMa;
 // Configure current before enabling CHG. Revalidate CC/CHGIN before each
 // write, not just the initial snapshot: hardware role changes asynchronously.
 auto stillSink=[&](){Cable live;uint8_t d=0,m=0;
  return !sourceRequested&&readCable(io,live)&&live.power()==1&&!live.water()&&
   live.cc0==cable.cc0&&live.pd==cable.pd&&live.bc==cable.bc&&
   io.read(charger,0xb3,d)&&((d>>5)&3)==3&&io.read(charger,0xb7,m)&&
   ((m&15)==0||(m&15)==4||(m&15)==5);};
 const uint8_t values[]={5,uint8_t(s.chargeMa/50),uint8_t(s.inputMa/25-1)};
 const uint8_t masks[]={15,0x3f,0x7f};
 const unsigned order[]={2,1,0};
 for(unsigned index:order){
  s.stage=3+index;
  if(!stillSink()){uint8_t current=0;if(io.read(charger,0xb7,current)&&(current&15)==5)update(io,0xb7,1,0);return false;}
  const uint8_t wanted=(s.before[index]&~masks[index])|(values[index]&masks[index]);
  if(s.before[index]!=wanted)s.changed=true;
  if(!update(io,regs[index],masks[index],values[index])||!io.read(charger,regs[index],s.after[index])){
   // Fail closed. Only the CHG bit is removed, leaving any new OTG mode intact.
   uint8_t modeNow=0;if(io.read(charger,0xb7,modeNow)&&(modeNow&15)==5)update(io,0xb7,1,0);
   return false;
  }
 }
 // Check the hardware role once more after readback. CC can change during
 // an I2C transaction; remove CHG if the final snapshot is no longer Sink.
 if(!stillSink()){uint8_t current=0;if(io.read(charger,0xb7,current)&&(current&15)==5)update(io,0xb7,1,0);return false;}
 s.stage=7;return true;
}
template<class Io,class Delay> bool otg(Io &io,bool on,Delay delay){
 uint8_t mode=0,ok=0;if(!io.read(charger,0xb7,mode))return false;
 if(!on){
  unsigned m=mode&15;unsigned next=m==10?0:m==14?4:m==15?5:m;
  return update(io,0xbd,0x0c,0x0c)&&update(io,0xb7,15,next);
 }
 if(!io.read(charger,0xb2,ok) || !(ok&4) || (ok&0x20))return false;
 if((mode&15)==5||(mode&15)==15){if(!update(io,0xb7,1,0))return false;mode&=~1u;}
 if(!update(io,0xbd,0x0c,0x0c)||!update(io,0xb9,0xc0,0x40)||!update(io,0xc2,0x7f,0))return false;
 unsigned m=mode&15,next=0;
 switch(m){case 0:next=10;break;case 4:next=14;break;case 5:next=15;break;
 case 8:case 12:case 13:if(!update(io,0xb7,15,4))return false;delay(1000);next=m==8?10:14;break;
 case 10:case 14:case 15:next=m;break;default:return false;}
 uint8_t c3=0;if(!io.read(charger,0xc3,c3))return false;
 // The Samsung mode-F WCIN workaround surrounds the mode write.
 if(next==15 && !update(io,0xc3,0x40,0))return false;
 bool success=update(io,0xb7,15,next);
 if(next==15)success=update(io,0xc3,0x40,c3)&&success;
 if(!success)update(io,0xb7,15,m==0?0:m==5?5:4);
 return success;
}
}
