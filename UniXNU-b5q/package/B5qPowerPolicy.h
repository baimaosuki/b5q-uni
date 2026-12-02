/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#include <stdint.h>
namespace B5qPower {
inline uint32_t cpuCap(unsigned domain,unsigned thermal){return !domain?UINT32_MAX:thermal>=3?1286000:thermal>=2?1536000:UINT32_MAX;}
inline unsigned cpuTarget(const uint32_t *khz,unsigned count,unsigned domain,unsigned thermal,unsigned want,bool frame,bool boost,unsigned framePct){
 if(!count)return 0;
 unsigned top=count-1;const uint32_t cap=cpuCap(domain,thermal);
 while(top&&khz[top]>cap)--top;
 if(!thermal&&domain==1&&frame){const unsigned pct=framePct<35?framePct:35;unsigned at=0;while(at<top&&uint64_t(khz[at+1])*100<=uint64_t(khz[top])*pct)++at;if(want<at)want=at;}
 if(!thermal&&domain&&boost){unsigned at=0;while(at<top&&uint64_t(khz[at])*100<uint64_t(khz[top])*70)++at;if(want<at)want=at;}
 return want>top?top:want;
}
inline unsigned gpuCeiling(const uint32_t *mhz,unsigned count,unsigned thermal){
 unsigned top=count-1;const unsigned cap=thermal>=3?295:thermal>=2?475:UINT32_MAX;
 while(top>1&&mhz[top]>cap)--top;return top;
}
// Busy work spanning at least two sampler windows keeps the first 220MHz
// OPP while composing; a genuinely idle span still returns the124MHz floor.
inline unsigned gpuActivityFloor(unsigned configured,uint64_t busy,uint64_t elapsed,unsigned activeMask){
 return elapsed&&busy*100>=elapsed*20&&(activeMask&(activeMask-1))&&configured<2?2:configured;
}
inline uint32_t l3Target(uint32_t maximum,unsigned thermal){return thermal?maximum<1000000?maximum:1000000:maximum;}
}
