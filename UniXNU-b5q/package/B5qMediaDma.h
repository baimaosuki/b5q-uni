/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#include <stdint.h>
namespace B5qMediaDma {
enum class Kind:uint32_t { Audio=1,Video=2 };
struct State {
    uint32_t version,kind,sid[2];
    uint64_t locate;
    uint32_t create,configure,attach[2],map,reserved;
    uint64_t poolBase,poolBytes,iova,tableBase,tableBytes,prepareStatus,retentionStatus;
    uint64_t smmuBase;
    uint32_t cbBank,cbPages,id0,id1,id2,cbar,cba2r,asid;
};
static_assert(sizeof(State)==144,"UEFI multimedia DMA wire record");
inline bool ready(uint32_t flag,const State &s,Kind kind) {
    const bool audio=kind==Kind::Audio;
    if(flag!=1||s.version!=2||s.kind!=uint32_t(kind)||s.reserved||s.locate||s.create||
       s.configure||s.attach[0]||s.attach[1]||s.map||s.prepareStatus||s.retentionStatus)return false;
    if(s.sid[0]!=(audio?0x00801001u:0x1940u)||s.sid[1]!=(audio?0x1061u:0x1947u))return false;
    if(!s.tableBase||(s.tableBase&4095)||s.tableBase>0x100000000ULL-s.tableBytes)return false;
    if(!audio)return !s.poolBase&&!s.poolBytes&&s.iova==0x40000000&&s.tableBytes==4096&&
        s.smmuBase==0x15000000&&!(s.id1>>31)&&s.cbPages==(1u<<(((s.id1>>28)&7)+1))&&
        (s.id1&255)&&(s.id1&255)<=s.cbPages&&s.cbBank<(s.id1&255)&&s.cbBank>=((s.id1>>16)&255)&&
        s.cbar==0x1f300&&s.cba2r==1&&s.asid<=65535;
    return s.poolBytes==0x200000&&s.iova==0xa0000000&&!(s.poolBase&0x1fffff)&&
        s.poolBase>=0x80000000&&s.poolBase<=0x100000000ULL-s.poolBytes&&s.tableBytes==0x20000&&
        (s.tableBase+s.tableBytes<=s.poolBase||s.tableBase>=s.poolBase+s.poolBytes);
}
}
