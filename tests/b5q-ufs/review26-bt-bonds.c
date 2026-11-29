#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include "B5qBtRootKeys.h"
static int fail_write,fail_rename,fail_alloc,allocs,frees;
void *__real_calloc(size_t,size_t);
void __real_free(void *);
static void *owned_alloc;
void *__wrap_calloc(size_t n,size_t size){if(fail_alloc){errno=ENOMEM;return NULL;}void *p=__real_calloc(n,size);if(p&&n*size==65552){assert(!owned_alloc);owned_alloc=p;allocs++;}return p;}
void __wrap_free(void *p){if(p&&p==owned_alloc){for(size_t i=0;i<65552;i++)assert(((unsigned char*)p)[i]==0);owned_alloc=NULL;frees++;}__real_free(p);}
ssize_t __real_write(int,const void *,size_t);
ssize_t __wrap_write(int fd,const void*p,size_t n){if(fail_write){errno=EIO;return -1;}return __real_write(fd,p,n>13?13:n);}
int __real_renameat(int,const char*,int,const char*);
int __wrap_renameat(int a,const char*b,int c,const char*d){if(fail_rename){errno=EIO;return -1;}return __real_renameat(a,b,c,d);}
int main(void){
 assert(!mkdir(B5Q_BT_KEY_DIRECTORY,0700));unsigned char original[65536],readback[65536];size_t n=9;
 fail_alloc=1;assert(b5q_bt_bond_read(readback,sizeof readback,&n)==ENOMEM&&!n);assert(b5q_bt_bond_write(original,1)==ENOMEM);fail_alloc=0;
 for(unsigned i=0;i<sizeof original;i++)original[i]=(unsigned char)(i*17+3);
 assert(b5q_bt_bond_read(readback,sizeof readback,&n)==ENOENT&&!n);
 assert(!b5q_bt_bond_write(original,sizeof original));
 assert(!b5q_bt_bond_read(readback,sizeof readback,&n)&&n==sizeof original&&!memcmp(original,readback,n));
 pid_t pid=fork();assert(pid>=0);if(!pid){size_t z=0;_exit(b5q_bt_bond_read(readback,sizeof readback,&z)||z!=65536||memcmp(original,readback,z));}
 int status;waitpid(pid,&status,0);assert(WIFEXITED(status)&&WEXITSTATUS(status)==0);
 original[0]^=1;fail_write=1;assert(b5q_bt_bond_write(original,100)==EIO);fail_write=0;
 assert(!b5q_bt_bond_read(readback,sizeof readback,&n)&&n==65536&&readback[0]!=original[0]);
 fail_rename=1;assert(b5q_bt_bond_write(original,100)==EIO);fail_rename=0;
 assert(!b5q_bt_bond_read(readback,sizeof readback,&n)&&n==65536);
 assert(!b5q_bt_bond_write(NULL,0));assert(!b5q_bt_bond_read(readback,sizeof readback,&n)&&!n);
 char path[512],alias[512];snprintf(path,sizeof path,"%s/b5q-bt-device-bonds.bin",B5Q_BT_KEY_DIRECTORY);
 snprintf(alias,sizeof alias,"%s/alias",B5Q_BT_KEY_DIRECTORY);
 struct stat s;assert(!stat(path,&s)&&(s.st_mode&07777)==0600&&s.st_uid==geteuid()&&s.st_gid==getegid()&&s.st_nlink==1);
 assert(!link(path,alias));assert(b5q_bt_bond_write(original,100)==EPERM);unlink(alias);
 assert(!chmod(path,0644));assert(b5q_bt_bond_write(original,100)==EPERM);chmod(path,0600);
 assert(!b5q_bt_bond_write(original,100));int fd=open(path,O_WRONLY);assert(fd>=0);assert(pwrite(fd,"bad",3,0)==3);close(fd);
 assert(b5q_bt_bond_read(readback,sizeof readback,&n)==EINVAL&&!n);
 unlink(path);assert(!symlink("/etc/passwd",path));assert(b5q_bt_bond_write(original,100)!=0);unlink(path);
 assert(b5q_bt_bond_write(original,65537)==EINVAL);
 assert(!b5q_bt_root_write(1,original,16));uint32_t z=0;assert(!b5q_bt_root_read(1,readback,16,&z)&&z==16);
 assert(allocs==frees&&!owned_alloc);
 puts("PASS opaque native bond:heap-OOM-zeroization/65536B/restart/partialwrite/atomicfaults/tombstone/CRC/0600/symlink/hardlink/root-key independence");
}
