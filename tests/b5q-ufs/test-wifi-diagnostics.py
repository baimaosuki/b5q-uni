#!/usr/bin/env python3
"""Exercise the selected real stall monitor without unbuilt diagnostic imports."""
from pathlib import Path
import subprocess,tempfile,sys
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
from b5q_wifi import prepare
with tempfile.TemporaryDirectory(prefix='b5q-wifi-diag-')as td:
    td=Path(td);source=prepare(R/'sources/UniXNU-sheng',td).read_text()
    assert 'boot_cpu_kick'not in source and 'boot_kthread_report'not in source
    at=source.index('void check_input()');end=source.index('\n}\n',at)+2
    code=r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <cstdarg>
#include <string>
struct ifnet_stats_param {uint64_t packets_in,errors_in,dropped;};
int gIf;const char *ifnet_name(int){return "en";}unsigned ifnet_unit(int){return 1;}
unsigned short ifnet_flags(int){return 0x8863;}unsigned ifnet_eflags(int){return 0x40;}
unsigned ifnet_capabilities_enabled(int){return 0x10;}uint32_t gRxFrames;uint64_t received;unsigned logs;
struct {unsigned count,kicks,cleared,longest;bool kicked;}gStall;
void ifnet_stat(int,ifnet_stats_param *s){s->packets_in=received;}
void log(int,const char *format,...){char line[256];va_list a;va_start(a,format);vsnprintf(line,sizeof(line),format,a);va_end(a);assert(*line);++logs;}
FUNCTION
int main(){
 for(unsigned i=0;i<10;++i)check_input();assert(!gStall.count&&!logs);
 for(unsigned i=0;i<10;++i){++gRxFrames;check_input();}
 assert(gStall.count==1&&gStall.longest==10&&!gStall.kicks&&!gStall.kicked&&logs==3);
 ++received;check_input();assert(logs==4&&!gStall.cleared);
 ++gRxFrames;check_input();assert(gStall.count==2&&logs==5);
 puts("PASS production Wi-Fi monitor: idle is not stall,stalls counted/bounded,recovery retained,no fabricated CPU kicks or unresolved diagnostics");
}
'''.replace('FUNCTION',source[at:end]);(td/'test.cpp').write_text(code)
    subprocess.run(['c++','-std=c++17','-O1','-g','-Wall','-Wextra','-Werror','-Wno-misleading-indentation',
        '-fsanitize=address,undefined',str(td/'test.cpp'),'-o',str(td/'test')],check=True)
    subprocess.run([str(td/'test')],check=True)

from b5q_wifi import select_shared
shared=R/'sources/UniXNU-sheng/drivers/Ath12kWifi'
def function(text,name):
 a=text.index(name);b=text.index('{',a);depth=0
 for i in range(b,len(text)):
  depth+=(text[i]=='{')-(text[i]=='}')
  if not depth:return text[a:i+1]
with tempfile.TemporaryDirectory(prefix='b5q-wifi-rssi-') as td:
 t=Path(td);text=select_shared(shared/'src/nw_mainline.c',t).read_text()
 signal=function(text,'void nw_mainline_signal_update(')
 fixture=r'''
#include <cassert>
#include <cstring>
#include <cstdio>
using u8=unsigned char;constexpr int NW_STA_UP=6;
struct {int state=NW_STA_UP;u8 bssid[6]={1,2,3,4,5,6};int signal_dbm=-45;}status;
int boundary_lock,depth;
void lx_shared_spin_lock(int*){depth++;}void lx_shared_spin_unlock(int*){depth--;}
bool ether_addr_equal(const u8 *a,const u8 *b){return !memcmp(a,b,6);}
SIGNAL
int main(){for(int i=0;i<10000;i++)nw_mainline_signal_update(status.bssid,-30-i%60);assert(status.signal_dbm==-69&&!depth);
 u8 other[6]{};nw_mainline_signal_update(other,-20);assert(status.signal_dbm==-69);
 nw_mainline_signal_update(status.bssid,0);assert(status.signal_dbm==-69);
 puts("PASS production signal update: 10000 RSSI changes update cache without link events,foreign/invalid values ignored");}
'''.replace('SIGNAL',signal)
 (t/'test.cpp').write_text(fixture);subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror',t/'test.cpp','-o',t/'test'],check=True);subprocess.run([t/'test'],check=True)

# Execute the exact generated ath11k regulatory callback. A waiting scan
# preserves its pending parameter list and yields; the next worker turn can
# process firmware completion before retrying channel programming.
reg=(R/'artifacts/b5q-power-media-work/ath11k/ath11k/reg.c').read_text()
callback=function(reg,'void ath11k_regd_update_chan_list_work(')
fixture=r'''
#include <cassert>
#include <cstdio>
#include <cstdint>
struct scan_chan_list_params;
struct list_head{scan_chan_list_params *first=nullptr;};
struct scan_chan_list_params{list_head list;scan_chan_list_params *next=nullptr;};
struct work_struct{};struct delayed_work{work_struct work;};
struct base{int workqueue;};
struct ath11k{delayed_work channel_update_work;unsigned long b5q_channel_deadline=0;unsigned state_11d=0;struct{unsigned state=0;}scan;base *ab;int data_lock;list_head channel_update_queue;};
#define container_of(p,t,m) reinterpret_cast<t*>(p)
#define to_delayed_work(p) reinterpret_cast<delayed_work*>(p)
constexpr unsigned ATH11K_11D_IDLE=0,ATH11K_11D_RUNNING=2,ATH11K_SCAN_STARTING=1,ATH11K_SCAN_RUNNING=2,ATH11K_SCAN_TIMEOUT_HZ=20000;
unsigned long jiffies;unsigned scheduled,sent,freed;list_head *local;
bool time_before(unsigned long a,unsigned long b){return long(a-b)<0;}
unsigned msecs_to_jiffies(unsigned n){return n;}
void queue_delayed_work(int,delayed_work*,unsigned ms){assert(ms==10);scheduled++;}
void spin_lock_bh(int*){}void spin_unlock_bh(int*){}
void INIT_LIST_HEAD(list_head *h){local=h;h->first=nullptr;}
void list_splice_tail_init(list_head *from,list_head *to){to->first=from->first;from->first=nullptr;}
#define list_first_entry_or_null(h,t,m) ((h)->first)
void list_del(list_head*){local->first=local->first->next;}
void kfree(void*){freed++;}
void ath11k_wmi_send_scan_chan_list_cmd(ath11k*,scan_chan_list_params*){sent++;}
CALLBACK
int main(){base b;ath11k ar{};ar.ab=&b;scan_chan_list_params p,q;p.next=&q;ar.channel_update_queue.first=&p;
 ar.state_11d=ATH11K_11D_RUNNING;jiffies=1;
 ath11k_regd_update_chan_list_work(&ar.channel_update_work.work);assert(scheduled==1&&!sent&&!freed&&ar.channel_update_queue.first==&p);
 jiffies=11;ar.state_11d=ATH11K_11D_IDLE;
 ath11k_regd_update_chan_list_work(&ar.channel_update_work.work);assert(sent==2&&freed==2&&!ar.channel_update_queue.first&&!ar.b5q_channel_deadline);
 ar.channel_update_queue.first=&q;ar.scan.state=ATH11K_SCAN_RUNNING;jiffies=20;
 ath11k_regd_update_chan_list_work(&ar.channel_update_work.work);assert(sent==2&&scheduled==2);
 jiffies=20020;ath11k_regd_update_chan_list_work(&ar.channel_update_work.work);assert(sent==3&&freed==3&&!ar.channel_update_queue.first);
 puts("PASS production regulatory callback: nonblocking defer,pending command preservation,completion then retry,bounded original timeout");}
'''.replace('CALLBACK',callback)
with tempfile.TemporaryDirectory(prefix='b5q-wifi-regulatory-') as td:
 t=Path(td);(t/'test.cpp').write_text(fixture);subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror',t/'test.cpp','-o',t/'test'],check=True);subprocess.run([t/'test'],check=True)

# Exercise the board's metadata readers on cfg80211's actual channel list
# and peer rate fields, including world regulatory fallback without guesses.
board=(R/'UniXNU-b5q/package/B5qAth11k.c').read_text()
channel=function(board,'unsigned b5q_wifi_channel(')
radio=function(board,'unsigned b5q_wifi_radio_info(')
fixture=r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
constexpr unsigned NUM_NL80211_BANDS=3,RATE_INFO_FLAGS_HE_MCS=4,RATE_INFO_FLAGS_VHT_MCS=2,RATE_INFO_FLAGS_MCS=1;
constexpr unsigned RATE_INFO_BW_160=3,RATE_INFO_BW_80=2,RATE_INFO_BW_40=1;
struct ieee80211_channel{uint32_t center_freq,flags;};
struct ieee80211_supported_band{unsigned n_channels;ieee80211_channel *channels;};
struct ieee80211_regdomain{char alpha2[2];};
struct wiphy{ieee80211_supported_band *bands[3];ieee80211_regdomain *regd;};
struct rate_info{unsigned flags,bw;};struct ath11k{int data_lock;};
struct ieee80211_hw{struct wiphy *wiphy;ath11k *priv;};struct ieee80211_sta{};
struct ath11k_sta{rate_info txrate;};
struct nw_wifi_status{unsigned freq_mhz=5180;uint8_t bssid[6]{};};
ieee80211_hw *hardware;ath11k_sta peer;ieee80211_sta station;bool haveStation=true;int locks;
void nw_wifi_status_get(nw_wifi_status *s){*s=nw_wifi_status{};}
void rcu_read_lock(){locks++;}void rcu_read_unlock(){locks--;}
#define rcu_dereference(v) (v)
void spin_lock_bh(int*){locks++;}void spin_unlock_bh(int*){locks--;}
ieee80211_sta *ieee80211_find_sta_by_ifaddr(ieee80211_hw*,const uint8_t*,void*){return haveStation?&station:nullptr;}
ath11k_sta *ath11k_sta_to_arsta(ieee80211_sta*){return &peer;}
CHANNEL
RADIO
int main(){
 ieee80211_channel low[]={{2467,0},{2472,2}},high[]={{5260,8},{5500,1},{5805,0}};
 ieee80211_supported_band b0{2,low},b1{3,high};ieee80211_regdomain reg{{'C','N'}};wiphy w{{&b0,&b1,nullptr},&reg};ath11k ar;ieee80211_hw hw{&w,&ar};hardware=&hw;
 uint32_t f=0,flags=0;assert(b5q_wifi_channel(0,&f,&flags)&&f==2467&&!flags);assert(b5q_wifi_channel(1,&f,&flags)&&f==2472&&flags==2);
 assert(b5q_wifi_channel(2,&f,&flags)&&f==5260&&flags==8);assert(b5q_wifi_channel(3,&f,&flags)&&f==5500&&flags==1);assert(!b5q_wifi_channel(5,&f,&flags));
 for(unsigned i=0;i<4;i++){peer.txrate={i==3?0u:1u<<i,i};unsigned width;char cc[3];auto mode=b5q_wifi_radio_info(&width,cc);assert(!strcmp(cc,"CN")&&!locks);assert(mode==(i==0?0x10:i==1?0x80:i==2?0x100:2));assert(width==(i==0?20:i==1?40:i==2?80:160));}
 hardware=nullptr;unsigned width=0;char cc[3];assert(!b5q_wifi_radio_info(&width,cc)&&width==20&&!strcmp(cc,"00")&&!locks);
 puts("PASS production Wi-Fi metadata: channels12/13/DFS/disabled flags,negotiated HT/VHT/HE and20/40/80/160 widths,real country and world fallback");
}
'''.replace('CHANNEL',channel).replace('RADIO',radio)
with tempfile.TemporaryDirectory(prefix='b5q-wifi-metadata-') as td:
 t=Path(td);(t/'test.cpp').write_text(fixture);subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation',t/'test.cpp','-o',t/'test'],check=True);subprocess.run([t/'test'],check=True)

# Drive the real producer boundary and the real IOBasicOutputQueue output loop:
# a full Linux queue must leave the same mbuf on the native retry queue.
with tempfile.TemporaryDirectory(prefix='b5q-wifi-backpressure-')as td:
 t=Path(td);net=prepare(R/'sources/UniXNU-sheng',t/'net').read_text()
 producer=(shared/'src/nw_mainline.c').read_text()
 enqueue=function(producer,'static int queue_packet(')
 accept=function(producer,'int nw_wifi_tx_packet(').replace('nw_wifi_tx_packet(','producer_tx_packet(').replace('= lx_alloc(', '= (tx_packet*)lx_alloc(')
 packet=function(net,'static errno_t output_packet(')
 ethernet=(R/'UniXNU-b5q/package/B5qEthernet.cpp').read_text()
 output=function(ethernet,'    UInt32 outputPacket(').replace(' override','')
 native=function((R/'sources/IONetworkingFamily-188/IOOutputQueue.cpp').read_text(),'void IOBasicOutputQueue::output(')
 code=r'''
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstdio>
#include <cerrno>
#include <deque>
#include <vector>
#include <cstring>
using errno_t=int;using UInt32=uint32_t;
struct Packet{size_t length=1500;unsigned releases=0;uint8_t data[2000]{};};using mbuf_t=Packet*;
unsigned released=0,wrappers=0,errors=0,accepted=0,wakes=0;int injected=0;bool allocFail=false;bool gWifiOutputBlocked=false;unsigned earlyServices=0;
size_t mbuf_pkthdr_len(mbuf_t p){return p->length;}size_t mbuf_len(mbuf_t p){return p->length;}
void *mbuf_data(mbuf_t p){return p->data;}
void mbuf_freem(mbuf_t p){assert(!p->releases++);released++;}
void mbuf_release(void *p){mbuf_freem((mbuf_t)p);}
int mbuf_read(void*,size_t,void*,size_t){return 0;}
void note_frame(const uint8_t*,size_t,bool){}void note_packet(mbuf_t,size_t,int(*)(void*,size_t,void*,size_t),bool){}
int gIf=1;uint32_t gTxRefused=0;
void ifnet_stat_increment_out(int,unsigned packets,uint32_t,unsigned errs){accepted+=packets;errors+=errs;}
void sheng_wifi_wake(){wakes++;}
constexpr int NW_STA_UP=6,ETH_HLEN=14;struct{int state=NW_STA_UP;}status;
using nw_packet_reader=int(*)(void*,size_t,void*,size_t);
struct tx_packet{tx_packet *next;unsigned length,epoch;void *context;nw_packet_reader reader;void(*release)(void*);};
int boundary_lock;bool stopping=false;unsigned tx_count=0,tx_bytes=0,epoch=1;tx_packet *tx_head=nullptr,*tx_tail=nullptr;
void lx_shared_spin_lock(int*){}void lx_shared_spin_unlock(int*){}
void *lx_alloc(size_t bytes,int){if(allocFail)return nullptr;wrappers++;return calloc(1,bytes);}
void lx_free(void *p){assert(wrappers);wrappers--;free(p);}
ENQUEUE
ACCEPT
int nw_wifi_tx_packet(void *p,size_t n,nw_packet_reader read,void(*release)(void*)){
 // Simulate the worker observing the wake before outputPacket returns.
 if(gWifiOutputBlocked)earlyServices++;
 return injected?injected:producer_tx_packet(p,n,read,release);}
PACKET
constexpr unsigned kIOOutputStatusMask=0xff,kIOOutputStatusAccepted=0,kIOOutputStatusRetry=2,
 kIOOutputCommandNone=0,kIOOutputCommandMask=0xff00,kIOOutputCommandStall=0x100,kIOReturnOutputSuccess=0,kIOReturnOutputDropped=1,kIOReturnOutputStall=0x102,kStateOutputStalled=1;
int(*gWifiOutput)(mbuf_t);
struct WifiCallbacks{bool lock=true;};
void freePacket(mbuf_t p){mbuf_freem(p);}
struct B5qEthernet{OUTPUT};
struct IOMbufQueue{std::deque<mbuf_t> packets;};
mbuf_t IOMbufQueueDequeue(IOMbufQueue *q){auto *p=q->packets.front();q->packets.pop_front();return p;}
void IOMbufQueuePrepend(IOMbufQueue *q,mbuf_t p){q->packets.push_front(p);}
size_t IOMbufQueueGetSize(IOMbufQueue *q){return q->packets.size();}
struct Stats{unsigned outputCount=0,retryCount=0,stallCount=0;};
struct IOBasicOutputQueue{B5qEthernet *_target;UInt32(B5qEthernet::*_action)(mbuf_t,void*)=&B5qEthernet::outputPacket;Stats stats,*_stats=&stats;void output(IOMbufQueue*,UInt32*);};
NATIVE
int callback(mbuf_t p){return output_packet(p,true);}
void drain(){while(tx_head){auto *p=tx_head;tx_head=p->next;tx_count--;tx_bytes-=p->length;p->release(p->context);lx_free(p);}tx_tail=nullptr;}
int main(){
 gWifiOutput=callback;B5qEthernet controller;IOBasicOutputQueue queue{};queue._target=&controller;IOMbufQueue waiting;UInt32 stalled=0;
 std::vector<Packet> frames(1024);
 for(unsigned n=0;n<256;n++)assert(controller.outputPacket(&frames[n],nullptr)==kIOReturnOutputSuccess);
 assert(tx_count==256&&wrappers==256&&!released);
 waiting.packets.push_back(&frames[256]);queue.output(&waiting,&stalled);
 assert(stalled&&waiting.packets.front()==&frames[256]&&!frames[256].releases&&gWifiOutputBlocked&&!errors);
 // Service before native dequeue commits its stall must not clear the board's
 // blocked flag; the worker can service again (native _serviceCount also
 // prevents a service arriving during output() from being lost).
 assert(gWifiOutputBlocked);drain();assert(released==256&&!wrappers);
 stalled=0;queue.output(&waiting,&stalled);
 assert(!stalled&&waiting.packets.empty()&&!gWifiOutputBlocked&&tx_count==1);
 drain();assert(released==257&&!wrappers);
 for(unsigned round=0;round<10000;round++){
  Packet p;allocFail=true;assert(controller.outputPacket(&p,nullptr)==kIOReturnOutputStall&&!p.releases);
  allocFail=false;assert(controller.outputPacket(&p,nullptr)==kIOReturnOutputSuccess);drain();assert(p.releases==1&&!wrappers);
 }
 Packet bad;injected=-EIO;assert(controller.outputPacket(&bad,nullptr)==kIOReturnOutputDropped&&bad.releases==1&&errors==1);
 injected=0;Packet invalid;invalid.length=3;assert(controller.outputPacket(&invalid,nullptr)==kIOReturnOutputDropped&&invalid.releases==1&&errors==2);
 Packet gone;gWifiOutput=nullptr;assert(controller.outputPacket(&gone,nullptr)==kIOReturnOutputDropped&&gone.releases==1);
 Packet legacy;injected=-ENOMEM;assert(output_packet(&legacy,false)==ENOMEM&&legacy.releases==1&&errors==3);
 // A link down/full producer consumes only its own wrapper; native teardown
 // flush still owns the waiting frame and frees it once.
 Packet down;gWifiOutput=callback;injected=0;stopping=true;
 assert(controller.outputPacket(&down,nullptr)==kIOReturnOutputStall&&!down.releases&&!wrappers);
 mbuf_freem(&down);assert(down.releases==1&&!tx_count&&!tx_bytes);
 assert(wakes>=10000&&accepted==10257&&earlyServices>=20000);
 puts("PASS actual Wi-Fi producer/native queue:full256 retry,10000 ENOMEM recoveries,exact mbuf ownership,Oerrs/fatal paths,detach flush ASanUBSan");
}
'''.replace('ENQUEUE',enqueue).replace('ACCEPT',accept).replace('PACKET',packet).replace('OUTPUT',output).replace('NATIVE',native)
 (t/'test.cpp').write_text(code)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined',t/'test.cpp','-o',t/'test'],check=True)
 subprocess.run([t/'test'],check=True)
