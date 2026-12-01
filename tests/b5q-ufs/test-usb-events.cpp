#include "B5qUsbHostEvent.h"
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <map>
#include <vector>
int main(){
 using namespace B5qUsbHostEvent;
 {Event e{};e.type=32;e.slot=2;
  for(unsigned cc:{1u,26u,27u}){e.completion=cc;assert(!hubTransferFailure(e));}
  for(unsigned cc:{4u,6u,22u}){e.completion=cc;assert(hubTransferFailure(e));}
  e.slot=1;assert(!hubTransferFailure(e));e.slot=2;e.type=33;assert(!hubTransferFailure(e));
 }

 std::map<uint64_t,uint64_t> ram;const uint64_t table=0x1000,ring=0x2000;
 ram[table]=ring;ram[table+8]=16;
 for(unsigned i=0;i<16;i++){
  ram[ring+16*i]=0x3000+16*i;
  ram[ring+16*i+8]=(uint64_t((2u<<24)|(1u<<16)|(32u<<10)|1u)<<32)|(uint64_t(i==0?6u:1u)<<24);
 }
 std::vector<unsigned> seen;
 auto read=[&](uint64_t pa,uint64_t &out){auto it=ram.find(pa);if(it==ram.end())return false;out=it->second;return true;};
 assert(latest(table,1,ring,16,read,[&](unsigned segment,unsigned index,Event e){
  assert(segment==0&&e.type==32&&e.slot==2&&e.endpoint==1);seen.push_back(index);
  assert(e.completion==(index==0?6u:1u));
 }));
 assert(seen.size()==16&&seen.front()==15&&seen.back()==0);
 unsigned calls=0;auto emit=[&](auto...){++calls;};
 assert(!latest(table+1,1,ring,16,read,emit)&&!calls);
 assert(!latest(table,65,ring,16,read,emit)&&!calls);
 assert(!latest(table,1,UINT64_MAX,16,read,emit)&&!calls);
 ram[table]=UINT64_MAX-63;assert(!latest(table,1,ring,16,read,emit)&&!calls);
 puts("PASS real event reader: all16indices, original FS STALL cc6, ring wrap, malformed DMA bounds, read-only callbacks");
}
