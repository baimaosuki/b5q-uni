// SPDX-License-Identifier: MIT
// Board glue only: reuse the existing Metal scanout presenter and AIR shader.
#pragma once
#include <IOKit/IOKitLib.h>
#include <dispatch/dispatch.h>
#include "B5qScanoutAir.h"
static thread_local void *b5qScanoutDevice;
extern "C" const void *nmb_scanout_convert_air(size_t *length) {
    *length=sizeof(b5qScanoutAir);return b5qScanoutAir;
}
extern "C" id native_bridge_metal_library_with_air(const void *bytes,size_t length) {
    if(!bytes || !length || !b5qScanoutDevice)return nil;
    dispatch_data_t data=dispatch_data_create(bytes,length,nullptr,DISPATCH_DATA_DESTRUCTOR_DEFAULT);
    NSError *error=nil;
    id<MTLDevice> device=(__bridge id<MTLDevice>)b5qScanoutDevice;
    id library=[device newLibraryWithData:data error:&error];
    if(!library){
        const char *errText=(error && error.description.UTF8String)?error.description.UTF8String:"none";
        nm_v2_oslog_err("b5q scanout library failed: %s",errText);
        nm_v2_diag_logf("b5q scanout library failed: %s",errText);
    }
    return library;
}
#include "AdrenoMetal/GpuScanoutClient.h"
static void (*b5qOriginalPixelFormatSetter)(id,SEL,NSUInteger);
static inline NSUInteger b5qSdrPixelFormat(NSUInteger requested,bool hasDevice,bool responds,bool supportsExtended) {
    const bool extended=hasDevice && responds && supportsExtended;
    if(!extended && (requested==550||requested==552||requested==553||requested==554||requested==555))return 80;
    return requested;
}
static void b5qPixelFormatSetter(id layer,SEL cmd,NSUInteger requested) {
    id device=((id(*)(id,SEL))objc_msgSend)(layer,sel_registerName("device"));
    SEL cap=sel_registerName("supportsExtendedXR10Formats");
    const bool responds=device && [device respondsToSelector:cap];
    const bool supportsExtended=responds && ((BOOL(*)(id,SEL))objc_msgSend)(device,cap)!=NO;
    const NSUInteger format=b5qSdrPixelFormat(requested,device!=nil,responds,supportsExtended);
    if(format!=requested){
        static std::atomic<unsigned> count{0};
        const unsigned n=++count;
        if(n<=16 || !(n%1024)){
            nm_v2_diag_logf("native-metal: SDR layer format %lu -> %lu count=%u",(unsigned long)requested,(unsigned long)format,n);
            os_log(nm_v2_os_log(),"native-metal: SDR layer format %lu -> %lu count=%u",(unsigned long)requested,(unsigned long)format,n);
        }
    }
    b5qOriginalPixelFormatSetter(layer,cmd,format);
}
static void b5qStartMetalV2(io_service_t port,id<MTLDevice> device) {
    static dispatch_once_t formats;
    dispatch_once(&formats,^{
        (void)dlopen("/System/Library/Frameworks/QuartzCore.framework/QuartzCore",RTLD_LAZY|RTLD_LOCAL);
        Class cls=objc_getClass("CAMetalLayer");
        Method m=cls?class_getInstanceMethod(cls,sel_registerName("setPixelFormat:")):nullptr;
        if(m){b5qOriginalPixelFormatSetter=(void(*)(id,SEL,NSUInteger))method_getImplementation(m);
            method_setImplementation(m,(IMP)b5qPixelFormatSetter);}
    });
    // Only WindowServer owns the physical framebuffer; ordinary applications
    // must not open another presenter or consume the same WAIT_SWAP stream.
    const char *prog=getprogname();
    if(!device || !prog || strcmp(prog,"WindowServer"))return;
    static dispatch_once_t once;
    dispatch_once(&once,^{
        IOObjectRetain(port);
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE,0),^{
            @autoreleasepool {
                struct PortGuard {
                    io_service_t port;
                    explicit PortGuard(io_service_t p):port(p){}
                    ~PortGuard(){if(port)IOObjectRelease(port);}
                } portGuard(port);
                struct Link {
                    io_connect_t connection=0;uint32_t selector=UINT32_MAX;
                    uint64_t address=0,length=0;
                    ~Link(){if(address)IOConnectUnmapMemory64(connection,0x5343,mach_task_self(),address);if(connection)IOServiceClose(connection);}
                    int call(uint32_t method,const void *in,size_t bytes,void *out,size_t count) {
                        uint8_t buffer[512];if(bytes>sizeof(buffer)-8)return kIOReturnBadArgument;
                        uint32_t header[2]={0x4e544e4c,0x7000+method};memcpy(buffer,header,8);
                        if(bytes)memcpy(buffer+8,in,bytes);
                        size_t size=count;
                        const kern_return_t r=IOConnectCallStructMethod(connection,selector,buffer,bytes+8,out,out?&size:nullptr);
                        if(!r && out && size!=count)return kIOReturnUnderrun;
                        return r;
                    }
                };
                constexpr unsigned kMaxStartupAttempts=30;
                b5qScanoutDevice=(__bridge void *)device;
                for(unsigned attempt=0;attempt<kMaxStartupAttempts;++attempt){
                    bool retry=false;
                    @try {
                        Link link;
                        const kern_return_t status=IOServiceOpen(portGuard.port,mach_task_self(),0x4148,&link.connection);
                        if(status){
                            if(attempt==0 || attempt+1==kMaxStartupAttempts){
                                nm_v2_oslog_err("b5q scanout open failed attempt=%u status=0x%x",attempt+1,(unsigned)status);
                                nm_v2_diag_logf("b5q scanout open failed attempt=%u status=0x%x",attempt+1,(unsigned)status);
                            }
                            retry=true;
                        } else {
                            const uint32_t probe[2]={0x4e544e4c,UINT32_MAX};
                            for(uint32_t i=0;i<256;++i)if(!IOConnectCallStructMethod(link.connection,i,probe,sizeof(probe),nullptr,nullptr)){link.selector=i;break;}
                            if(link.selector==UINT32_MAX){
                                if(attempt==0 || attempt+1==kMaxStartupAttempts){
                                    nm_v2_oslog_err("b5q scanout tunnel unavailable attempt=%u",attempt+1);
                                    nm_v2_diag_logf("b5q scanout tunnel unavailable attempt=%u",attempt+1);
                                }
                                retry=true;
                            } else {
                                gpuscanout::Stats stats={};
                                gpuscanout::Transport transport={&link,
                                    [](void *p,uint32_t m,const void *i,size_t n,void *o,size_t z)->int{return static_cast<Link*>(p)->call(m,i,n,o,z);},
                                    [](void *p,uint64_t *a,uint64_t *n)->int{auto &l=*static_cast<Link*>(p);
                                        const int r=IOConnectMapMemory64(l.connection,0x5343,mach_task_self(),&l.address,&l.length,0x101);
                                        *a=l.address;*n=l.length;return r;},
                                    [](void *,uint32_t) {}};
                                bool opened=false;
                                {
                                    gpuscanout::Client client;
                                    opened=client.open(device,transport,&stats);
                                    if(opened){
                                        os_log(nm_v2_os_log(),"b5q scanout serving V2 attempt=%u",attempt+1);
                                        nm_v2_diag_logf("b5q scanout serving V2 attempt=%u",attempt+1);
                                        while(true){@autoreleasepool{if(!client.serveOne(500))break;}}
                                    }
                                }
                                if(opened){
                                    os_log(nm_v2_os_log(),"b5q scanout stopped step=%d error=0x%x frames=%llu failures=%llu",
                                        stats.step,(unsigned)stats.error,(unsigned long long)stats.frames,(unsigned long long)stats.failures);
                                    nm_v2_diag_logf("b5q scanout stopped step=%d error=0x%x frames=%llu failures=%llu",
                                        stats.step,(unsigned)stats.error,(unsigned long long)stats.frames,(unsigned long long)stats.failures);
                                    break;
                                }
                                if(attempt==0 || attempt+1==kMaxStartupAttempts){
                                    nm_v2_oslog_err("b5q scanout startup failed attempt=%u step=%d error=0x%x",
                                        attempt+1,stats.step,(unsigned)stats.error);
                                    nm_v2_diag_logf("b5q scanout startup failed attempt=%u step=%d error=0x%x",
                                        attempt+1,stats.step,(unsigned)stats.error);
                                }
                                retry=true;
                            }
                        }
                    } @catch (NSException *ex) {
                        const char *exName=(ex && ex.name.UTF8String)?ex.name.UTF8String:"unknown";
                        const char *exReason=(ex && ex.reason.UTF8String)?ex.reason.UTF8String:"none";
                        nm_v2_oslog_err("b5q scanout exception attempt=%u name=%s reason=%s",attempt+1,exName,exReason);
                        nm_v2_diag_logf("b5q scanout exception attempt=%u name=%s reason=%s",attempt+1,exName,exReason);
                        break;
                    }
                    if(!retry)break;
                    if(attempt+1<kMaxStartupAttempts)usleep(500000);
                }
                b5qScanoutDevice=nullptr;
            }
        });
    });
}
