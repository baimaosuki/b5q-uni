/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#include "B5qMediaDma.h"
// The kit addresses the architectural aperture. Only this owned CB has a
// physical mapping. ID/GR1 reads are immutable firmware snapshots; GR1
// writes can only verify that the requested image is already installed.
namespace B5qVideoContext {
struct View {
 B5qMediaDma::State state{};
 uint64_t offset()const{return uint64_t(state.cbPages+state.cbBank)*4096;}
 uint64_t physical()const{return state.smmuBase+offset();}
 bool cb(uint64_t at,unsigned bytes)const{return at>=offset()&&at-offset()<=4096-bytes&&!(at&(bytes-1));}
 bool snapshot(uint64_t at,uint32_t &value)const{
  if(at==0x20)value=state.id0;
  else if(at==0x24)value=state.id1;
  else if(at==0x28)value=state.id2;
  else if(at==4096+state.cbBank*4)value=state.cbar;
  else if(at==4096+0x800+state.cbBank*4)value=state.cba2r;
  else return false;
  return true;
 }
 bool verifyRoute(uint64_t at,uint32_t value)const{
  uint32_t old=0;return (at==4096+state.cbBank*4||at==4096+0x800+state.cbBank*4)&&snapshot(at,old)&&value==old;
 }
};
}
