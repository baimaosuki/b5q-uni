/* SPDX-License-Identifier: GPL-2.0-only */
/* Samsung dispcc-kalama.c / clk-rcg2.c479..536,1714..1771. */
#pragma once
#include <stdint.h>
#include "B5qDpAux.h"
namespace B5qDp {
struct Ratio {
 uint32_t m=0,n=0;
 bool make(uint32_t output,uint32_t input){
  m=n=0;if(!output||!input||output>input)return false;
  // Samsung Linux lib/math/rational.c: convergents plus the nearest
  // bounded semi-convergent. Keep exact ratios whenever they fit.
  uint64_t a=output,b=input,p0=0,q0=1,p1=1,q1=0;
  while(b){
   const uint64_t previous=b,term=a/b;b=a%b;a=previous;
   const uint64_t p2=p0+term*p1,q2=q0+term*q1;
   if(p2>65535||q2>65535){
    uint64_t t=UINT64_MAX;
    if(q1)t=(65535-q0)/q1;
    if(p1){const uint64_t bound=(65535-p0)/p1;if(bound<t)t=bound;}
    if(!q1||2*t>term||(2*t==term&&q0*previous>q1*b)){
     p1=p0+t*p1;q1=q0+t*q1;
    }
    break;
   }
   p0=p1;p1=p2;q0=q1;q1=q2;
  }
  if(!p1||!q1||p1>q1)return false;
  m=uint32_t(p1);n=uint32_t(q1);return true;
 }
};
template<class Io>struct Clock {
 Io &io;uint32_t last=0;unsigned failed=0;
 // Claim each branch before its enable write, including a failed HALT poll.
 bool auxOwned=false,linkOwned=false,ifaceOwned=false,pixelOwned=false;
 explicit Clock(Io &owner):io(owner){}
 bool update(unsigned off,uint32_t cfg,const Ratio *ratio=nullptr){
  constexpr uint32_t mask=31|(7u<<8)|(3u<<12)|(1u<<20);
  if(ratio&&ratio->m!=ratio->n){
   const uint32_t diff=ratio->n-ratio->m;uint32_t d=ratio->n;
   if(d<ratio->m)d=ratio->m;if(d>2*diff)d=2*diff;
   io.write(Block::DispCc,off+8,ratio->m);io.write(Block::DispCc,off+12,(~diff)&65535);io.write(Block::DispCc,off+16,(~d)&65535);cfg|=2u<<12;
  }
  io.write(Block::DispCc,off+4,(io.read(Block::DispCc,off+4)&~mask)|(cfg&mask));
  io.write(Block::DispCc,off,io.read(Block::DispCc,off)|1);
  for(unsigned us=0;us<1000;us+=10){last=io.read(Block::DispCc,off);if(!(last&1))return true;io.delay(10);}failed=off;return false;
 }
 bool branch(unsigned off){
  io.write(Block::DispCc,off,io.read(Block::DispCc,off)|1);
  for(unsigned us=0;us<1000;us+=10){last=io.read(Block::DispCc,off);if(!(last&(1u<<31)))return true;io.delay(10);}failed=off;return false;
 }
 bool disableBranch(unsigned off){
  io.write(Block::DispCc,off,io.read(Block::DispCc,off)&~1u);
  for(unsigned us=0;us<1000;us+=10){last=io.read(Block::DispCc,off);if(last&(1u<<31))return true;io.delay(10);}failed=off;return false;
 }
 bool stopPixel(){if(!pixelOwned)return true;if(!disableBranch(0x8050))return false;pixelOwned=false;return true;}
 bool stopLink(bool ownedOnly=false){
  // Original dp_ctrl_disable_link_clock: drop child branches before PLL.
  const bool pixel=(!ownedOnly||pixelOwned)?disableBranch(0x8050):true;
  const bool iface=(!ownedOnly||ifaceOwned)?disableBranch(0x8048):true;
  const bool link=(!ownedOnly||linkOwned)?disableBranch(0x8040):true;
  if(pixel)pixelOwned=false;if(iface)ifaceOwned=false;if(link)linkOwned=false;
  return pixel&&iface&&link;
 }
 bool stopAux(){if(!auxOwned)return true;if(!disableBranch(0x8058))return false;auxOwned=false;return true;}
 bool aux(){if(!update(0x81bc,1))return false;auxOwned=true;return branch(0x8058);}
 bool link(){
  if(!update(0x8170,0x101))return false;
  linkOwned=true;if(!branch(0x8040))return false;
  ifaceOwned=true;return branch(0x8048);
 }
 bool pixel(uint32_t pixelKHz,unsigned rate){
  if(rate!=6&&rate!=10&&rate!=20&&rate!=30)return false;Ratio ratio;
  // The DT pixel_parent is DP0_PHY_PLL_VCO_DIV_CLK (parent-map4 cfg2),
  // not the lower link-symbol clock. Samsung 4nm sets VCO/div to
  // 810MHz for RBR and1350MHz for HBR/HBR2/HBR3.
  if(!ratio.make(pixelKHz,rate==6?810000u:1350000u))return false;
  if(!update(0x818c,0x201,&ratio))return false;pixelOwned=true;return branch(0x8050);
 }
};
}
