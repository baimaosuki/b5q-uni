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
    dispatch_data_t data=dispatch_data_create(bytes,length,nullptr,DISPATCH_DATA_DESTRUCTOR_DEFAULT);
    NSError *error=nil;
    id<MTLDevice> device=(__bridge id<MTLDevice>)b5qScanoutDevice;
    id library=[device newLibraryWithData:data error:&error];
    if(!library)nm_v2_diag_logf("b5q scanout library failed: %s",error.description.UTF8String);
    return library;
}
#include "AdrenoMetal/GpuScanoutClient.h"
static void (*b5qOriginalPixelFormatSetter)(id,SEL,NSUInteger);
static void b5qPixelFormatSetter(id layer,SEL cmd,NSUInteger requested) {
    id device=((id(*)(id,SEL))objc_msgSend)(layer,sel_registerName("device"));
    SEL cap=sel_registerName("supportsExtendedXR10Formats");
    const bool extended=!device || ![device respondsToSelector:cap] || ((BOOL(*)(id,SEL))objc_msgSend)(device,cap);
    NSUInteger format=requested;
    if(!extended && (format==550||format==552||format==553||format==554||format==555))format=80;
    if(format!=requested){static std::atomic<unsigned> count{0};unsigned n=++count;
        if(n<=16 || !(n%1024))nm_v2_diag_logf("native-metal: SDR layer format %lu -> %lu",(unsigned long)requested,(unsigned long)format);}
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
    if(!device || strcmp(getprogname(),"WindowServer"))return;
    static dispatch_once_t once;
    dispatch_once(&once,^{
        IOObjectRetain(port);
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE,0),^{
            @autoreleasepool {
                struct Link {
                    io_connect_t connection=0;uint32_t selector=UINT32_MAX;
                    uint64_t address=0,length=0;
                    ~Link(){if(address)IOConnectUnmapMemory64(connection,0x5343,mach_task_self(),address);if(connection)IOServiceClose(connection);}
                    int call(uint32_t method,const void *in,size_t bytes,void *out,size_t count) {
                        uint8_t buffer[512];if(bytes>sizeof(buffer)-8)return kIOReturnBadArgument;
                        uint32_t header[2]={0x4e544e4c,0x7000+method};memcpy(buffer,header,8);
                        if(bytes)memcpy(buffer+8,in,bytes);
                        size_t size=count;
                        return IOConnectCallStructMethod(connection,selector,buffer,bytes+8,out,out?&size:nullptr);
                    }
                } link;
                kern_return_t status=IOServiceOpen(port,mach_task_self(),0x4148,&link.connection);
                IOObjectRelease(port);
                if(status){nm_v2_diag_logf("b5q scanout open failed: %x",status);return;}
                const uint32_t probe[2]={0x4e544e4c,UINT32_MAX};
                for(uint32_t i=0;i<256;++i)if(!IOConnectCallStructMethod(link.connection,i,probe,sizeof(probe),nullptr,nullptr)){link.selector=i;break;}
                if(link.selector==UINT32_MAX){nm_v2_diag_logf("b5q scanout tunnel unavailable");return;}
                b5qScanoutDevice=(__bridge void *)device;
                gpuscanout::Stats stats={};
                gpuscanout::Transport transport={&link,
                    [](void *p,uint32_t m,const void *i,size_t n,void *o,size_t z)->int{return static_cast<Link*>(p)->call(m,i,n,o,z);},
                    [](void *p,uint64_t *a,uint64_t *n)->int{auto &l=*static_cast<Link*>(p);
                        int r=IOConnectMapMemory64(l.connection,0x5343,mach_task_self(),&l.address,&l.length,0x101);
                        *a=l.address;*n=l.length;return r;},
                    [](void *,uint32_t) {}};
                {gpuscanout::Client client;
                 if(client.open(device,transport,&stats)){
                     nm_v2_diag_logf("b5q scanout serving V2");
                     while(true){@autoreleasepool{if(!client.serveOne(500))break;}}
                 }
                 nm_v2_diag_logf("b5q scanout stopped step=%u error=%x frames=%llu failures=%llu",stats.step,stats.error,
                     (unsigned long long)stats.frames,(unsigned long long)stats.failures);}
                b5qScanoutDevice=nullptr;
            }
        });
    });
}
