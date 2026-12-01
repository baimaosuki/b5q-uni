#!/usr/bin/env python3
"""Exercise the production Ethernet registration worker and startup gate."""
import re
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
source = (root / 'UniXNU-b5q/package/B5qEthernet.cpp').read_text()
worker = re.search(r'static void ethernetWorker\(.*?\n\}', source, re.S)[0]
gate = re.search(r'extern "C" void b5q_ethernet_start\(.*?\n\}', source, re.S)[0]
harness = r'''
#include <cassert>
#include <cstdint>
using OSReturn=int;using wait_result_t=int;using thread_t=void*;
constexpr int kOSReturnSuccess=0,kOSKextReturnStartStopError=1,KERN_SUCCESS=0;
static int loaded,post,status,logs,terminated,static_init,registered,retains,releases,detaches;
static int thread_calls,argument,thread_error,thread_releases;
static bool handle_ok,allocation_ok,parent_ok,init_ok,attach_ok,start_ok;
static int &b5q_ethernet_state=status;
struct IOService{static IOService*getResourceService(){static IOService p;return parent_ok?&p:nullptr;}};
struct B5qEthernet:IOService{bool init(void*){return init_ok;}bool attach(IOService*){return attach_ok;}
 bool start(IOService*){return start_ok;}void registerService(){++registered;}void retain(){++retains;}
 void release(){++releases;}void detach(IOService*){++detaches;}};
static B5qEthernet object; static B5qEthernet *gController;
static B5qEthernet*allocate(){return allocation_ok?&object:nullptr;}
#define OSTypeAlloc(T) allocate()
#define OSSafeReleaseNULL(p) do{if(p)(p)->release();p=nullptr;}while(0)
static int OSKextLoadKextWithIdentifier(const char*){return loaded;}
struct OSMetaClass{static void*preModLoad(const char*){return handle_ok?(void*)1:nullptr;}
 static int postModLoad(void*){return post;}};
static void b5q_ethernet_static_init(){++static_init;}
static struct{const char*name;}g_kernel_kmod_info={"test"};
static void IOLog(const char*,...){++logs;}
static void thread_terminate(void*){++terminated;}
static void*current_thread(){return nullptr;}
static bool PE_parse_boot_argn(const char*,unsigned*out,unsigned){if(argument<0)return false;*out=argument;return true;}
static int kernel_thread_start(void(*)(void*,int),void*,thread_t*out){++thread_calls;*out=(void*)1;return thread_error;}
static void thread_deallocate(thread_t){++thread_releases;}
WORKER
GATE
int main(){
 for(int test=0;test<9;++test){loaded=post=0;handle_ok=allocation_ok=parent_ok=init_ok=attach_ok=start_ok=true;
  logs=terminated=static_init=registered=retains=releases=detaches=0;
  if(test==1)loaded=-5;if(test==2)handle_ok=false;if(test==3)post=-1;
  if(test==4)allocation_ok=false;if(test==5)init_ok=false;if(test==6)parent_ok=false;
  if(test==7)attach_ok=false;if(test==8)start_ok=false;
  ethernetWorker(nullptr,0);int expected[]={1,-1,-2,-3,-4,-4,-4,-5,-6};
  assert(status==expected[test]&&logs==1&&terminated==1);
  assert(registered==(test==0)&&retains==(test==0));
  assert(detaches==(test==8));
 }
 loaded=kOSKextReturnStartStopError;handle_ok=allocation_ok=parent_ok=init_ok=attach_ok=start_ok=true;
 ethernetWorker(nullptr,0);assert(status==1);
 for(argument=-1;argument<=0;++argument)b5q_ethernet_start();assert(thread_calls==0);
 argument=1;b5q_ethernet_start();b5q_ethernet_start();assert(thread_calls==1&&thread_releases==1);
}
'''.replace('WORKER', worker).replace('GATE', gate)
with tempfile.TemporaryDirectory(prefix='b5q-ethernet-test-') as temp:
    temp = Path(temp)
    (temp / 'test.cpp').write_text(harness)
    subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    '-Wno-misleading-indentation', '-fsanitize=address,undefined',
                    str(temp / 'test.cpp'), '-o', str(temp / 'test')], check=True)
    subprocess.run([str(temp / 'test')], check=True)
print('PASS production Ethernet worker: success, load/pre/post/init/attach/start failures, cleanup and opt-in-once startup')

# Run the generated Wi-Fi RX callback: BPF must see the Ethernet header
# before ifnet_input receives the payload, including chained ARP replies.
import sys
sys.path.insert(0, str(root/'UniXNU-b5q/scripts'))
from b5q_wifi import prepare
with tempfile.TemporaryDirectory(prefix='b5q-wifi-bpf-') as temp:
    temp=Path(temp);generated=prepare(root/'sources/UniXNU-sheng',temp/'generated').read_text()
    rx=re.search(r'void on_rx_packet\(.*?\n\}',generated,re.S)[0]
    h=r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <vector>
#define SHENG_WIFI_ETHERNET 1
struct M {std::vector<uint8_t> data;size_t start=0,len=0,total=0;void *iface=nullptr,*header=nullptr;M *next=nullptr,*packet=nullptr;};
using mbuf_t=M*;using nw_packet_reader=int(*)(void*,size_t,void*,size_t);
void *gIf=(void*)1;void *sheng_ethernet_ifnet(){return gIf;}void log_ifnet_bind(const char*){}
M *gRxHead=nullptr,*gRxTail=nullptr;
unsigned gRxNoBuffer=0,gRxAllocRetries=0,gRxLongest=0,gRxChains=0,gRxPendingPackets=0,gRxPendingBytes=0;
bool gRxProfile=false,chain=false,allocationFail=false,readerFail=false;
unsigned taps=0,frees=0,allocations=0;std::vector<uint8_t> frame;
struct{uint64_t alloc=0,copy=0;}gRxTime;
uint64_t rx_now(){return 0;}
M *allocate_rx(size_t n){if(allocationFail)return nullptr;auto *m=new M;m->data.resize(chain?24:n);allocations++;if(chain){m->next=new M;m->next->data.resize(n);allocations++;}return m;}
M *mbuf_next(M *m){return m->next;}size_t mbuf_maxlen(M *m){return m->data.size();}size_t mbuf_leadingspace(M*){return 0;}
void *mbuf_datastart(M *m){return m->data.data();}void *mbuf_data(M *m){return m->data.data()+m->start;}
void mbuf_setdata(M *m,void *p,size_t n){m->start=static_cast<uint8_t*>(p)-m->data.data();m->len=n;}
void mbuf_setlen(M *m,size_t n){m->len=n;}size_t mbuf_len(M *m){return m->len;}
void mbuf_freem(M *m){while(m){auto *n=m->next;delete m;m=n;frees++;}}
void note_frame(const uint8_t*,size_t,bool){}void note_order(const uint8_t*,size_t){}
void mbuf_pkthdr_setlen(M *m,size_t n){m->total=n;}void mbuf_pkthdr_setrcvif(M *m,void *p){m->iface=p;}
constexpr unsigned DLT_EN10MB=1;
void bpf_tap_in(void *iface,unsigned dlt,M *m,void *header,size_t extra){
 assert(iface==gIf&&dlt==DLT_EN10MB&&!header&&!extra&&m->total==frame.size()&&m->iface==gIf&&!m->header);
 std::vector<uint8_t> seen;for(auto *n=m;n;n=n->next){auto *b=static_cast<uint8_t*>(mbuf_data(n));seen.insert(seen.end(),b,b+n->len);}
 assert(seen==frame);taps++;
}
void mbuf_pkthdr_setheader(M *m,void *p){assert(taps);m->header=p;}
void mbuf_adj(M *m,unsigned n){assert(m->len>=n&&m->header==mbuf_data(m));m->start+=n;m->len-=n;m->total-=n;}
void mbuf_setnextpkt(M *m,M *p){m->packet=p;}
void flush_rx(){while(gRxHead){auto *m=gRxHead;gRxHead=m->packet;assert(m->total==frame.size()-14);mbuf_freem(m);}gRxTail=nullptr;gRxPendingPackets=gRxPendingBytes=0;}
int reader(void*,size_t offset,void *out,size_t n){if(readerFail)return 5;memcpy(out,frame.data()+offset,n);return 0;}
RX
int main(){
 frame.resize(42);frame[12]=8;frame[13]=6;frame[20]=0;frame[21]=2;
 for(bool chained:{false,true}){chain=chained;const auto before=taps;on_rx_packet(nullptr,frame.size(),reader);assert(taps==before+1&&gRxPendingPackets==1);flush_rx();}
 const auto before=taps;readerFail=true;on_rx_packet(nullptr,frame.size(),reader);assert(taps==before&&!gRxPendingPackets);readerFail=false;
 allocationFail=true;on_rx_packet(nullptr,frame.size(),reader);assert(taps==before&&!gRxPendingPackets);allocationFail=false;
 on_rx_packet(nullptr,13,reader);assert(taps==before);gIf=nullptr;on_rx_packet(nullptr,frame.size(),reader);assert(taps==before&&allocations==frees);
}
'''.replace('RX',rx)
    (temp/'rx.cpp').write_text(h)
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(temp/'rx.cpp'),'-o',str(temp/'rx')],check=True)
    subprocess.run([str(temp/'rx')],check=True)
print('PASS generated Wi-Fi RX BPF: complete/chained ARP replies tap once before header removal; malformed/read/allocation/offline failures do not tap or leak')
