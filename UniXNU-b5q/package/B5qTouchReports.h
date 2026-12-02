// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "B5qTouchProtocol.h"
#include "B5qDisplayTransform.h"
namespace B5qTouch {
inline void displayPoint(unsigned x,unsigned y,unsigned angle,unsigned &outX,unsigned &outY){
 x=x>4095?4095:x;y=y>4095?4095:y;B5qDisplay::fromPhysical(x,y,4096,4096,angle,outX,outY);
}
enum class ReportResult {Ignore,Frame,Released,Unchanged};
// Own the complete contact set. Error/status packets cannot bypass release
// by arriving with a code different from the selected coordinate report.
struct Reports {
 Point points[12]={};
 uint8_t mode=0;
 unsigned palm=0,invalid=0,c2=0,identify=0,errors=0,releases=0,unchanged=0;
 bool reconfigure=false;
 unsigned quietDelayMs()const{return unchanged>=8?8:unchanged>=2?4:0;}
 void release() {releaseAll(points);++releases;}
 ReportResult error() {++errors;release();return ReportResult::Released;}
 ReportResult consume(uint8_t code,const uint8_t *data,size_t n,
                      const uint8_t *cfg,size_t cn,unsigned maximum) {
  if(code==0xc2) {++c2;release();return ReportResult::Released;}
  if(code==0x10) {++identify;reconfigure=true;release();return ReportResult::Released;}
  // OK, IDLE and BUSY may be interleaved with reports during commands.
  if(code<0x10 || code==0xff) {
   if(code==0 || code==1 || code==7)return ReportResult::Ignore;
   return error();
  }
  if(!mode || code!=mode)return ReportResult::Ignore;
  Point previous[12];for(unsigned i=0;i<12;i++)previous[i]=points[i];
  DeltaStats stats;
  const bool ok=code==0x11?parse(cfg,cn,data,n,points,maximum,&stats):
                code==0xc1?sec(data,n,points,&stats):false;
  if(!ok)return error();
  palm+=stats.palm;invalid+=stats.invalid;
  bool changed=false;
  for(unsigned i=0;i<12;i++)changed|=points[i].kind!=previous[i].kind ||
   (points[i].kind==1&&(points[i].x!=previous[i].x||points[i].y!=previous[i].y));
  if(!changed){++unchanged;return ReportResult::Unchanged;}
  unchanged=0;return ReportResult::Frame;
 }
};
}
