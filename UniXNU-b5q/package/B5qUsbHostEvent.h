// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace B5qUsbHostEvent {

struct Event {
    uint64_t parameter;
    uint32_t status, control;
    unsigned completion, type, slot, endpoint, cycle;
};
// pending/latest each visit at most16 cells. Keep the previous and current
// windows per interrupter: overlapping rescans deduplicate, while an event
// cell reused two cycle wraps later is new after leaving the scanned window.
struct CommandSeen {
    struct Key {
        uint64_t table,parameter;
        uint32_t status,control;
        unsigned segment,index;
        bool operator==(const Key &b) const {
            return table==b.table&&parameter==b.parameter&&status==b.status&&
                control==b.control&&segment==b.segment&&index==b.index;
        }
    };
    struct Ring {Key previous[32]{},current[32]{};unsigned count=0,now=0;} rings[3];
    void clear(){for(auto &ring:rings)ring.count=ring.now=0;}
    void begin(unsigned source){if(source<3)rings[source].now=0;}
    bool remember(unsigned source,uint64_t table,unsigned segment,unsigned index,const Event &e){
        if(source>=3)return false;
        auto &ring=rings[source];const Key key{table,e.parameter,e.status,e.control,segment,index};
        for(unsigned i=0;i<ring.now;i++)if(ring.current[i]==key)return false;
        if(ring.now>=32)return false;
        ring.current[ring.now++]=key;
        for(unsigned i=0;i<ring.count;i++)if(ring.previous[i]==key)return false;
        return true;
    }
    void end(unsigned source){if(source<3){auto &ring=rings[source];ring.count=ring.now;for(unsigned i=0;i<ring.count;i++)ring.previous[i]=ring.current[i];}}
};
// xHCI 4.6.9: Stop Endpoint may normally retire a transfer with Stopped
// or Stopped - Length Invalid. Keep genuine downstream failures visible.
inline bool hubTransferFailure(const Event &event){
 return event.type==32u&&event.slot>=2u&&event.completion!=1u&&event.completion!=13u&&event.completion!=26u&&event.completion!=27u;
}


struct Interrupter {uint32_t iman,erstsz;uint64_t erst,erdp;};

struct Failure {
    uint64_t trbs[3][2]{},context=0,slot[2]{},ep0[3]{};
    uint64_t hubContext=0,hubSlot[2]{};
    unsigned trbMask=0,ttHub=0;bool contextRead=false,hubRead=false;
};
template<class Read>
Failure failure(const Event &event,uint64_t dcbaa,unsigned stride,Read read){
    Failure out;
    if(event.type!=32u||event.slot<2u||event.completion==1u)return out;
    // ED means parameter is an opaque Event Data cookie, never a DMA address.
    if(!(event.control&4u)&&event.parameter>=32u&&!(event.parameter&15u)&&event.parameter<=UINT64_MAX-8u){
        for(unsigned i=0;i<3;i++){
            const uint64_t pa=event.parameter-32u+16u*i;
            if(read(pa,out.trbs[i][0])&&read(pa+8u,out.trbs[i][1]))out.trbMask|=1u<<i;
        }
    }
    if(!dcbaa||(dcbaa&63u)||(stride!=32u&&stride!=64u)||event.slot>255u||
       dcbaa>UINT64_MAX-uint64_t(event.slot)*8u)return out;
    if(!read(dcbaa+uint64_t(event.slot)*8u,out.context)||!out.context||(out.context&63u)||
       out.context>UINT64_MAX-stride-24u)return out;
    out.contextRead=read(out.context,out.slot[0])&&read(out.context+8u,out.slot[1])&&
        read(out.context+stride,out.ep0[0])&&read(out.context+stride+8u,out.ep0[1])&&read(out.context+stride+16u,out.ep0[2]);
    if(out.contextRead){
        out.ttHub=uint32_t(out.slot[1])&255u; // Output Slot Context DWORD2
        if(out.ttHub&&out.ttHub!=event.slot&&dcbaa<=UINT64_MAX-uint64_t(out.ttHub)*8u&&
           read(dcbaa+uint64_t(out.ttHub)*8u,out.hubContext)&&out.hubContext&&
           !(out.hubContext&63u)&&out.hubContext<=UINT64_MAX-16u)
            out.hubRead=read(out.hubContext,out.hubSlot[0])&&read(out.hubContext+8u,out.hubSlot[1]);
    }
    return out;
}

// Inspect the queued events before Apple's thread callback can tear down a
// failed slot. ERDP names the next event; its predecessor gives the expected
// cycle except at ring wrap. No dequeue, status or endpoint write is made.
template<class Read,class Emit>
bool pending(uint64_t table,unsigned tableEntries,uint64_t erdp,unsigned limit,Read read,Emit emit){
    if(!table||(table&63u)||!tableEntries||tableEntries>64u||!limit)return false;
    const uint64_t pointer=erdp&~15ULL;
    for(unsigned segment=0;segment<tableEntries;segment++){
        if(table>UINT64_MAX-uint64_t(segment)*16u-16u)return false;
        uint64_t base=0,size=0;
        if(!read(table+16u*segment,base)||!read(table+16u*segment+8u,size))return false;
        const unsigned entries=uint32_t(size)&65535u;base&=~63ULL;
        if(!base||entries<16u||entries>65536u||base>UINT64_MAX-uint64_t(entries)*16u||
           pointer<base||pointer>=base+uint64_t(entries)*16u)continue;
        const unsigned index=unsigned((pointer-base)/16u),previous=(index+entries-1u)%entries;
        uint64_t prior=0;if(!read(base+uint64_t(previous)*16u+8u,prior))return false;
        unsigned cycle=unsigned(prior>>32)&1u;if(index==0)cycle^=1u;
        const unsigned count=limit<entries?limit:entries;
        for(unsigned i=0;i<count&&index+i<entries;i++){
            const uint64_t pa=base+uint64_t(index+i)*16u;uint64_t parameter=0,words=0;
            if(!read(pa,parameter)||!read(pa+8u,words))return false;
            const uint32_t status=uint32_t(words),control=uint32_t(words>>32);
            if((control&1u)!=cycle||!((control>>10)&63u))break;
            emit(segment,index+i,Event{parameter,status,control,status>>24,(control>>10)&63u,
                (control>>24)&255u,(control>>16)&31u,control&1u});
        }
        return true;
    }
    return false;
}
template<class Read32>
bool interrupter(unsigned runtime,unsigned index,unsigned windowBytes,Read32 read,Interrupter &out){
    if(index>2u||(runtime&31u)||windowBytes<0x40u+index*0x20u||
       runtime>windowBytes-(0x40u+index*0x20u))return false;
    const unsigned base=runtime+0x20u+index*0x20u;
    out={read(base),read(base+8)&65535u,
         uint64_t(read(base+0x10))|(uint64_t(read(base+0x14))<<32),
         uint64_t(read(base+0x18))|(uint64_t(read(base+0x1c))<<32)};
    return true;
}

// Command Completion points back to the submitted Address/Configure command.
// Read only its validated Input Context; never use a fixed previous-boot PA.
struct InputContext {uint64_t command=0,address=0,control[2]{},slot[2]{},ep0[2]{};unsigned type=0;uint32_t commandControl=0;};
template<class Read>bool inputContext(uint64_t command,unsigned stride,unsigned slot,Read read,InputContext &out){
 out={};if(!command||(command&15u)||command>UINT64_MAX-16u||(stride!=32&&stride!=64)||slot<2||slot>255)return false;
 uint64_t address=0,word=0;if(!read(command,address)||!read(command+8,word))return false;
 const unsigned type=unsigned(word>>42)&63u;
 if((type!=11&&type!=12&&type!=13)||unsigned(word>>56)!=slot||!address||(address&63u)||address>UINT64_MAX-2u*stride-16u)return false;
 out.command=command;out.address=address;out.type=type;out.commandControl=uint32_t(word>>32);
 return read(address,out.control[0])&&read(address+8,out.control[1])&&
  read(address+stride,out.slot[0])&&read(address+stride+8,out.slot[1])&&
  read(address+2u*stride,out.ep0[0])&&read(address+2u*stride+8,out.ep0[1]);
}
// xHCI Slot Context, Samsung xhci.h: DEV_MTT bit25, HUB bit26,
// Context Entries bits31:27, TT Think Time DWORD2 bits17:16.
struct SlotFields {
 unsigned entries,speed,ttHub,ttPort,thinkTime,address,state;bool hub,mtt;
 explicit SlotFields(const uint64_t (&words)[2]):
  entries((uint32_t(words[0])>>27)&31u),speed((uint32_t(words[0])>>20)&15u),
  ttHub(uint32_t(words[1])&255u),ttPort((uint32_t(words[1])>>8)&255u),
  thinkTime((uint32_t(words[1])>>16)&3u),address(uint32_t(words[1]>>32)&255u),
  state((uint32_t(words[1]>>32)>>27)&31u),hub(uint32_t(words[0])&(1u<<26)),mtt(uint32_t(words[0])&(1u<<25)){}
};
// Snapshot all stages around a failing Control TD, including a Setup-stage
// STALL. Cookies never become DMA pointers. A link/noncontiguous stage is
// reported by its raw type and mask, never followed speculatively.
struct ControlTd {uint64_t setup=0,trbs[3][2]{};unsigned mask=0;};
template<class Read>bool controlTd(const Event &e,Read read,ControlTd &out){
 out={};if(e.type!=32||e.endpoint!=1||(e.control&4u)||!e.parameter||(e.parameter&15u))return false;
 for(unsigned back=0;back<3;back++){
  if(e.parameter<uint64_t(back)*16u)continue;
  const uint64_t pa=e.parameter-uint64_t(back)*16u;
  if(pa>UINT64_MAX-48u)continue;
  uint64_t lo=0,hi=0;
  if(!read(pa,lo)||!read(pa+8,hi)||((hi>>42)&63u)!=2u||!(hi&(1ull<<38)))continue;
  out.setup=pa;
  for(unsigned i=0;i<3;i++)if(read(pa+16u*i,out.trbs[i][0])&&read(pa+16u*i+8,out.trbs[i][1]))out.mask|=1u<<i;
  return true;
 }
 return false;
}
struct Command {uint64_t address=0,parameter=0;uint32_t status=0,control=0;unsigned type=0;};
template<class Read>bool command(const Event &e,Read read,Command &out){
 out={};if(e.type!=33||e.slot!=2||!e.parameter||(e.parameter&15u)||e.parameter>UINT64_MAX-16u)return false;
 uint64_t hi=0;if(!read(e.parameter,out.parameter)||!read(e.parameter+8,hi))return false;
 out.address=e.parameter;out.status=uint32_t(hi);out.control=uint32_t(hi>>32);out.type=(out.control>>10)&63u;
 return out.type>=9&&out.type<=23;
}
struct Descriptor8 {uint64_t address=0,value=0,setup=0;};
struct HubRequest {uint64_t setup=0,request=0;unsigned port=0;uint32_t status=0;bool statusRead=false;};
template<class Read>bool hubRequest(const Event &e,Read read,HubRequest &out){
 out={};
 if(e.type!=32||e.slot!=1||e.endpoint!=1||(e.control&4u)||!e.parameter||(e.parameter&15u))return false;
 for(unsigned back=0;back<3;back++){
  if(e.parameter<uint64_t(back)*16u)continue;
  const uint64_t pa=e.parameter-uint64_t(back)*16u;if(pa>UINT64_MAX-32u)continue;
  uint64_t request=0,control=0;
  if(!read(pa,request)||!read(pa+8,control)||((control>>42)&63u)!=2u||!(control&(1ull<<38)))continue;
  const unsigned code=unsigned(request)&65535u,port=unsigned(request>>32)&65535u;
  if((code!=0x00a3u&&code!=0x0323u&&code!=0x0123u)||!port||port>255)continue;
  out.setup=pa;out.request=request;out.port=port;
  if(code==0x00a3u&&e.completion==1u&&(request>>48)==4u){
   uint64_t data=0,word=0,value=0;
   if(read(pa+16,data)&&read(pa+24,word)&&((word>>42)&63u)==3u&&(uint32_t(word)&0x1ffffu)==4u&&
      data&&!(data&7u)&&data<=UINT64_MAX-8u&&read(data,value)){out.status=uint32_t(value);out.statusRead=true;}
  }
  return true;
 }
 return false;
}
template<class Read,class Emit>void dequeueTrbs(uint64_t pointer,Read read,Emit emit){
 const uint64_t base=pointer&~15ull;if(!base||base>UINT64_MAX-64u)return;
 for(unsigned i=0;i<4;i++){
  uint64_t lo=0,hi=0;const bool ok=read(base+16u*i,lo)&&read(base+16u*i+8u,hi);
  emit(i,base+16u*i,ok,lo,hi);
 }
}
template<class Read>bool descriptor8(const Event &e,Read read,Descriptor8 &out){
 out={};if(e.type!=32||e.slot<2||e.endpoint!=1||!e.parameter||(e.parameter&15u))return false;
 for(unsigned back=0;back<3;back++){
  if(e.parameter<uint64_t(back)*16u)continue;
  const uint64_t setup=e.parameter-uint64_t(back)*16u;if(setup>UINT64_MAX-32u)continue;
  uint64_t request=0,control=0,data=0,word=0;
  if(!read(setup,request)||!read(setup+8,control)||((control>>42)&63u)!=2||!(control&(1ull<<38)))continue;
  // GET_DESCRIPTOR(Device), eight bytes, device-to-host only.
  if((request&0xffffffffull)!=0x01000680ull||(request>>48)!=8)continue;
  if(!read(setup+16,data)||!read(setup+24,word)||((word>>42)&63u)!=3||
    (uint32_t(word)&0x1ffffu)!=8||!data||(data&7u)||data>UINT64_MAX-8)return false;
  out.address=data;out.setup=setup;return read(data,out.value);
 }
 return false;
}
struct TransferBases {
    uint64_t values[2]{};unsigned count=0;
    void observe(const Event &event){
        if(event.type!=32u||event.completion==1u)return;
        const uint64_t base=event.parameter&~0xffULL;
        if(!base)return;
        for(unsigned i=0;i<count;i++)if(values[i]==base)return;
        if(count<2)values[count++]=base;
    }
};
template<class Read,class Emit>
bool transfer(uint64_t base,Read read,Emit emit){
    if(!base||(base&255u)||base>UINT64_MAX-0x60u)return false;
    for(unsigned i=0;i<6;i++){
        uint64_t lo=0,hi=0;
        if(!read(base+16u*i,lo)||!read(base+16u*i+8u,hi))return false;
        emit(i,lo,hi);
    }
    return true;
}
struct Endpoint {uint64_t address=0,words[2]{};};
template<class Read>
bool endpoint(uint64_t dcbaa,unsigned stride,unsigned slot,unsigned dci,Read read,Endpoint &out){
    if(!dcbaa||(dcbaa&63u)||(stride!=32&&stride!=64)||!slot||slot>255||!dci||dci>31||dcbaa>UINT64_MAX-uint64_t(slot)*8u)return false;
    uint64_t context=0;
    if(!read(dcbaa+uint64_t(slot)*8,context)||!context||(context&63u)||context>UINT64_MAX-uint64_t(dci)*stride-16u)return false;
    out.address=context+uint64_t(dci)*stride;
    return read(out.address,out.words[0])&&read(out.address+8,out.words[1]);
}
template<class Read>
bool hubPortStatus(const Event &e,Read read,unsigned &port,uint32_t &status){
    // A successfully completed EP0 Status Stage identifies its preceding
    // Data and Setup TRBs. Never read a buffer from a pending/failed transfer.
    if(e.type!=32||e.completion!=1||e.slot!=1||e.endpoint!=1||(e.parameter&15u)||e.parameter<32||e.parameter>UINT64_MAX-8)return false;
    uint64_t ctl=0,data=0,dc=0,setup=0,sc=0;
    if(!read(e.parameter+8,ctl)||((ctl>>42)&63u)!=4u||
       !read(e.parameter-16,data)||!read(e.parameter-8,dc)||((dc>>42)&63u)!=3u||(uint32_t(dc)&0x1ffffu)!=4u||
       !read(e.parameter-32,setup)||!read(e.parameter-24,sc)||((sc>>42)&63u)!=2u||
       (setup&0xffffu)!=0x00a3u||(setup>>48)!=4u||!data||data>UINT64_MAX-8)return false;
    port=unsigned(setup>>32)&65535u;if(!port||port>255)return false;
    uint64_t value=0;if(!read(data,value))return false;status=uint32_t(value);return true;
}
struct Slot1 {uint64_t address=0,slot[2]{},ep0[2]{};};
template<class Read>
bool slot1(uint64_t dcbaa,unsigned stride,Read read,Slot1 &out){
    if(!dcbaa||(dcbaa&63u)||dcbaa>UINT64_MAX-16u||(stride!=32&&stride!=64))return false;
    if(!read(dcbaa+8,out.address)||!out.address||(out.address&63u)||
       out.address>UINT64_MAX-stride-16u)return false;
    return read(out.address,out.slot[0])&&read(out.address+8,out.slot[1])&&
           read(out.address+stride,out.ep0[0])&&read(out.address+stride+8,out.ep0[1]);
}

// Locate ERDP in one of the bounded ERST segments and visit the most recent
// entries preceding it. Read is the loader-qualified physical RAM reader.
template <class Read, class Emit>
bool latest(uint64_t table, unsigned tableEntries, uint64_t erdp,
            unsigned limit, Read read, Emit emit)
{
    constexpr unsigned maxTableEntries = 64;
    if (!table || (table & 63) || !tableEntries ||
        tableEntries > maxTableEntries || !limit) return false;
    const uint64_t pointer = erdp & ~15ULL;
    for (unsigned segment = 0; segment < tableEntries; ++segment) {
        if (table > UINT64_MAX - uint64_t(segment) * 16 - 16) return false;
        const uint64_t descriptor = table + uint64_t(segment) * 16;
        uint64_t baseWord = 0, sizeWord = 0;
        if (!read(descriptor, baseWord) || !read(descriptor + 8, sizeWord)) return false;
        const uint64_t base = baseWord & ~63ULL;
        const unsigned entries = uint32_t(sizeWord) & 0xffffu;
        if (!base || entries < 16 || entries > 65536) continue;
        const uint64_t bytes = uint64_t(entries) * 16;
        if (base > UINT64_MAX - bytes || pointer < base || pointer >= base + bytes ||
            ((pointer - base) & 15)) continue;
        const unsigned current = unsigned((pointer - base) / 16);
        const unsigned count = limit < entries ? limit : entries;
        for (unsigned back = 1; back <= count; ++back) {
            const unsigned index = (current + entries - back) % entries;
            uint64_t parameter = 0, words = 0;
            if (!read(base + uint64_t(index) * 16, parameter) ||
                !read(base + uint64_t(index) * 16 + 8, words)) return false;
            const uint32_t status = uint32_t(words), control = uint32_t(words >> 32);
            emit(segment,index,Event{parameter,status,control,status >> 24,
                (control >> 10) & 63u,(control >> 24) & 255u,
                (control >> 16) & 31u,control & 1u});
        }
        return true;
    }
    return false;
}

} // namespace B5qUsbHostEvent
