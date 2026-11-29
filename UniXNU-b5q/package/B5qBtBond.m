// SPDX-License-Identifier: MIT
// Preserve Apple's native opaque v5 CBNVRAMDevice serializer/parser and
// normal signature/permission handling. Only its absent NVRAM store changes.
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#include "B5qBtRootKeys.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>

static id (*nativeRead)(id,SEL,unsigned,NSError **);
static BOOL (*nativeWrite)(id,SEL,id,unsigned,NSError **);
static void (*nativeDelete)(id,SEL);
static id (*serialize)(id,SEL,id,unsigned,NSError **);
static id (*parse)(id,SEL,id,NSError **);
static void report(const char *stage,int result,size_t count) {
    static unsigned reports;
    unsigned n=__atomic_add_fetch(&reports,1u,__ATOMIC_RELAXED);
    if(n<=16||!(n&1023))NSLog([NSString stringWithUTF8String:"B5qBluetooth: bond-store %s result=%d bytes=%lu count=%u"],stage,result,(unsigned long)count,n);
}
static BOOL storeError(NSError **error,int code) {
    if(error)*error=[NSError errorWithDomain:NSPOSIXErrorDomain code:code userInfo:nil];
    return NO;
}
static id readDevices(id self,SEL cmd,unsigned flags,NSError **error) {
    unsigned char *bytes=calloc(1,65536);if(!bytes)return nativeRead(self,cmd,flags,error);
    size_t length=0;int rc=b5q_bt_bond_read(bytes,65536,&length);
    id result=nil;
    if(!rc) {
        if(error)*error=nil;
        // Empty is an intentional tombstone, not fallback to stale NVRAM.
        if(!length)result=[NSArray array];
        else result=parse(self,sel_registerName("readDevicesWithV5Data:error:"),[NSData dataWithBytes:bytes length:length],error);
    }
    memset(bytes,0,65536);free(bytes);report("read",rc,length);
    if(rc==ENOENT)return nativeRead(self,cmd,flags,error);
    if(rc)storeError(error,rc);
    return result;
}
static BOOL writeDevices(id self,SEL cmd,id devices,unsigned flags,NSError **error) {
    (void)cmd;
    // The original writeWithDevices already chooses this serializer when
    // legacy-UHE flags are absent (0x1002a1298..133c). It contains bond keys.
    NSData *data=serialize(self,sel_registerName("v5DataWithDevices:flags:error:"),devices,flags,error);
    if(![data isKindOfClass:[NSData class]]||data.length>65536)return NO;
    int rc=b5q_bt_bond_write(data.bytes,data.length);report("write",rc,data.length);
    return rc?storeError(error,rc):YES;
}
static void deleteDevices(id self,SEL cmd) {
    // Commit deletion before attempting the optional native store. A later
    // boot must never resurrect an intentionally forgotten keyboard.
    int rc=b5q_bt_bond_write(NULL,0);report("delete",rc,0);
    if(rc)return;
    nativeDelete(self,cmd);
}
static BOOL signature(Method m,unsigned count,const char *ret) {
    char type[32]={};if(!m||method_getNumberOfArguments(m)!=count)return NO;
    method_getReturnType(m,type,sizeof type);return type[0]&&strchr(ret,type[0]);
}
static BOOL argument(Method m,unsigned index,const char *allowed) {
    char type[64]={};method_getArgumentType(m,index,type,sizeof type);
    const char *p=type;while(*p&&strchr("rnNoORV",*p))++p;
    return *p&&strchr(allowed,*p);
}
void b5q_bt_bond_install(void) {
    static unsigned installed;
    if(__atomic_exchange_n(&installed,1u,__ATOMIC_ACQ_REL))return;
    Class cls=objc_getClass("CBNVRAMManager");
    Method r=class_getClassMethod(cls,sel_registerName("readDevicesWithFlags:error:"));
    Method w=class_getClassMethod(cls,sel_registerName("writeWithDevices:flags:error:"));
    Method d=class_getClassMethod(cls,sel_registerName("deleteDevices"));
    Method s=class_getClassMethod(cls,sel_registerName("v5DataWithDevices:flags:error:"));
    Method p=class_getClassMethod(cls,sel_registerName("readDevicesWithV5Data:error:"));
    if(!signature(r,4,"@")||!signature(w,5,"Bc")||!signature(s,5,"@")||!signature(p,4,"@")||!signature(d,2,"v")||
       !argument(r,2,"I")||!argument(r,3,"^")||
       !argument(w,2,"@")||!argument(w,3,"I")||!argument(w,4,"^")||
       !argument(s,2,"@")||!argument(s,3,"I")||!argument(s,4,"^")||
       !argument(p,2,"@")||!argument(p,3,"^")) {
        report("ABI-mismatch",EINVAL,0);return;
    }
    serialize=(void*)method_getImplementation(s);parse=(void*)method_getImplementation(p);
    nativeRead=(void*)method_getImplementation(r);
    nativeWrite=(void*)method_getImplementation(w);
    nativeDelete=(void*)method_getImplementation(d);
    method_setImplementation(r,(IMP)readDevices);
    method_setImplementation(w,(IMP)writeDevices);
    method_setImplementation(d,(IMP)deleteDevices);
    (void)nativeWrite;
    report("installed-native-v5",0,0);
}
