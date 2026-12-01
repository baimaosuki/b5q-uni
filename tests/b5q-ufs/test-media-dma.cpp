/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <vector>
#include "B5qVideoContext.h"
extern "C" {
#include "QcomIrisMmu.h"
}
using B5qMediaDma::State;
static B5qVideoContext::View view;
alignas(4096)static uint8_t cb[4096];
static unsigned physicalReads,physicalWrites;
static int r32(void*,size_t at,uint32_t *v){
 if(view.snapshot(at,*v))return 0;
 if(!view.cb(at,4))return 1;
 physicalReads++;memcpy(v,cb+at-view.offset(),4);return 0;
}
static int r64(void*,size_t at,uint64_t *v){if(!view.cb(at,8))return 1;physicalReads++;memcpy(v,cb+at-view.offset(),8);return 0;}
static int w32(void*,size_t at,uint32_t v){
 if(view.verifyRoute(at,v))return 0;
 if(!view.cb(at,4))return 1;
 physicalWrites++;if(at-view.offset()==0x58){uint32_t old;memcpy(&old,cb+0x58,4);v=old&~v;}
 memcpy(cb+at-view.offset(),&v,4);return 0;
}
static int w64(void*,size_t at,uint64_t v){if(!view.cb(at,8))return 1;physicalWrites++;memcpy(cb+at-view.offset(),&v,8);return 0;}
static int barrier(void*){return 0;}
static std::vector<void*> pages;
static bool refuse;
static int allocate(void*,uint64_t *pa,volatile uint64_t **map){
 if(refuse)return 1;void *p=nullptr;if(posix_memalign(&p,4096,4096))return 1;
 memset(p,0,4096);pages.push_back(p);*pa=0x900000000ULL+(pages.size()-1)*4096;*map=(uint64_t*)p;return 0;
}
static volatile uint64_t *find(void*,uint64_t pa){
 if(pa<0x900000000ULL||(pa&4095)||(pa-0x900000000ULL)/4096>=pages.size())return nullptr;
 return (uint64_t*)pages[(pa-0x900000000ULL)/4096];
}
static int overlaps(void*,uint64_t pa,uint64_t bytes){return pa<0x900000000ULL+pages.size()*4096&&pa+bytes>0x900000000ULL;}
static int publish(void*,volatile uint64_t*,size_t n){assert(n==4096);return 0;}
static void *hostAlloc(void*,size_t n){return malloc(n);}
static void hostFree(void*,void *p,size_t){free(p);}
int main(){
 State s{};s.version=2;s.kind=2;s.sid[0]=0x1940;s.sid[1]=0x1947;
 s.iova=0x40000000;s.tableBase=0xff000000;s.tableBytes=4096;s.smmuBase=0x15000000;
 s.cbBank=7;s.id0=1u<<30;s.id1=0x60000050;s.id2=0x1555;s.cbPages=128;s.cbar=0x1f300;s.cba2r=1;s.asid=7;
 assert(B5qMediaDma::ready(1,s,B5qMediaDma::Kind::Video));
 for(unsigned n=0;n<9;n++){State bad=s;
  if(n==0)bad.poolBytes=512u<<20;if(n==1)bad.poolBase=0x960000000;if(n==2)bad.smmuBase=0x15001000;
  if(n==3)bad.cbBank=80;if(n==4)bad.cbPages=64;if(n==5)bad.id1|=1u<<31;
  if(n==6)bad.cbar=0;if(n==7)bad.cba2r=0;if(n==8)bad.tableBytes=0x20000;
  assert(!B5qMediaDma::ready(1,bad,B5qMediaDma::Kind::Video));
 }
 State audio{};audio.version=2;audio.kind=1;audio.sid[0]=0x801001;audio.sid[1]=0x1061;
 audio.poolBase=0xc0000000;audio.poolBytes=0x200000;audio.iova=0xa0000000;audio.tableBase=0xff000000;audio.tableBytes=0x20000;
 assert(B5qMediaDma::ready(1,audio,B5qMediaDma::Kind::Audio));
 view.state=s;assert(view.physical()==0x15087000);
 uint32_t v32=0;uint64_t v64=0;
 for(size_t at=0;at<0x100000;at+=4){
  const bool snapshot=view.snapshot(at,v32);
  if(!snapshot&&!view.cb(at,4))assert(r32(nullptr,at,&v32)&&w32(nullptr,at,1));
 }
 assert(r64(nullptr,view.offset()+4092,&v64)&&w64(nullptr,view.offset()-8,0));
 unsigned writes=physicalWrites;assert(w32(nullptr,4096+s.cbBank*4,s.cbar^1));assert(physicalWrites==writes);
 ArmSmmu4KTablePages provider={nullptr,allocate,find,overlaps};ArmSmmu4KLiveVisibility visibility={nullptr,publish};
 qcom_iris_mmu_memory memory={nullptr,hostAlloc,hostFree};qcom_iris_mmu m{};
 ArmSmmu4KIo io={nullptr,0x100000,r32,r64,w32,w64,barrier};
 assert(!qcom_iris_mmu_prepare(&m,&memory,&provider,&visibility,48));
 assert(!qcom_iris_mmu_program(&m,&io,s.cbBank,s.asid,64));
 // More than the removed512MiB pool, without contiguous physical storage.
 uint32_t addresses[12]{};
 for(unsigned i=0;i<12;i++){
  qcom_iris_segment segment={0x940000000ULL+uint64_t(i)*(64u<<20),64u<<20};
  assert(!qcom_iris_mmu_map(&m,&segment,1,4096,&addresses[i]));
 }
 assert(m.iova.allocated==768u<<20);
 for(unsigned i=0;i<12;i++)assert(!qcom_iris_mmu_unmap(&m,addresses[i],64u<<20));
 assert(!m.iova.allocated&&!m.count);
 assert(!qcom_iris_mmu_disable(&m));qcom_iris_mmu_free(&m);
 for(void *p:pages)free(p);
 assert(physicalReads&&physicalWrites);
 puts("PASS dynamic VIDEO768MiB map/unmap, real Iris/ArmSmmu4KLive, one CB page only; immutable ID/GR1 snapshots, no GR0/SMR/S2CR MMIO; audio2MiB unchanged");
}
