// SPDX-License-Identifier: MIT
// 26C5035r CoreBrightness selects VMBLControl(mode3) from IsVirtualDevice.
// Keep MobileGestalt/ADT unchanged; adapt only this daemon's control choice.
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#import <dlfcn.h>
#include <stdlib.h>
#include <string.h>

static BOOL (*originalInit)(id,SEL,long long);
static BOOL physicalControl(id self,SEL command,long long mode) {
    return originalInit(self,command,mode==3?1:mode);
}
__attribute__((constructor)) static void start(void) {
    if(strcmp(getprogname(),"corebrightnessd"))return;
    @autoreleasepool {
        if(!dlopen("/System/Library/PrivateFrameworks/CoreBrightness.framework/CoreBrightness",RTLD_NOW))return;
        Method m=class_getInstanceMethod(objc_getClass("BrightnessSystemInternal"),sel_registerName("initBLControl:"));
        char argument[16]={},result[16]={};
        if(m){method_getArgumentType(m,2,argument,sizeof argument);method_getReturnType(m,result,sizeof result);}
        if(!m||method_getNumberOfArguments(m)!=3||!argument[0]||!strchr("qQlL",argument[0])||!result[0]||!strchr("Bc",result[0])) {
            NSLog(@"B5qBacklight: control ABI mismatch; original unchanged");return;
        }
        // Publish the original before another thread can enter our adapter.
        originalInit=(void *)method_getImplementation(m);
        method_setImplementation(m,(IMP)physicalControl);
        NSLog(@"B5qBacklight: corebrightnessd physical control adapter installed");
    }
}
