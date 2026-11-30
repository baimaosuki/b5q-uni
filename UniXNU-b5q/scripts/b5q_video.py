"""Reuse pinned QcomIris with a retained firmware DMA pool on Samsung b5q.

No ArmSmmu4KLive/IrisMmu/Sm8550AppsSmmu implementation is selected. Client
planes use explicit bounded copies through the retained coherent pool.
"""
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
    for header in ('Sm8550AppsSmmu.h','ArmSmmu4KLive.h','QcomIrisMmu.h'):
        text=replace(text,'#include "'+header+'"\n','','remove EL1 domain header '+header)
    begin=text.index('// ---- table pages of the VPU domain:')
    end=text.index('struct Video {',begin);text=text[:begin]+text[end:]
    text=replace(text,'Window vpu, gcc, videocc, smmu, rsc;','Window vpu, gcc, videocc, rsc;','remove SMMU window')
    text=replace(text,'    struct sm8550_apps_smmu_domain domain;\n    struct qcom_iris_mmu mmu;\n    TablePages tables;\n','','remove live domain state')
    begin=text.index('uint32_t smmuRead(');end=text.index('// ---- secure world calls:',begin);text=text[:begin]+text[end:]
    for line in ('constexpr uint16_t kSids[2] = {0x1940, 0x1947};\n','constexpr unsigned kPollBudget = 1000;\n'):
        text=replace(text,line,'','remove unused domain constants')
    text=replace(text,'/sm8550/sheng/vpu30_4v.mbn','/sm8550/b5q/vpu30_4v.mbn','original Samsung VPU file')
    text=replace(text,'void fail(int step, int error) {native_video_stats[1] = error; native_video_stats[0] = -step;}',
        'void fail(int step, int error) {native_video_stats[1] = error; native_video_stats[0] = -step; IOLog("B5qVideo: stage=-%d error=%d\\n",step,error);}', 'failure evidence')
    text=replace(text,'    native_video_stats[15] = (int32_t)v.mmu.last_status;\n    native_video_stats[16] = (int32_t)(v.mmu.iova.allocated / 4096);',
        '    native_video_stats[15] = 0;\n    native_video_stats[16] = (int32_t)(b5q_video_memory_used() / 4096);','retained pool accounting')
    begin=text.index('// ---- memory for the VPU ----');end=text.index('int QcomIrisDeviceSend(',begin)
    text=text[:begin]+'''// ---- firmware-retained memory, no live EL1 SMMU operations ----
}  // namespace
bool QcomIrisDeviceReady(void) {return __atomic_load_n(&v.ready, __ATOMIC_ACQUIRE);}
IOLock *QcomIrisDeviceLock(void) {return v.lock;}
struct qcom_iris_core *QcomIrisDeviceCore(void) {return QcomIrisDeviceReady() ? &v.core : nullptr;}
int QcomIrisDeviceAllocate(uint64_t bytes,QcomIrisBuffer *b) {
    const int e=b5q_video_allocate(bytes,4096,b);
    if(!e)native_video_stats[17]=native_video_stats[17]+1;
    return e;
}
int QcomIrisDeviceMap(IOMemoryDescriptor *m,uint64_t at,uint64_t bytes,QcomIrisBuffer *b) {
    const int e=b5q_video_map(m,at,bytes,b);
    if(!e)native_video_stats[17]=native_video_stats[17]+1;
    return e;
}
void QcomIrisDeviceRelease(QcomIrisBuffer *b) {
    if(b&&b->cpu)native_video_stats[17]=native_video_stats[17]-1;
    b5q_video_release(b);
}
''' +text[end:]
    text=replace(text,'        !mapWindow(v.videocc, SM8550_VIDEO_CC_BASE, SM8550_VIDEO_CC_SIZE) || !mapWindow(v.smmu, SM8550_APPS_SMMU_BASE, SM8550_APPS_SMMU_SIZE))',
        '        !mapWindow(v.videocc, SM8550_VIDEO_CC_BASE, SM8550_VIDEO_CC_SIZE))','no apps SMMU mapping')
    begin=text.index('    // The domain: bank, ASID and slots picked,');end=text.index('    uint8_t *base = static_cast<uint8_t *>(v.uc.cpu);',begin)
    text=text[:begin]+'''    if(!b5q_video_memory_init()){fail(StDomain,-ENXIO);return false;}
    native_video_stats[0]=StDomain;
    // Firmware HFI requires a 1 MiB aligned queue/SFR region.
    const uint32_t region=qcom_iris_uc_region_size();
    if(const int error=b5q_video_allocate(region,1u<<20,&v.uc)){fail(StQueues,error);return false;}
''' +text[end:]
    text=replace(text,'    if (start() && qcom_iris_video_publish) qcom_iris_video_publish();',
        '    if (start() && qcom_iris_video_publish) {IOLog("B5qVideo: stage=ready retained-WBIS=1\\n"); qcom_iris_video_publish();}', 'observed setup success')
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
    destination=out/'VideoProbe.cpp';destination.write_text(text)
    media=(iris/'kernel/IrisMedia.cpp').read_text()
    media=replace(media,'#include "QcomIrisDevice.h"','#include "QcomIrisDevice.h"\n#include "B5qVideoMemory.h"','bounded copies')
    media=replace(media,'    if (f->error) flags |= BufFlagError;',
        '''    const bool copied=f->data_offset<=slot.length && f->data_size<=slot.length-f->data_offset &&
        b5q_video_output(&slot.map,f->data_offset,f->data_size);
    if (f->error || !copied) flags |= BufFlagError;''','copy decoded picture before delivery')
    media=replace(media,'noteBuffer(m, TypeCaptureMplane, f->index, slot, f->data_size, flags, f->timestamp);',
        'noteBuffer(m, TypeCaptureMplane, f->index, slot, copied?f->data_size:0, flags, f->timestamp);','failed copy never returns stale picture')
    media=replace(media,'if (slot.mapped && slot.memory != memory) unmapSlot(slot);',
        'if (slot.mapped && (slot.memory != memory || slot.length != need)) unmapSlot(slot);','remap resized planes')
    media=replace(media,'else if ((cacheSync(memory, b->plane.bytesused), false)) r = Einval;',
        'else if (!b5q_video_input(&slot.map,b->plane.bytesused)) r = Eio;','copy every queued bitstream')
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
    c=[p for p in sorted((iris/'src').glob('*.c'))if p.name!='IrisMmu.c']
    sources=[destination,out/'IrisMedia.cpp',package/'VideoToolboxProbe.cpp',out/'VtHost.cpp',
        iris/'kernel/VtParavirt.cpp',*c,linux/'iris_vpu_buffer.c',soc/'Sm8550VideoCc.c']
    (out/'sources.json').write_text(json.dumps(dict(reference_revision=REVISION,hardware_verified=False,
        source_sha256={str(p):hashlib.sha256(p.read_bytes()).hexdigest()for p in sources},
        excluded=['IrisMmu.c','Sm8550AppsSmmu.c','ArmSmmu4KLive'],
        memory='UEFI retained128MiBWBIS; original b5q DTS both nonsecure CBs dma-coherent; explicit client copies'),indent=2)+'\n')
    return sources,[out,iris/'include',iris/'kernel',iris/'shim',linux,soc,package]
