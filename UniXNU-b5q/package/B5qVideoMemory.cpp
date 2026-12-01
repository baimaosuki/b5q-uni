/* SPDX-License-Identifier: GPL-2.0-only */
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <libkern/c++/OSData.h>
#include "B5qVideoMemory.h"
bool b5q_video_memory_init(B5qMediaDma::State *out) {
 if(!out)return false;
 uint32_t flag=0;B5qMediaDma::State state{};
 auto *chosen=IORegistryEntry::fromPath("/chosen",gIODTPlane);
 auto *ready=chosen?OSDynamicCast(OSData,chosen->getProperty("b5q-video-dma-ready")):nullptr;
 auto *data=chosen?OSDynamicCast(OSData,chosen->getProperty("b5q-video-dma-state")):nullptr;
 if(ready&&ready->getLength()==sizeof(flag))memcpy(&flag,ready->getBytesNoCopy(),sizeof(flag));
 if(data&&data->getLength()==sizeof(state))memcpy(&state,data->getBytesNoCopy(),sizeof(state));
 OSSafeReleaseNULL(chosen);
 if(!B5qMediaDma::ready(flag,state,B5qMediaDma::Kind::Video))return false;
 *out=state;
 IOLog("B5qVideo: firmware-owned-CB bank=%u pages=%u idr2=%x dynamic=1 reserved-video-bytes=0\n",state.cbBank,state.cbPages,state.id2);
 return true;
}
void b5q_video_pool_log(const char *operation,uint32_t session,uint32_t width,uint32_t height,uint64_t requested,uint32_t alignment,int result,bool force){
 static uint32_t count;const uint32_t n=++count;if(!force&&n>32&&n%256)return;
 IOLog("B5qVideo: dynamic op=%s session=%u session_wxh=%ux%u requested=%llu align=%u result=%d count=%u\n",operation,session,width,height,requested,alignment,result,n);
}
// The mapped descriptor is now the actual client memory. No staging pool or
// second copy exists; IrisMedia's normal cacheSync performs data visibility.
bool b5q_video_input(QcomIrisBuffer *b,uint64_t bytes){return b&&b->memory&&bytes&&bytes<=b->clientBytes;}
bool b5q_video_output(QcomIrisBuffer *b,uint64_t at,uint64_t bytes){return b&&b->memory&&at<=b->clientBytes&&bytes<=b->clientBytes-at;}
