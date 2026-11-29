/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#if !defined(__APPLE__)
#define _POSIX_C_SOURCE 200809L
#endif
#include "B5qBtRootKeys.h"
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#if defined(__APPLE__)
#include <ptrauth.h>
#include <os/log.h>
#endif
#ifndef B5Q_BT_KEY_DIRECTORY
#define B5Q_BT_KEY_DIRECTORY "/Library/Bluetooth"
#endif
#define KEY_FILE "b5q-bt-root-keys.bin"
#define LOCK_FILE ".b5q-bt-root-keys.lock"
enum { SLOTS=20, KEY_MAX=96, HEADER=16, SLOT_BYTES=100, FILE_BYTES=HEADER+SLOTS*SLOT_BYTES,
       NATIVE_MISSING=-65004, NATIVE_INVALID=-65001 };
static pthread_mutex_t key_lock=PTHREAD_MUTEX_INITIALIZER;
static unsigned temp_sequence;
typedef int (*read_fn)(uint32_t,void *,uint32_t,uint32_t *);
typedef int (*write_fn)(uint32_t,const void *,uint32_t);
static read_fn native_read;
static write_fn native_write;
static uint32_t key_size(uint32_t type) {
    switch(type){case 1:case 2:case 7:case 8:case 17:case 18:return 16;
    case 5:return 96;case 6:return 64;case 16:case 19:return 6;default:return 0;}
}
static uid_t owner(void){
#ifdef B5Q_BT_KEYS_TEST
    return geteuid();
#else
    return 0;
#endif
}
static gid_t group(void){
#ifdef B5Q_BT_KEYS_TEST
    return getegid();
#else
    return 0;
#endif
}
static uint32_t word(const unsigned char *p){return (uint32_t)p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24;}
static void put(unsigned char *p,uint32_t v){for(unsigned i=0;i<4;i++)p[i]=(unsigned char)(v>>(8*i));}
static uint32_t crc(const unsigned char *p,size_t n){uint32_t c=~0u;while(n--){c^=*p++;for(unsigned i=0;i<8;i++)c=(c>>1)^(0xedb88320u&-(c&1u));}return ~c;}
static void wipe(void *p,size_t n){volatile unsigned char *b=p;while(n--)*b++=0;}
static bool trusted(int fd,bool directory){
    struct stat s;if(fstat(fd,&s))return false;
    return s.st_uid==owner()&&s.st_gid==group()&&
        (directory?(S_ISDIR(s.st_mode)&&!(s.st_mode&022)):
                    (S_ISREG(s.st_mode)&&(s.st_mode&07777)==0600&&s.st_nlink==1));
}
static int enter(int *lockfd){
    *lockfd=-1;if(geteuid()!=owner()){errno=EPERM;return -1;}
    int d=open(B5Q_BT_KEY_DIRECTORY,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if(d<0)return -1;
    if(!trusted(d,true)){close(d);errno=EPERM;return -1;}
    int l=openat(d,LOCK_FILE,O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC,0600);
    if(l<0||!trusted(l,false)){if(l>=0)close(l);close(d);errno=EPERM;return -1;}
    while(flock(l,LOCK_EX)){if(errno==EINTR)continue;close(l);close(d);return -1;}
    *lockfd=l;return d;
}
static void leave(int d,int l){if(l>=0){(void)flock(l,LOCK_UN);close(l);}if(d>=0)close(d);}
static void empty(unsigned char data[FILE_BYTES]){memset(data,0,FILE_BYTES);memcpy(data,"B5QBTK01",8);put(data+8,1);}
/* 0 valid; 1 absent/corrupt (native regenerates); -1 unsafe/I/O (fail closed).
 * Corrupt contents are never returned as keys; an unsafe path is never replaced. */
static int load(int d,unsigned char data[FILE_BYTES]){
    int f=openat(d,KEY_FILE,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if(f<0)return errno==ENOENT?1:-1;
    if(!trusted(f,false)){close(f);errno=EPERM;return -1;}
    struct stat s;if(fstat(f,&s)){close(f);return -1;}
    if(s.st_size!=FILE_BYTES){close(f);return 1;}
    size_t at=0;while(at<FILE_BYTES){ssize_t n=read(f,data+at,FILE_BYTES-at);if(n<0&&errno==EINTR)continue;if(n<=0){close(f);return -1;}at+=(size_t)n;}
    close(f);
    if(memcmp(data,"B5QBTK01",8)||word(data+8)!=1||word(data+12)!=crc(data+HEADER,FILE_BYTES-HEADER))return 1;
    for(unsigned i=0;i<SLOTS;i++){
        uint32_t size=word(data+HEADER+i*SLOT_BYTES);
        if(size&&size!=key_size(i))return 1;
    }
    return 0;
}
static int store_blob(int d,const char *name,unsigned char *data,size_t bytes){
    put(data+12,crc(data+HEADER,bytes-HEADER));
    char temp[96];int f=-1;
    for(unsigned i=0;i<32&&f<0;i++){
        snprintf(temp,sizeof temp,".b5q-bt-root-keys.%u.%u.tmp",(unsigned)getpid(),++temp_sequence);
        f=openat(d,temp,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
        if(f<0&&errno!=EEXIST)return -1;
    }
    if(f<0)return -1;
    bool ok=fchown(f,owner(),group())==0&&fchmod(f,0600)==0;
    size_t at=0;while(ok&&at<bytes){ssize_t n=write(f,data+at,bytes-at);if(n<0&&errno==EINTR)continue;if(n<=0){ok=false;break;}at+=(size_t)n;}
    if(ok)ok=fsync(f)==0;
    if(close(f))ok=false;
    if(ok)ok=renameat(d,temp,d,name)==0;
    if(!ok){int error=errno;unlinkat(d,temp,0);errno=error;return -1;}
    return fsync(d);
}
static int store(int d,unsigned char data[FILE_BYTES]){return store_blob(d,KEY_FILE,data,FILE_BYTES);}
/* Opaque native CBNVRAMManager v5 serialization. No reinterpretation of
 * LTK/IRK/CSRK layouts and no plaintext key payload logging. */
#define BOND_FILE "b5q-bt-device-bonds.bin"
enum {BOND_MAX=65536};
int b5q_bt_bond_read(void *buffer,size_t capacity,size_t *actual){
    if(!buffer||!actual||capacity<BOND_MAX)return EINVAL;
    *actual=0;unsigned char *data=calloc(1,BOND_MAX+HEADER);if(!data)return ENOMEM;int result=ENOENT;
    pthread_mutex_lock(&key_lock);int l=-1,d=enter(&l);
    if(d<0){result=errno;goto done;}
    int f=openat(d,BOND_FILE,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if(f<0){result=errno;goto done;}
    struct stat s;
    if(!trusted(f,false)||fstat(f,&s)||s.st_size<HEADER||s.st_size>BOND_MAX+HEADER){result=EINVAL;close(f);goto done;}
    size_t at=0,bytes=(size_t)s.st_size;
    while(at<bytes){ssize_t n=read(f,data+at,bytes-at);if(n<0&&errno==EINTR)continue;if(n<=0){result=EIO;break;}at+=(size_t)n;}
    close(f);
    if(at==bytes){
        if(memcmp(data,"B5QBND01",8)||word(data+8)!=bytes-HEADER||word(data+12)!=crc(data+HEADER,bytes-HEADER))result=EINVAL;
        else{memcpy(buffer,data+HEADER,bytes-HEADER);*actual=bytes-HEADER;result=0;}
    }
done:
    leave(d,l);wipe(data,BOND_MAX+HEADER);free(data);pthread_mutex_unlock(&key_lock);return result;
}
int b5q_bt_bond_write(const void *buffer,size_t bytes){
    if((bytes&&!buffer)||bytes>BOND_MAX)return EINVAL;
    unsigned char *data=calloc(1,BOND_MAX+HEADER);if(!data)return ENOMEM;int result;
    pthread_mutex_lock(&key_lock);int l=-1,d=enter(&l);
    if(d<0){result=errno;goto done;}
    int f=openat(d,BOND_FILE,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if(f>=0){bool ok=trusted(f,false);close(f);if(!ok){result=EPERM;goto done;}}
    else if(errno!=ENOENT){result=errno;goto done;}
    memset(data,0,HEADER);memcpy(data,"B5QBND01",8);put(data+8,(uint32_t)bytes);
    if(bytes)memcpy(data+HEADER,buffer,bytes);
    result=store_blob(d,BOND_FILE,data,bytes+HEADER)?errno:0;
done:
    leave(d,l);wipe(data,BOND_MAX+HEADER);free(data);pthread_mutex_unlock(&key_lock);return result;
}
int b5q_bt_root_read(uint32_t type,void *buffer,uint32_t capacity,uint32_t *actual){
    uint32_t n=key_size(type);
    if(!n)return native_read?native_read(type,buffer,capacity,actual):NATIVE_INVALID;
    if(!buffer||!actual||capacity<n)return NATIVE_INVALID;
    *actual=0;memset(buffer,0,n);unsigned char data[FILE_BYTES];
    pthread_mutex_lock(&key_lock);int l=-1,d=enter(&l),result=NATIVE_MISSING;
    if(d>=0&&load(d,data)==0&&word(data+HEADER+type*SLOT_BYTES)==n){memcpy(buffer,data+HEADER+type*SLOT_BYTES+4,n);*actual=n;result=0;}
    leave(d,l);wipe(data,sizeof data);pthread_mutex_unlock(&key_lock);return result;
}
int b5q_bt_root_write(uint32_t type,const void *buffer,uint32_t length){
    uint32_t n=key_size(type);
    if(!n)return native_write?native_write(type,buffer,length):NATIVE_INVALID;
    if((length&&!buffer)||(length&&length!=n))return NATIVE_INVALID;
    unsigned char data[FILE_BYTES];pthread_mutex_lock(&key_lock);int l=-1,d=enter(&l),result=NATIVE_INVALID;
    if(d>=0){int loaded=load(d,data);if(loaded>=0){if(loaded)empty(data);unsigned char *slot=data+HEADER+type*SLOT_BYTES;memset(slot,0,SLOT_BYTES);put(slot,length);if(length)memcpy(slot+4,buffer,length);if(!store(d,data))result=0;}}
    leave(d,l);wipe(data,sizeof data);pthread_mutex_unlock(&key_lock);return result;
}
void b5q_bt_root_install(intptr_t slide){
#if defined(__APPLE__) && !defined(B5Q_BT_KEYS_TEST)
    /* Constants are generated only after original SHA/UUID/instruction checks.
     * Pointer slots80/88 are outside all native capability fields (0..79).
     * The shim uses BRAAZ, so store explicit IA-key/discriminator0 signatures. */
    native_read=(read_fn)ptrauth_sign_unauthenticated((void *)(B5Q_BT_READ_TRAMP+slide),ptrauth_key_function_pointer,0);
    native_write=(write_fn)ptrauth_sign_unauthenticated((void *)(B5Q_BT_WRITE_TRAMP+slide),ptrauth_key_function_pointer,0);
    uintptr_t callbacks[2]={
        (uintptr_t)ptrauth_sign_unauthenticated(ptrauth_strip((void *)b5q_bt_root_read,ptrauth_key_function_pointer),ptrauth_key_function_pointer,0),
        (uintptr_t)ptrauth_sign_unauthenticated(ptrauth_strip((void *)b5q_bt_root_write,ptrauth_key_function_pointer),ptrauth_key_function_pointer,0)};
    memcpy((void *)(B5Q_BT_STATE+slide+80),callbacks,sizeof callbacks);
    b5q_bt_bond_install();
    os_log(OS_LOG_DEFAULT,"B5qBluetooth: persistent root-key backend ready (no key payload logging)");
#else
    (void)slide;
#endif
}
