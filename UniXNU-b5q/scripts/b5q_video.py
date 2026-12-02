"""Pinned QcomIris dynamic memory with a firmware-owned VIDEO context bank only."""
import hashlib,json,os,subprocess
from pathlib import Path
from b5q_adsp import REVISION,replace

def pinned_linux(lock,path):
    # These four public, hash-locked sources are retained with the device.
    # CI must not redownload the same inputs from rate-limited raw GitHub.
    device=Path(os.environ.get('UNIXNU_DEVICE',Path(__file__).resolve().parents[1]))
    source=device/'inputs/iris-linux'/lock['commit']/path
    data=source.read_bytes()
    if hashlib.sha256(data).hexdigest()!=lock['files'][path]:
        raise ValueError('Iris dependency SHA mismatch: '+path)
    return data

def prepare(reference,soc,out,fetch=True):
    reference,soc,out=map(Path,(reference,soc,out));out.mkdir(parents=True,exist_ok=True)
    if subprocess.check_output(['git','-C',str(reference),'rev-parse','HEAD'],text=True).strip()!=REVISION:
        raise ValueError('Video reference identity changed')
    iris=reference/'drivers/QcomIris';package=reference/'package'
    text=(package/'VideoProbe.cpp').read_text()
    text=replace(text,'#include <kern/thread.h>',
        '#include <kern/thread.h>\nextern "C" kern_return_t clear_wait(thread_t,wait_result_t);', 'clear_wait private declaration')
    text=replace(text,'#include "QcomIrisDevice.h"','#include "QcomIrisDevice.h"\n#include "B5qVideoMemory.h"','retained memory API')
    text=replace(text,'#include "Sm8550AppsSmmu.h"','#include "B5qVideoContext.h"','owned context handoff')
    text=replace(text,'    struct sm8550_apps_smmu_domain domain;','    B5qVideoContext::View domain;','firmware context identity')
    begin=text.index('uint32_t smmuRead(');end=text.index('// ---- secure world calls:',begin)
    text=text[:begin]+r"""// Physical I/O is bounded to the single already-owned 4KiB CB page.
int kitRead32(void *,size_t at,uint32_t *value){
 if(v.domain.snapshot(at,*value))return 0;
 if(!v.domain.cb(at,4))return 1;
 *value=rd(v.smmu,at-v.domain.offset());return 0;
}
int kitRead64(void *,size_t at,uint64_t *value){
 if(!v.domain.cb(at,8))return 1;
 *value=*reinterpret_cast<volatile uint64_t *>(v.smmu.va+at-v.domain.offset());return 0;
}
int kitWrite32(void *,size_t at,uint32_t value){
 if(v.domain.verifyRoute(at,value))return 0; // immutable HAL route, no MMIO store
 if(!v.domain.cb(at,4))return 1;
 wr(v.smmu,at-v.domain.offset(),value);return 0;
}
int kitWrite64(void *,size_t at,uint64_t value){
 if(!v.domain.cb(at,8))return 1;
 *reinterpret_cast<volatile uint64_t *>(v.smmu.va+at-v.domain.offset())=value;barrier();return 0;
}
int kitBarrier(void *){barrier();return 0;}

"""+text[end:]
    text=replace(text,'constexpr uint16_t kSids[2] = {0x1940, 0x1947};\n','','HAL owns stream routing')
    text=replace(text,'/sm8550/sheng/vpu30_4v.mbn','/sm8550/b5q/vpu30_4v.mbn','original Samsung VPU file')
    text=replace(text,'void fail(int step, int error) {native_video_stats[1] = error; native_video_stats[0] = -step;}',
        'void fail(int step, int error) {native_video_stats[1] = error; native_video_stats[0] = -step; IOLog("B5qVideo: stage=-%d error=%d\\n",step,error);}', 'failure evidence')
    text=replace(text,'        !mapWindow(v.videocc, SM8550_VIDEO_CC_BASE, SM8550_VIDEO_CC_SIZE) || !mapWindow(v.smmu, SM8550_APPS_SMMU_BASE, SM8550_APPS_SMMU_SIZE))',
        '        !mapWindow(v.videocc, SM8550_VIDEO_CC_BASE, SM8550_VIDEO_CC_SIZE))','no global SMMU mapping')
    begin=text.index('    // The domain: bank, ASID and slots picked,');end=text.index('    native_video_stats[0] = StDomain;',begin)
    text=text[:begin]+r"""    // UEFI already owns/routed VIDEO; never pick or route any stream here.
    {
        if(!b5q_video_memory_init(&v.domain.state)||!mapWindow(v.smmu,v.domain.physical(),4096)){
            fail(StDomain,-ENXIO);return false;
        }
        static const uint8_t oas[6]={32,36,40,42,44,48};
        const unsigned code=(v.domain.state.id2>>4)&15,output=code<6?oas[code]:0;
        if(output<36 || rd(v.smmu,0)&1){fail(StDomain,-ENOTSUP);return false;}
        v.tables.limit=UINT64_C(1)<<output;
        v.tables.provider={&v.tables,TablePages::allocate,TablePages::find,TablePages::overlaps};
        const qcom_iris_mmu_memory memory={nullptr,hostAllocate,hostRelease};
        const ArmSmmu4KLiveVisibility visibility={nullptr,publishTable};
        int rc=qcom_iris_mmu_prepare(&v.mmu,&memory,&v.tables.provider,&visibility,output);
        const ArmSmmu4KIo kit={nullptr,size_t(v.domain.state.cbPages)*8192,kitRead32,kitRead64,kitWrite32,kitWrite64,kitBarrier};
        if(!rc)rc=qcom_iris_mmu_program(&v.mmu,&kit,v.domain.state.cbBank,v.domain.state.asid,kPollBudget);
        native_video_stats[2]=int32_t(v.domain.state.cbBank|v.domain.state.asid<<8|output<<24);
        if(rc){fail(StDomain,rc);return false;}
        IOLog("B5qVideo: dynamic-CB enabled bank=%u map-bytes=4096 reserved-video-bytes=0\n",v.domain.state.cbBank);
    }
"""+text[end:]
    # Keep the upstream pageable/scatter-backed allocation and balanced
    # prepare/map/unmap/complete lifecycle; only propagate client bounds.
    text=replace(text,'*b = {memory, iova, 0, bytes, memory->getBytesNoCopy(), nullptr};',
        '*b = {memory, iova, 0, bytes, memory->getBytesNoCopy(), nullptr,bytes};','allocated logical bounds')
    text=replace(text,'*b = {memory, iova, first, end - first, nullptr, nullptr};',
        '*b = {memory, iova, first, end - first, nullptr, nullptr,length};','mapped logical bounds')
    text=replace(text,'if (start() && qcom_iris_video_publish) qcom_iris_video_publish();',
        'if(start()&&qcom_iris_video_publish){IOLog("B5qVideo: stage=ready dynamic-pages=1\\n");qcom_iris_video_publish();}','dynamic startup')
    text=replace(text,'IODeleteData(self->pages, Page, self->capacity)','IOFreeData(self->pages,sizeof(Page)*self->capacity)','table metadata SDK deallocation')
    text=replace(text,'IODeleteData(segments, struct qcom_iris_segment, count)','IOFreeData(segments,sizeof(struct qcom_iris_segment)*count)','scatter metadata SDK deallocation')
    # IONewZero/IODelete are supported by both the module SDK and native XNU.
    # Native XNU still selects its typed allocator for these object types.
    for typename in ('QcomMdtImage','QcomIrisBuffer'):
        text=replace(text,'IOMallocType('+typename+')','IONewZero('+typename+',1)','module allocator '+typename)
    text=replace(text,'IOFreeType(image, QcomMdtImage)','IODelete(image,QcomMdtImage,1)','metadata release')
    if text.count('IOFreeType(b, QcomIrisBuffer)')!=2:raise ValueError('Buffer release shape changed')
    text=text.replace('IOFreeType(b, QcomIrisBuffer)','IODelete(b,QcomIrisBuffer,1)')
    text=replace(text,'    const int rc = QcomIrisDeviceAllocate(bytes, b);',
        '    if(!b)return -ENOMEM;\n    const int rc = QcomIrisDeviceAllocate(bytes, b);','checked object allocation')
    text=replace(text,'    IOBufferMemoryDescriptor *meta = nullptr;\n    Window region = {};',
        '    if(!image){sheng_fw_close(file);return -ENOMEM;}\n    IOBufferMemoryDescriptor *meta = nullptr;\n    Window region = {};','checked firmware metadata allocation')
    # The shared implementation treated submission as success after 2ms. A
    # missing/failed RSC vote must not start a VPU at an unqualified voltage.
    text=replace(text,'        AppsSmmuLock guard;\n        auto send',
        '        AppsSmmuLock guard;\n        if(!guard.ready())ok=false;\n        auto send','RSC mutex check')
    text=replace(text,'            for (unsigned i = 0; i < n; ++i) wr(v.rsc, kRscTcs + writes[i].offset, writes[i].value);\n            IOSleep(2);',
        '''            if(!n)return false;
            wr(v.rsc,kRscTcs,rd(v.rsc,kRscTcs)|(1u<<kOwnedTcs));
            for (unsigned i = 0; i < n; ++i) wr(v.rsc, kRscTcs + writes[i].offset, writes[i].value);
            bool done=false;
            for(unsigned us=0;us<20000;us+=10) {
                if(rd(v.rsc,kRscTcs+layout.irq_status)&(1u<<kOwnedTcs)){done=true;break;}
                IODelay(10);
            }''','bounded RSC completion')
    text=replace(text,'            for (unsigned i = 0; i < m; ++i) wr(v.rsc, kRscTcs + writes[i].offset, writes[i].value);',
        '            for (unsigned i = 0; i < m; ++i) wr(v.rsc, kRscTcs + writes[i].offset, writes[i].value);\n            return done;','RSC result')
    text=replace(text,'            send(mxc.address, mxcLevel);\n            send(mmcx.address, mmcxLevel);',
        '            ok=send(mxc.address,mxcLevel)&&send(mmcx.address,mmcxLevel);','propagate rail failure')
    text=replace(text,'            send(mm1.address, 1u << 30 | 1u << 29 | 1u);',
        '            if(ok)ok=send(mm1.address,1u<<30|1u<<29|1u);','propagate MM1 failure')
    text=replace(text,'#include <IOKit/IOLib.h>','#include <IOKit/IOLib.h>\n#include "B5qFeatures.h"','independent boot/menu video switch')
    text=replace(text,'    PE_parse_boot_argn("sheng-video", &enabled, sizeof enabled);','    enabled=B5qFeatures::option("sheng-video",B5qFeatures::Video);','video menu selection')
    text=replace(text,'if (qcom_iris_mmu_unmap(&v.mmu, b->iova, (b->bytes + 4095) & ~UINT64_C(4095))) {*b = {}; return;}',
        'if (qcom_iris_mmu_unmap(&v.mmu, b->iova, (b->bytes + 4095) & ~UINT64_C(4095))) return;', 'failed unmap retains reachable mapping owner')
    destination=out/'VideoProbe.cpp';destination.write_text(text)
    media=(iris/'kernel/IrisMedia.cpp').read_text()
    media=replace(media,'#include "QcomIrisDevice.h"','#include "QcomIrisDevice.h"\n#include "B5qVideoMemory.h"','dynamic allocation telemetry')
    media=replace(media,'if (slot.mapped && slot.memory != memory) unmapSlot(slot);',
        'if (slot.mapped && (slot.memory != memory || slot.length != need)) unmapSlot(slot);','remap resized planes')
    media=replace(media,'                    if (QcomIrisDeviceMap(memory, 0, need, &slot.map)) r = Enomem;',
        '                    b5q_video_pool_log(input?"OUTPUT-before":"CAPTURE-before",m->id,m->width,m->height,need,4096,0);\n                    const int allocation=QcomIrisDeviceMap(memory,0,need,&slot.map);\n                    b5q_video_pool_log(input?"OUTPUT-after":"CAPTURE-after",m->id,m->width,m->height,need,4096,allocation,allocation!=0);\n                    if(allocation)r=Enomem;', 'session pool pressure before/after')
    media=replace(media,'        m->used = false;',
        '        b5q_video_pool_log("session-closed",m->id,m->width,m->height,0,4096,0,true);\n        m->used = false;', 'pool watermark after all session mappings return')
    requirements=r'''void b5qVideoRequirements(Media *m){
    static unsigned count;const unsigned n=++count;if(n>16&&n%256)return;
    const auto &is=m->iris;
    struct qcom_iris_buffer_query q={};q.codec=is.codec;q.src_width=is.src_width;q.src_height=is.src_height;
    q.dst_width=is.dst_width;q.dst_height=is.dst_height;q.crop_width=m->width;q.crop_height=m->height;
    q.fw_min_count=is.fw_min_count;q.output_min_count=is.output_min_count;q.num_vpp_pipe=is.num_vpp_pipe;
    q.ten_bit=(m->info.bit_depth&0xffff)==10;q.max_mbpf=(8192*4352)/256;q.stage=is.caps[QcomIrisCapStage].value;
    uint64_t internal=0;
    const unsigned types[]={QcomIrisBufBin,QcomIrisBufComv,QcomIrisBufNonComv,QcomIrisBufLine,QcomIrisBufPersist,QcomIrisBufDpb};
    for(unsigned type:types){
        const unsigned bytes=qcom_iris_buffer_size(&q,static_cast<qcom_iris_buffer>(type)),amount=qcom_iris_buffer_count(&q,static_cast<qcom_iris_buffer>(type));
        const uint64_t rounded=(uint64_t(bytes)+4095)&~4095ull;internal+=rounded*amount;
        IOLog("B5qVideo: requirement session=%u wxh=%ux%u type=%u requested=%u rounded=%llu count=%u\n",m->id,m->width,m->height,type,bytes,rounded,amount);
    }
    IOLog("B5qVideo: requirement-total session=%u fw_min=%u output_min=%u ten_bit=%u pipes=%u internal=%llu output_plane=%u capture_plane=%u stage=%u\n",m->id,is.fw_min_count,is.output_min_count,q.ten_bit,is.num_vpp_pipe,internal,qcom_iris_buffer_size(&q,QcomIrisBufInput),qcom_iris_buffer_size(&q,QcomIrisBufOutput),q.stage);
}
'''
    media=replace(media,'uint32_t outputBytes(const Media *m) {',requirements+'\nuint32_t outputBytes(const Media *m) {','exact future firmware minimum and buffer requirement ledger')
    media=replace(media,'case IocGFmt: r = size >= sizeof(V4l2Format) ? getFormat(m, static_cast<V4l2Format *>(payload)) : Einval; break;',
        'case IocGFmt: r = size >= sizeof(V4l2Format) ? getFormat(m, static_cast<V4l2Format *>(payload)) : Einval;if(!r&&m->haveInfo)b5qVideoRequirements(m);break;', 'capture requirements before any failing capture queue allocation')
    (out/'IrisMedia.cpp').write_text(media)
    host=(iris/'kernel/VtHost.cpp').read_text()
    host=replace(host,'#include <IOKit/IOUserClient.h>',
        '#include "B5qIrisUserClient.h"','exact 2022 declaration for the module SDK')
    host=replace(host,'client->callExternalMethod(selector, &arguments)',
        'b5q_iris_call_external(client,selector,&arguments)','native nonvirtual member binding')
    failure=r'''// Allocation failed: notify every accepted frame, including already acknowledged async input.
// Never wait for a Demt reply on this terminal path; dfrm/dfin carry the same error.
void failOutstanding(Session *s,int32_t error){
    for(;;){
        IOLockLock(s->lock);
        if(!s->outstandingCount){IOLockUnlock(s->lock);break;}
        const int64_t frame=s->outstanding[--s->outstandingCount];
        IOLockUnlock(s->lock);
        uint8_t message[160];Writer e(message,sizeof message);
        e.header(cc("Demt"),FlagHostRequest,s->uuid,__atomic_fetch_add(&s->nextHostRequest,1,__ATOMIC_RELAXED));
        e.s64(cc(",frm"),frame);e.s32(cc(",err"),error);e.u32(cc(",inf"),(syncFrame(s,frame)?0u:1u)|2u);
        sendToGuest(s->client,e,message);
    }
    answerAllFrames(s,error);
}
'''
    host=replace(host,'void dropOutstanding(Session *s) {',failure+'\nvoid dropOutstanding(Session *s) {','nonblocking terminal frame completion')
    host=replace(host,'    bool evict = false, resync = false;',
        '    bool evict = false, resync = false;\n    int allocationError=0;', 'terminal allocation error state')
    host=replace(host,'if (r) { failed(52, r); return false; }',
        'if (r) { failed(52,r);s->allocationError=-12904;return false; }', 'CAPTURE queue failure is terminal and answered')
    host=replace(host,'        failed(8, r);',
        '        failed(8,r);s->allocationError=-12904;', 'OUTPUT queue failure is terminal and answered')
    worker_start=host.index('void workerMain(');worker_end=host.index('// --- The encoder',worker_start)
    before,worker,after=host[:worker_start],host[worker_start:worker_end],host[worker_end:]
    guard='            if (s->stopping || evictNow(s) || s->eventHead != s->eventTail) break;'
    assert worker.count(guard)==2
    worker=worker.replace(guard,guard.replace('s->stopping','s->allocationError || s->stopping'))
    worker=replace(worker,'            answerFinish(s);','            if(s->allocationError)break;\n            answerFinish(s);','fail before successful finish acknowledgment')
    host=before+worker+after
    host=replace(host,'        if (idle || (s->evict && !s->stopping && evictNow(s))) {',
        '        if (s->allocationError || idle || (s->evict && !s->stopping && evictNow(s))) {', 'allocation cleanup uses existing close lifecycle')
    host=replace(host,'            const bool evicted = !idle;',
        '            const int allocationError=s->allocationError;s->allocationError=0;\n            const bool evicted = !idle;', 'retain exact error through cleanup')
    host=replace(host,'                dropOutstanding(s);',
        '                if(allocationError)failOutstanding(s,allocationError);else dropOutstanding(s);', 'answer synchronous and asynchronous pending dfrm without waiting for Demt')
    host=replace(host,'            if (finish) replyStatus(s->client, h, 0);',
        '            if(allocationError){answerAllFrames(s,allocationError);IOLog("B5qVideo: session=%u wxh=%ux%u allocation-error=%d pending-replies-cleared=1\\n",s->v4l2,s->width,s->height,allocationError);}\n            if (finish) replyStatus(s->client,h,allocationError);', 'dfin and residual frames get explicit allocation error')
    host=replace(host,'            if (!s->captureStreaming) setUpCapture(s);',
        '            if(!s->captureStreaming&&!setUpCapture(s))s->allocationError=-12904;', 'capture setup map/query/stream errors cannot hang guest')
    unknown=r'''void b5qUnknownMessage(const Header &h,const uint8_t *message,uint32_t bytes){
    static uint32_t count;
    const uint32_t n=__atomic_add_fetch(&count,1,__ATOMIC_RELAXED);
    if(n>16)return;
    auto printable=[](uint32_t value,char out[5]){for(unsigned i=0;i<4;i++){unsigned c=(value>>(24-8*i))&255;out[i]=c>=32&&c<127?char(c):'?';}out[4]=0;};
    char type[5];printable(h.type,type);
    IOLog("B5qVideo: unknown-message type=%s hex=%08x flags=%x bytes=%u count=%u\n",type,h.type,h.flags,bytes,n);
    if(!message||bytes<HeaderBytes)return;
    const uint8_t *at=message,*end=message+bytes;Atom atom;unsigned parameters=0;
    while(next(at,end,atom)&&parameters<16){
        if(atom.type!=cc("para")||atom.size<8)continue;
        char key[5],kind[5];printable(be32(atom.body),key);printable(be32(atom.body+4),kind);
        IOLog("B5qVideo: unknown-parameter key=%s type=%s bytes=%u\n",key,kind,atom.size-8);++parameters;
    }
}
'''
    host=replace(host,'void failed(uint32_t stage, int32_t value) {',unknown+'\nvoid failed(uint32_t stage, int32_t value) {','bounded unknown VT message metadata')
    host=replace(host,'        vt_host_unknown = vt_host_unknown + 1;',
        '        b5qUnknownMessage(h,m,n);\n        vt_host_unknown = vt_host_unknown + 1;', 'unknown decoder/tile message first16')
    # Observe the request values and lookup branch without guessing protocol.
    host=replace(host,'int proc_selfpid(void);','int proc_selfpid(void);\nvoid proc_name(int,char *,int);','process name KPI')
    host=replace(host,'    IOReturn status;\n    if (holder) {','    IOReturn status;unsigned lookupSelector=SurfaceLookup;\n    if (holder) {','surface lookup branch')
    host=replace(host,'        status = surfaceMethod(holder, SurfaceCreatePort, create, 2, &port, 1, nullptr, 0);','        lookupSelector=SurfaceCreatePort;\n        status = surfaceMethod(holder, SurfaceCreatePort, create, 2, &port, 1, nullptr, 0);','surface create-port branch')
    host=replace(host,'            status = surfaceMethod(client, SurfaceLookupFromPort, &port, 1, nullptr, 0, result, LockResultBytes);','            lookupSelector=SurfaceLookupFromPort;\n            status = surfaceMethod(client, SurfaceLookupFromPort, &port, 1, nullptr, 0, result, LockResultBytes);','surface lookup-port branch')
    host=replace(host,'        failed(41, status);',r'''        failed(41,status);
        static uint32_t lookupErrors;const unsigned n=__atomic_add_fetch(&lookupErrors,1,__ATOMIC_RELAXED);
        if(n<=16 || !(n%1024)){
            char name[32]={};const int pid=proc_selfpid();proc_name(pid,name,sizeof name);
            auto *creator=OSDynamicCast(OSString,client->getProperty(kIOUserClientCreatorKey));
            IOLog("B5qVideo: surface-lookup id=%u selector=%x branch=%s error=%x pid=%d process=%s creator=%.80s count=%u\n",
                id,lookupSelector,lookupSelector==SurfaceCreatePort?"CreatePort":lookupSelector==SurfaceLookupFromPort?"LookupFromPort":"SurfaceLookup",
                status,pid,name,creator?creator->getCStringNoCopy():"unknown",n);
        }''','bounded surface failure owner')
    # 26C5035r IOSurfaceClientLookupFromMachPort returns the same0xc68
    # layout as selector4. base==-1 is a client-cache hit, not an empty
    # surface; Apple's client resolves it from its own cached object.
    lease=r'''// One successful lookup on an otherwise empty client owns one handle.
// Selector1 releases its mapped IOSurfaceClient before clientClose. Cache,
// reply and actual Iris mappings share this lease until the last DMA owner ends.
class B5qLookupLease {
    struct State { IOUserClient *client; uint32_t id,refs; void (*releaseHandle)(IOUserClient *,uint32_t); };
    State *state=nullptr;
public:
    B5qLookupLease()=default;
    B5qLookupLease(const B5qLookupLease &other):state(other.state){if(state)__atomic_add_fetch(&state->refs,1,__ATOMIC_RELAXED);}
    B5qLookupLease &operator=(const B5qLookupLease &other){
        if(this==&other)return *this;
        State *next=other.state;if(next)__atomic_add_fetch(&next->refs,1,__ATOMIC_RELAXED);
        reset();state=next;return *this;
    }
    ~B5qLookupLease(){reset();}
    // Transfer ownership under a state lock without invoking IOKit teardown.
    void swap(B5qLookupLease &other){State *old=state;state=other.state;other.state=old;}
    void reset(){State *old=state;state=nullptr;if(old&&__atomic_sub_fetch(&old->refs,1,__ATOMIC_ACQ_REL)==0){
        old->releaseHandle(old->client,old->id);
        old->client->clientClose();OSSafeReleaseNULL(old->client);delete old;
    }}
    IOUserClient *client()const{return state?state->client:nullptr;}
    bool adopt(IOUserClient *client,uint32_t id,void (*releaseHandle)(IOUserClient *,uint32_t)){
        reset();if(!client||!id||!releaseHandle)return false;state=new State{client,id,1,releaseHandle};return state!=nullptr;
    }
    explicit operator bool()const{return state!=nullptr;}
    uint32_t borrowers()const{return state?__atomic_load_n(&state->refs,__ATOMIC_ACQUIRE):0;}
};
'''
    (out/'B5qVideoLookupLease.h').write_text('#pragma once\n#include <IOKit/IOMemoryDescriptor.h>\n#include "B5qIrisUserClient.h"\n'+lease+'\nint b5q_iris_media_qbuf(unsigned,uint32_t,void *,IOMemoryDescriptor *,const B5qLookupLease &);\n')
    host=replace(host,'#include "B5qIrisUserClient.h"','#include "B5qIrisUserClient.h"\n#include "B5qVideoLookupLease.h"','global shared lease API')
    release=r'''void b5qSurfaceRelease(IOUserClient *client,uint32_t id){
    const uint64_t input=id;const IOReturn status=surfaceMethod(client,1,&input,1,nullptr,0,nullptr,0);
    if(status){static uint32_t failures;const auto n=__atomic_add_fetch(&failures,1,__ATOMIC_RELAXED);
        if(n<=4||!(n%1024))IOLog("B5qVideo: surface-release selector=1 id=%u status=%x failures=%u\n",id,status,n);}
}
'''
    host=replace(host,'bool lookupSurface(IOUserClient *client,',release+'\nbool lookupSurface(IOUserClient *client,','verified selector1 owns the successful lookup reference')
    host=replace(host,'struct SurfaceView {','struct SurfaceView {\n    B5qLookupLease lookupLease;uint8_t poolUuid[16]={};','lookup lifetime')
    media=replace(media,'#include "IrisMedia.h"','#include "IrisMedia.h"\n#include "B5qVideoLookupLease.h"','shared media lease')
    media=replace(media,'struct Slot {','struct Slot {\n    B5qLookupLease lookupLease;','lease follows actual VPU mapping')
    media=replace(media,'    if (slot.mapped) QcomIrisDeviceRelease(&slot.map);',
        '    if(slot.mapped){QcomIrisDeviceRelease(&slot.map);if(slot.map.memory)return;}', 'never drop lease while failed MMU translation survives')
    media=replace(media,'    unmapQueue(m, input);\n    uint32_t count',
        '    unmapQueue(m, input);\n    if(input){for(const Slot &slot:m->in)if(slot.mapped)return Eio;}else{for(const Slot &slot:m->out)if(slot.mapped)return Eio;}\n    uint32_t count','failed queue unmap cannot reset descriptors')
    media=replace(media,'if (slot.mapped && (slot.memory != memory || slot.length != need)) unmapSlot(slot);',
        'if(slot.mapped&&(slot.memory!=memory||slot.length!=need)){unmapSlot(slot);if(slot.mapped){IOLockUnlock(lock());return Eio;}}','failed remap cannot submit stale translation')
    media=replace(media,'        m->used = false;',
        '        bool retained=false;for(const Slot &slot:m->in)retained|=slot.mapped;for(const Slot &slot:m->out)retained|=slot.mapped;\n        m->failed=retained;m->used=retained;','quarantine failed mapping with its prepared descriptor and lease')

    media=replace(media,'        memset(m, 0, sizeof *m);',
        '        for(auto &slot:m->in)slot.lookupLease.reset();\n        for(auto &slot:m->out)slot.lookupLease.reset();\n        memset(static_cast<void *>(m),0,sizeof *m);','release empty-table leases and reset in place without a Media stack temporary')
    signature='int iris_media_qbuf(unsigned device, uint32_t session, void *v4l2_buffer, IOMemoryDescriptor *memory)'
    media=replace(media,signature,signature.replace('iris_media_qbuf','b5q_iris_media_qbuf').replace('IOMemoryDescriptor *memory)','IOMemoryDescriptor *memory,const B5qLookupLease &lease)'),'pass ownership to actual map')
    media=replace(media,'                        slot.mapped = true;','                        slot.lookupLease=lease;\n                        slot.mapped = true;','mapped slot retains lookup until DeviceRelease')
    media+='\n'+signature+' { return b5q_iris_media_qbuf(device,session,v4l2_buffer,memory,B5qLookupLease{}); }\n'
    (out/'IrisMedia.cpp').write_text(media)
    host=replace(host,'return iris_media_qbuf(s->device, s->v4l2, &b, m.buffer ? static_cast<IOMemoryDescriptor *>(m.buffer) : m.memory);','return b5q_iris_media_qbuf(s->device,s->v4l2,&b,m.buffer ? static_cast<IOMemoryDescriptor *>(m.buffer) : m.memory,m.lookupLease);','media mapping owns lease through all success/error paths')
    host=replace(host,'    uint8_t *result = static_cast<uint8_t *>(IOMallocZero(LockResultBytes));',r'''    // A distinct client makes lookup ownership unambiguous: neither touch
    // the guest's own reference nor accumulate all IDs on s->surfaces.
    IOUserClient *caller=client;client=openSurfaceClient(current_task());
    if(!client||client==caller){OSSafeReleaseNULL(client);return false;}
    uint8_t *result = static_cast<uint8_t *>(IOMallocZero(LockResultBytes));''','one owned lookup client per leased surface')
    host=replace(host,'    if (!result) return false;',
        '    if(!result){client->clientClose();client->release();return false;}','allocation failure closes unused lookup client')
    host=replace(host,'    bool good = status == kIOReturnSuccess;',r'''    uint64_t replyBase=0;uint32_t acquiredId=0;
    memcpy(&replyBase,result,8);memcpy(&acquiredId,result+0x18,4);
    // base==-1 is an existing-handle marker, not a new lookup reference.
    // A newly opened client must return the full 0xc68-byte layout.
    const bool acquired=status==kIOReturnSuccess&&replyBase!=UINT64_MAX&&acquiredId;
    const bool leased=acquired&&view.lookupLease.adopt(client,acquiredId,b5qSurfaceRelease);
    bool good=leased;
    if(acquired&&!leased){const uint64_t input=acquiredId;surfaceMethod(client,1,&input,1,nullptr,0,nullptr,0);}''','successful lookup owns a balanced selector1 reference')
    host=replace(host,'    IOFree(result, LockResultBytes);',
        '    if(!good)view.lookupLease.reset();\n    if(!leased){client->clientClose();client->release();}\n    IOFree(result, LockResultBytes);','failed surface lookup closes temporary lease')
    host=replace(host,'struct Mapped {','struct Mapped {\n    B5qLookupLease lookupLease;','mapped surface lease ownership')
    host=replace(host,'    m.memory = memory;','    m.memory = memory;\n    m.lookupLease=view.lookupLease;','retain direct surface until unmap')
    host=replace(host,'        m.memory = nullptr;','        m.memory = nullptr;\n        m.lookupLease.reset();','failed scatter closes direct lease')
    host=replace(host,'    m.bytes = nullptr;\n}',
        '    m.lookupLease.reset();\n    m.bytes = nullptr;\n}','clear direct mapped ownership after unwiring')
    host=replace(host,'    struct { uint32_t id; SurfaceView view; } known[48];','    struct { uint32_t id=0; SurfaceView view; uint64_t lastUsed=0; } known[48];\n    uint64_t knownSequence=0,knownReplaced=0,knownUncached=0;','mainline-sized known cache')
    hit='if (s->known[i].id == surfaces[0]) { view = s->known[i].view; surface = true; }'
    if host.count(hit)!=2:raise ValueError('surface cache lookup shape changed')
    host=host.replace(hit,'if(s->known[i].id==surfaces[0]){s->known[i].lastUsed=++s->knownSequence;view=s->known[i].view;surface=true;}')
    remember=r'''// Called under surfaceLock with an empty retirement slot owned by the caller.
// Only transfer the evicted reference here; the caller releases it after unlocking.
void b5qRememberSurface(Session *s,uint32_t id,const SurfaceView &view,B5qLookupLease &retired){
    constexpr unsigned capacity=sizeof(s->known)/sizeof(s->known[0]);
    unsigned at=0;while(at<s->knownCount&&s->known[at].id)++at;
    if(at<s->knownCount){} // Reuse a hole without recording an eviction.
    else if(at<capacity)++s->knownCount;
    else{
        uint64_t oldest=UINT64_MAX;at=capacity;
        for(unsigned i=0;i<capacity;i++){
            const auto &entry=s->known[i];bool active=entry.view.lookupLease.borrowers()>1;
            if(!active&&entry.lastUsed<oldest){oldest=entry.lastUsed;at=i;}
        }
        if(at==capacity){
            const uint64_t n=++s->knownUncached;
            if(n==1||!(n%64))IOLog("B5qVideo: known-cache session=%u replaced=%llu uncached=%llu active-all=1\n",s->v4l2,s->knownReplaced,n);
            return; // The caller's view owns this non-cached lease, never a hard failure.
        }
        retired.swap(s->known[at].view.lookupLease);
        const uint64_t n=++s->knownReplaced;
        if(n==1||!(n%64))IOLog("B5qVideo: known-cache session=%u replaced=%llu uncached=%llu active-all=0\n",s->v4l2,n,s->knownUncached);
    }
    s->known[at]={id,view,++s->knownSequence};
}

'''
    host=replace(host,'int queueEncodeFrame(Session *s,',remember+'int queueEncodeFrame(Session *s,','bounded surface cache')
    cache='if (surface && s->knownCount < 48) s->known[s->knownCount++] = {surfaces[0], view};'
    assert host.count(cache)==2
    host=host.replace(cache,'if(surface)b5qRememberSurface(s,surfaces[0],view,retiredCache);')
    # The reply path also holds c->listLock, and the encoder caller holds
    # c->lock. Keep their retirement slots in vt_host_message until both gates end.
    host=replace(host,'    Client *c = static_cast<Client *>(host);\n    Header h;',
        '    B5qLookupLease retiredCache,retiredReply;\n    Client *c = static_cast<Client *>(host);\n    Header h;', 'message retirements outlive all client/session locks')
    encode='int queueEncodeFrame(Session *s, const uint8_t *m, uint32_t n, const uint32_t *surfaces, unsigned surfaceCount)'
    host=replace(host,encode,encode[:-1]+',B5qLookupLease &retiredCache,B5qLookupLease &retiredReply)', 'encoder eviction is released outside caller lock')
    host=replace(host,'queueEncodeFrame(s, m, n, surfaces, surfaceCount)',
        'queueEncodeFrame(s,m,n,surfaces,surfaceCount,retiredCache,retiredReply)', 'caller owns encoder retirements')
    host=replace(host,'    f.view = view;',
        '    retiredReply.swap(f.view.lookupLease);\n    f.view = view;', 'overwritten encoder slot transfers its old handle before assignment')
    marker=host.index('        if (h.type == cc("Dbuf") && !error && surfaceCount')
    reply=host[marker:]
    reply=replace(reply,'            IOLockUnlock(s->surfaceLock);',r'''            if(surface){
                memcpy(view.poolUuid,uuid.value,16);
                for(unsigned i=0;i<s->knownCount;i++)if(s->known[i].id==view.id)memcpy(s->known[i].view.poolUuid,uuid.value,16);
            }
            IOLockUnlock(s->surfaceLock);''','associate Dbuf pool UUID with its owned lookup')
    host=host[:marker]+reply
    host=replace(host,'            if (surface) { s->replySurface = view; memcpy(s->replyUuid, uuid.value, 16); }',
        '            retiredReply.swap(s->replySurface.lookupLease);\n            s->replySurface={};\n            if(surface){s->replySurface=view;memcpy(s->replyUuid,uuid.value,16);}',
        'reply replacement detaches its old lease under session lock, releases after client list unlock')
    host=replace(host,'void forgetSurfaces(Session *s, const uint8_t (*uuids)[16], unsigned count) {',r'''void forgetSurfaces(Session *s, const uint8_t (*uuids)[16], unsigned count) {
    // Dfub returns ownership to the pool. Remove only these cache holds;
    // in-flight Iris mappings retain their lease until successful unmap.
    B5qLookupLease retired[sizeof(s->known)/sizeof(s->known[0])+1];unsigned used=0;
    IOLockLock(s->surfaceLock);
    for(unsigned u=0;u<count;u++){
        for(unsigned i=0;i<s->knownCount;i++)if(s->known[i].id&&!memcmp(s->known[i].view.poolUuid,uuids[u],16)){
            retired[used++].swap(s->known[i].view.lookupLease);s->known[i]={};
        }
    }
    IOLockUnlock(s->surfaceLock);
    IOLockLock(s->lock);
    for(unsigned u=0;u<count;u++)if(s->replyHasSurface&&!memcmp(s->replyUuid,uuids[u],16)){
        retired[used++].swap(s->replySurface.lookupLease);s->replySurface={};s->replyHasSurface=false;break;
    }
    IOLockUnlock(s->lock);
    for(unsigned i=0;i<used;i++)retired[i].reset();''','cache and reply use separate gates; all IOKit releases happen after unlocking')
    host=replace(host,'bool hostRequest(Session *s, Writer &w, const uint8_t *buffer, uint64_t request) {',
        'bool hostRequest(Session *s, Writer &w, const uint8_t *buffer, uint64_t request) {\n    B5qLookupLease retiredReply;', 'request owns deferred reply release')
    host=replace(host,'    s->replyHasSurface = false;',
        '    retiredReply.swap(s->replySurface.lookupLease);\n    s->replySurface={};\n    s->replyHasSurface = false;', 'request reset transfers old reply without releasing under lock')
    host=replace(host,'    if (!sendToGuest(s->client, w, buffer)) return false;',
        '    retiredReply.reset();\n    if (!sendToGuest(s->client, w, buffer)) return false;', 'request releases detached reply after unlocking')
    clear=r'''// Called after worker/DMA teardown. Registry callbacks run outside session locks.
void b5qClearSurfaces(Session *s){
    B5qLookupLease retired[sizeof(s->known)/sizeof(s->known[0])+sizeof(s->frames)/sizeof(s->frames[0])+1];unsigned used=0;
    IOLockLock(s->surfaceLock);
    IOUserClient *client=s->surfaces;s->surfaces=nullptr;
    for(unsigned i=0;i<s->knownCount;i++){retired[used++].swap(s->known[i].view.lookupLease);s->known[i]={};}
    s->knownCount=0;IOLockUnlock(s->surfaceLock);
    IOLockLock(s->lock);
    retired[used++].swap(s->replySurface.lookupLease);s->replySurface={};s->replyHasSurface=false;
    for(auto &frame:s->frames){retired[used++].swap(frame.view.lookupLease);frame.view={};}
    IOLockUnlock(s->lock);
    for(unsigned i=0;i<used;i++)retired[i].reset();
    if(client){client->clientClose();client->release();}
}
'''
    host=replace(host,'void teardown(Session *s) {',clear+'\nvoid teardown(Session *s) {', 'session cleanup also retires handles outside its gates')
    old='''    if (s->surfaces) {
        IOLockLock(s->surfaceLock);
        s->surfaces->clientClose();
        OSSafeReleaseNULL(s->surfaces);
        s->knownCount = 0;
        IOLockUnlock(s->surfaceLock);
    }'''
    host=replace(host,old,'    b5qClearSurfaces(s);','clear cache/reply/frame leases after worker stop without locked clientClose')
    host=replace(host,'void retireFrame(Session *s, Session::Frame *f) {',
        'void retireFrame(Session *s, Session::Frame *f) {\n    B5qLookupLease retired;', 'encoder retirement owns detached handle')
    host=replace(host,'    f->frame = INT64_MIN;',
        '    f->frame = INT64_MIN;\n    retired.swap(f->view.lookupLease);f->view={};', 'retired encoder frame releases lease after unlocking')
    host=replace(host,'        Session::Frame f = s->frames[s->frameTail % 64];',
        '        Session::Frame f = s->frames[s->frameTail % 64];\n        s->frames[s->frameTail % 64].view={};','drained encoder frame releases ring lease')
    host=replace(host,'        if (f.frame == INT64_MIN) continue;',
        '        if(f.frame==INT64_MIN){IOLockUnlock(s->lock);f.view={};IOLockLock(s->lock);continue;}',
        'empty encoder drain frame releases its last copy outside the gate')
    host=replace(host,'        emitEncoded(s, f, nullptr, 0, false, -12911);',
        '        emitEncoded(s, f, nullptr, 0, false, -12911);\n        f.view={};',
        'encoder drain drops its temporary surface before relocking')
    details=r'''    static uint32_t typedCount[2];
    if(h.type==cc("dcap")||h.type==cc("dsts")){
        const unsigned which=h.type==cc("dsts"),t=__atomic_add_fetch(&typedCount[which],1,__ATOMIC_RELAXED);
        if(t<=16 && message && bytes>=HeaderBytes){
            int32_t version=0,codec=0;const bool haveVersion=paramS32(message,bytes,cc(",ver"),version),haveCodec=paramS32(message,bytes,cc(",cod"),codec);
            IOLog("B5qVideo: request-details type=%s version_valid=%u version=%d codec_valid=%u codec=%08x bytes=%u count=%u\n",which?"dsts":"dcap",haveVersion,version,haveCodec,codec,bytes,t);
            Param fds;
            if(which && param(message,bytes,cc(",fds"),fds)){
                // Fixed ImageDescription size/type only; no private payload.
                IOLog("B5qVideo: tile-format type=%08x bytes=%u header_size=%u header_codec=%08x header_valid=%u\n",
                    fds.type,fds.size,fds.size>=4?be32(fds.value):0,fds.size>=8?be32(fds.value+4):0,fds.size>=8);
            }
        }
    }
'''
    host=replace(host,'    static uint32_t count;\n    const uint32_t n=__atomic_add_fetch(&count,1,__ATOMIC_RELAXED);',details+'    static uint32_t count;\n    const uint32_t n=__atomic_add_fetch(&count,1,__ATOMIC_RELAXED);','typed protocol evidence')
    host=replace(host,'    case cc("dsta"): {',r'''    case cc("dsts"):
        // 26C5035r native host at197207394 returns-0x31ee when the
        // decoder lacks the StartTileSession callback. Iris exposes full
        // frames, not the tile-coordinate contract; return that exact
        // unsupported-callback result, never a fabricated success.
        b5qUnknownMessage(h,m,n);
        replyStatus(c,h,s?-12782:-12903);break;
    case cc("dsta"): {''','native unsupported tile callback reply')
    host=replace(host,'                surface = s->surfaces && !s->holder && lookupSurface(s->surfaces, surfaces[0], view);',
        '                if(!s->holder)s->holder=processSurfaceClient(c->pid);\n                surface=s->surfaces&&s->holder&&lookupSurface(s->surfaces,surfaces[0],view,s->holder);', 'decoder shares mainline encoder task-owned Mach-port lookup')
    host=replace(host,'''                if (!surface && s->surfaces) {
                    if (!s->holder) s->holder = processSurfaceClient(c->pid);
                    surface = s->holder && lookupSurface(s->surfaces, surfaces[0], view, s->holder);
                }''','''                if(!surface&&s->surfaces)surface=lookupSurface(s->surfaces,surfaces[0],view);''',
        'retain permitted ID fallback when no task-owned Mach port is available')
    protocol=r'''// macOS26C5035r19733f124: dcan(,fds) -> ,can=s32.
void b5qFormatQuery(Client *c,Session *s,const Header &h,const uint8_t *m,uint32_t n){
    uint8_t buffer[192];Writer w(buffer,sizeof buffer);w.header(h.type,FlagReply,h.uuid,h.request);
    if(h.type==cc("dcap")){
        // No additional capability dictionary is advertised by this Iris backend.
        // The macOS guest treats an absent ,dca as no extra capabilities.
        w.s32(cc(",err"),0);
    }else{
        Param fds;ImageDescription d;
        bool can=s&&param(m,n,cc(",fds"),fds)&&imageDescription(fds.value,fds.size,d)&&decodableFormat(d)&&
            d.codec==s->codec;
        // Only accept a format already represented by the live session. New
        // dimensions/configuration must reopen through the normal dsta path.
        if(can){
            Param old;ImageDescription previous;
            can=s->startMessage&&param(s->startMessage,s->startSize,cc(",fds"),old)&&imageDescription(old.value,old.size,previous)&&
                d.width==s->width&&d.height==s->height&&d.extensionsSize==previous.extensionsSize&&
                !memcmp(d.extensions,previous.extensions,d.extensionsSize);
        }
        w.s32(cc(",can"),can?1:0);w.s32(cc(",err"),s?0:-12903);
    }
    sendToGuest(c,w,buffer);
}
'''
    host=replace(host,'int vt_host_message(void *host,',protocol+'\nint vt_host_message(void *host,','native format-query replies')
    host=replace(host,'    case cc("decs"): decoderList(c, h); break;',
        '    case cc("dcap"): case cc("dcan"): b5qFormatQuery(c,s,h,m,n);break;\n    case cc("decs"): decoderList(c, h); break;', 'handle capability and compatibility messages explicitly')
    # 26C5035r IOSurface sMethodDescs:2=write lock,3=unlock,16=use count.
    # Trap2/3 are user-pointer entry points; use their real structure methods
    # from kernel context instead (12-byte input,0xc68/4-byte output).
    writes=r"""
IOUserClient *b5qSurfaceClient(Session *s,const SurfaceView &view){
    return view.lookupLease.client()?view.lookupLease.client():s->surfaces;
}
bool b5qSurfaceEnd(IOUserClient *,uint32_t);
bool b5qSurfaceBegin(IOUserClient *client,uint32_t id,IOReturn *error=nullptr){
    uint64_t input=id,users=0;
    auto refuse=[&](const char *step,unsigned selector,IOReturn status){
        if(error)*error=status;
        static uint32_t failures;const unsigned n=__atomic_add_fetch(&failures,1,__ATOMIC_RELAXED);
        if(n<=8||!(n%1024))IOLog("B5qVideo: surface-write-failed step=%s selector=%u status=%x users=%llu id=%u failures=%u\n",step,selector,status,users,id,n);
        return false;
    };
    if(!client||!id)return refuse("client",2,kIOReturnBadArgument);
    const IOReturn counted=surfaceMethod(client,16,&input,1,&users,1,nullptr,0);
    if(counted!=kIOReturnSuccess)return refuse("use-count",16,counted);
    // CoreVideo marks a pool buffer in use when it lends it to Dbuf.
    // Its own producer hold (and VT's transfer hold) are legitimate here.
    // Ownership comes from Dbuf, not an invented global-use-count==0 rule.
    // CoreVideo's pool eligibility and Metal's per-CB uses exclude consumers.
    uint32_t lockData[3]={id,0,0}; // verified {id,options,pad}; writer options=0
    void *result=IOMallocZero(LockResultBytes);if(!result)return refuse("result",2,kIOReturnNoMemory);
    IOExternalMethodArguments args={};args.version=kIOExternalMethodArgumentsCurrentVersion;args.selector=2;
    args.structureInput=lockData;args.structureInputSize=sizeof lockData;
    args.structureOutput=result;args.structureOutputSize=LockResultBytes;
    auto *typed=OSDynamicCast(IOUserClient2022,client);
    const IOReturn status=typed?typed->externalMethod(2,reinterpret_cast<IOExternalMethodArgumentsOpaque *>(&args)):
        b5q_iris_call_external(client,2,&args);
    IOFree(result,LockResultBytes);
    if(status!=kIOReturnSuccess)return refuse("lock",2,status);
    if(error)*error=kIOReturnSuccess;
    static uint32_t accepted;const unsigned n=__atomic_add_fetch(&accepted,1,__ATOMIC_RELAXED);
    if(n<=3)IOLog("B5qVideo: surface-write-begin selector=2 status=0 users=%llu id=%u\n",users,id);
    return true;
}
bool b5qSurfaceEnd(IOUserClient *client,uint32_t id){
    uint32_t input[3]={id,0,0},seed=0;
    IOExternalMethodArguments args={};args.version=kIOExternalMethodArgumentsCurrentVersion;args.selector=3;
    args.structureInput=input;args.structureInputSize=sizeof input;
    args.structureOutput=&seed;args.structureOutputSize=sizeof seed;
    auto *typed=OSDynamicCast(IOUserClient2022,client);
    const IOReturn status=typed?typed->externalMethod(3,reinterpret_cast<IOExternalMethodArgumentsOpaque *>(&args)):
        b5q_iris_call_external(client,3,&args);
    static uint32_t completed,failures;
    const uint32_t count=status?__atomic_add_fetch(&failures,1,__ATOMIC_RELAXED):__atomic_add_fetch(&completed,1,__ATOMIC_RELAXED);
    if(count<=3||(!status&&!(count%2048)))IOLog("B5qVideo: surface-write selector=3 id=%u seed=%u status=%x completed=%u failures=%u\n",id,seed,status,completed,failures);
    return status==kIOReturnSuccess;
}
"""
    # The callbacks need Session's complete type; define before direct/copy
    # output code, not in the IOSurface ABI declarations above Session.
    host=replace(host,'void pixelBufferAttributes(Session *s);',writes+'\nvoid pixelBufferAttributes(Session *s);','surface writer ABI')
    host=replace(host,'void unmapBuffer(Session *s, Mapped &m) {',
        'bool b5qSurfaceEnd(IOUserClient *,uint32_t);\nvoid unmapBuffer(Session *s, Mapped &m) {\n    if(m.writeClient){b5qSurfaceEnd(m.writeClient,m.surfaceId);OSSafeReleaseNULL(m.writeClient);m.surfaceId=0;}','all session cleanup balances writer')
    host=replace(host,'    uint64_t length = 0;','    uint32_t surfaceId=0;IOUserClient *writeClient=nullptr;\n    uint64_t length = 0;','direct writer ownership')
    host=replace(host,'    // The device writes the pages by DMA,',r"""    IOUserClient *writer=b5qSurfaceClient(s,view);
    IOReturn writeError=kIOReturnSuccess;
    if(!b5qSurfaceBegin(writer,view.id,&writeError)){
        m.memory=nullptr;memory->complete();memory->release();m.lookupLease.reset();
        forgetSurfaces(s,&uuid,1);s->allocationError=-12904;return false;
    }
    m.surfaceId=view.id;m.writeClient=writer;writer->retain();
    // The device writes the pages by DMA,""",'never queue a consumer-owned surface')
    host=replace(host,'void giveSurfacesBack(Session *s) {',r"""void giveSurfacesBack(Session *s) {
    for(auto &m:s->capture)if(m.writeClient){b5qSurfaceEnd(m.writeClient,m.surfaceId);OSSafeReleaseNULL(m.writeClient);m.surfaceId=0;}
""",'unused surfaces unlock before Dfub')
    host=replace(host,'void dropSurface(Mapped &m) {',r"""void dropSurface(Mapped &m) {
    if(m.writeClient){b5qSurfaceEnd(m.writeClient,m.surfaceId);OSSafeReleaseNULL(m.writeClient);m.surfaceId=0;}
""",'cancelled DMA surface balances write lock')
    host=replace(host,'        const bool sync = syncFrame(s, frame);\n        const uint64_t request',r"""        // Write lock already advanced seed. DQBUF/cache visibility and
        // unlock must complete before Demt makes the frame consumable.
        const bool published=buffer.writeClient&&b5qSurfaceEnd(buffer.writeClient,buffer.surfaceId);
        if(!published){s->allocationError=-12904;return true;}
        OSSafeReleaseNULL(buffer.writeClient);buffer.surfaceId=0;
        const bool sync = syncFrame(s, frame);
        const uint64_t request""",'publish DMA pixels before delivery')
    host=replace(host,'void copyFrame(Session *s, const Mapped &from, const SurfaceView &to) {','bool copyFrame(Session *s, const Mapped &from, const SurfaceView &to) {','copy reports real writer errors')
    host=replace(host,'failed(60, 0); return; }','failed(60, 0); return false; }','copy allocation error result')
    host=replace(host,'    if (!surface) failed(61, 0);\n    if (surface) {',r"""    IOUserClient *writer=b5qSurfaceClient(s,to);
    IOReturn writeError=surface?kIOReturnSuccess:kIOReturnNoMemory;
    const bool locked=surface&&b5qSurfaceBegin(writer,to.id,&writeError);
    if(!locked)failed(61,writeError);
    if(locked){""",'copy writer begins before CPU stores')
    host=replace(host,'    OSSafeReleaseNULL(map);\n    memory->complete();\n    memory->release();\n}',r"""    if(locked)memory->performOperation(kIOMemoryIncoherentIOFlush,0,to.size);
    const bool published=locked&&b5qSurfaceEnd(writer,to.id);
    OSSafeReleaseNULL(map);
    memory->complete();memory->release();return published;
}""",'CPU visibility then seed before Demt')
    host=replace(host,'        copyFrame(s, buffer, surface);','        if(!copyFrame(s,buffer,surface)){forgetSurfaces(s,&pixelBuffer,1);s->allocationError=-12904;return false;}','writer failure terminates once instead of endless Dbuf/Dfub churn')
    host=replace(host,'    const bool direct = setUpDirect(s);','    const bool direct=setUpDirect(s);\n    if(s->allocationError)return false;','writer failure never silently allocates a full copying queue')
    host=replace(host,'                handedOver = emitFrame(s, e.index, e.sec, e.bytesused);',
        '                handedOver = emitFrame(s, e.index, e.sec, e.bytesused);\n                if(s->allocationError)continue;',
        'terminal publish error keeps current frame outstanding for the error reply and never requeues DMA')
    host=replace(host,'if (!s->capture[i].memory && !takeSurface(s, i)) { failed(82, int32_t(i)); continue; }',
        'if (!s->capture[i].memory && !takeSurface(s, i)) { failed(82, int32_t(i)); if(s->allocationError)break; continue; }',
        'stop Dbuf acquisition immediately after a terminal writer error')
    (out/'VtHost.cpp').write_text(host)
    header=(iris/'include/QcomIrisDevice.h').read_text()
    header=replace(header,'    IOMemoryMap *map;','    IOMemoryMap *map;\n    uint64_t clientBytes; /* bounded client plane length, distinct from rounded pool extent */','logical bounds')
    (out/'QcomIrisDevice.h').write_text(header)
    lock=json.loads((iris/'tools/source-lock.json').read_text())['linux']
    for path,digest in lock['files'].items():
        p=out/'linux'/path
        if not p.exists()or hashlib.sha256(p.read_bytes()).hexdigest()!=digest:
            if not fetch:raise ValueError('Missing pinned Iris file '+path)
            data=pinned_linux(lock,path)
            if hashlib.sha256(data).hexdigest()!=digest:raise ValueError('Iris dependency SHA mismatch: '+path)
            p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    linux=out/'linux/drivers/media/platform/qcom/iris'
    c=sorted((iris/'src').glob('*.c'))
    sources=[destination,out/'IrisMedia.cpp',package/'VideoToolboxProbe.cpp',out/'VtHost.cpp',
        iris/'kernel/VtParavirt.cpp',*c,linux/'iris_vpu_buffer.c',soc/'Sm8550VideoCc.c']
    (out/'sources.json').write_text(json.dumps(dict(reference_revision=REVISION,hardware_verified=False,
        source_sha256={str(p):hashlib.sha256(p.read_bytes()).hexdigest()for p in sources},
        excluded=['Sm8550AppsSmmu.c'],
        memory='UEFI-owned single VIDEO CB; upstream pageable/scatter allocations and ArmSmmu4KLive; no fixed video pool'),indent=2)+'\n')
    return sources,[out,soc.parent/'ArmSmmu4K',iris/'include',iris/'kernel',iris/'shim',linux,soc,package]
