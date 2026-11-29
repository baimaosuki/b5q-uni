// SPDX-License-Identifier: BSD-2-Clause-Patent
// Native merged APFS geometry. Parsing this store never authorizes root reads
// or writable I/O: authenticated System and shared-container policy are separate.
#pragma once
#include "B5qRootFormat.h"
namespace B5qUnified {
using namespace B5qFormat;
constexpr uint64_t first=3406336, last=59654134, reserveLast=62275574;
constexpr uint64_t reserveBlocks=2621440, blocks=last-first+1;
constexpr uint64_t bytes=blocks*4096ULL;
// ShengUfs#10 + UniXNU#242: one checksummed SHNGROOT v3 prefix,
// then the RamBlock SHNGDATA header/bitmap and native APFS disk. The
// independent ESP journal needs no reserve inside this partition.
constexpr uint64_t pages=56245056, bitmapBlocks=(pages+32767)/32768;
constexpr uint64_t windowBlocks=1+bitmapBlocks+pages;
constexpr uint64_t storeFirst=last+1-windowBlocks;
constexpr uint64_t logicalBytes=pages*4096ULL;
static_assert(storeFirst-first==1025,"Upstream root prefix and 4 MiB guard");
static_assert(reserveLast-last==reserveBlocks,"Exactly ten GiB remains outside APFS");
static const uint8_t apfsType[16]={0xef,0x57,0x34,0x7c,0x00,0x00,0xaa,0x11,0xaa,0x11,0x00,0x30,0x65,0x43,0xec,0xac};
struct Store {uint64_t start=0,count=0;uint8_t disk[16]={},partition[16]={},container[16]={};bool valid=false;};
inline bool nonzero(const uint8_t *p,unsigned size){uint8_t n=0;while(size--)n|=*p++;return n!=0;}
inline bool named(const uint8_t *p,const char *name){
 unsigned i=0;for(;name[i];++i)if(i>=35||p[56+2*i]!=uint8_t(name[i])||p[57+2*i])return false;
 return !p[56+2*i]&&!p[57+2*i];
}
inline bool select(const uint8_t *h,const uint8_t *table,uint64_t capacity,Store &out,const char **why=nullptr){
 out={};Gpt g{};
 if(!header(h,capacity,g,why))return false;
 if(g.count>128||crc32(table,size_t(g.count)*g.stride)!=g.crc)return reject(why,"unified-table-shape-or-crc");
 unsigned found=0,index=0;
 for(unsigned i=0;i<g.count;++i){const uint8_t *p=table+size_t(i)*g.stride;if(!nonzero(p,16))continue;
  uint64_t lo=le64(p+32),hi=le64(p+40);
  if(lo>hi||lo<le64(h+40)||hi>le64(h+48))return reject(why,"unified-entry-range");
  if(named(p,"macosroot"))return reject(why,"unified-legacy-root-present");
  if(named(p,"userdata")){
   if(++found!=1||i!=35||lo!=first||hi!=last||!equal(p,apfsType,16)||!nonzero(p+16,16))return reject(why,"unified-target-identity");
   index=i;for(unsigned j=0;j<16;++j){out.disk[j]=h[56+j];out.partition[j]=p[16+j];}
  }else if(lo<=reserveLast&&first<=hi)return reject(why,"unified-store-or-reserve-overlap");
 }
 if(found!=1)return reject(why,"unified-target-absent");
 for(unsigned i=0;i<g.count;++i){const uint8_t *p=table+size_t(i)*g.stride;
  if(i!=index&&nonzero(p,16)&&equal(p+16,out.partition,16))return reject(why,"unified-target-guid-alias");
 }
 out.start=first;out.count=blocks;out.valid=true;if(why)*why="unified-geometry-only";return true;
}
inline bool container(const uint8_t *p,Store &out){
 if(!out.valid||!equal(p+32,"NXSB",4)||le32(p+36)!=4096||le64(p+40)!=pages||!nonzero(p+72,16))return false;
 uint64_t a=0,b=0;constexpr uint64_t mod=0xffffffffULL;
 for(unsigned at=8;at<4096;at+=4){a=(a+le32(p+at))%mod;b=(b+a)%mod;}
 const uint64_t c=(mod-(a+b)%mod)%mod,d=(mod-(a+c)%mod)%mod;
 if(le64(p)!=(c|(d<<32)))return false;
 for(unsigned i=0;i<16;++i)out.container[i]=p[72+i];return true;
}
inline bool address(const Store &s,uint64_t relative,uint64_t count,uint64_t &absolute){
 if(!s.valid||!count||relative>=s.count||count>s.count-relative)return false;
 absolute=s.start+relative;return absolute<=last&&count-1<=last-absolute;
}
}
