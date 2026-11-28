#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#include "B5qBtRootKeys.h"
static int fail_write,fail_rename;
ssize_t __real_write(int,const void *,size_t);
ssize_t __wrap_write(int f,const void *p,size_t n){if(fail_write){errno=EIO;return -1;}return __real_write(f,p,n>7?7:n);}
int __real_renameat(int,const char*,int,const char*);
int __wrap_renameat(int a,const char*b,int c,const char*d){if(fail_rename){errno=EIO;return -1;}return __real_renameat(a,b,c,d);}
static void paths(char *p){snprintf(p,512,"%s/b5q-bt-root-keys.bin",B5Q_BT_KEY_DIRECTORY);}
int main(void){
 assert(!mkdir(B5Q_BT_KEY_DIRECTORY,0700));unsigned char a[96],b[96];for(unsigned i=0;i<96;i++)a[i]=(unsigned char)(i^0xa5);uint32_t n=999;
 assert(b5q_bt_root_read(1,b,16,&n)!=0&&n==0);assert(!b5q_bt_root_write(1,a,16));assert(!b5q_bt_root_read(1,b,16,&n)&&n==16&&!memcmp(a,b,16));
 char file[512];paths(file);struct stat s;assert(!stat(file,&s)&&s.st_uid==geteuid()&&s.st_gid==getegid()&&(s.st_mode&0777)==0600&&s.st_nlink==1);
 pid_t pid=fork();assert(pid>=0);if(!pid){uint32_t z=0;unsigned char c[96];_exit(b5q_bt_root_read(1,c,16,&z)||z!=16||memcmp(a,c,16));}int status;waitpid(pid,&status,0);assert(WIFEXITED(status)&&WEXITSTATUS(status)==0);
 for(unsigned t=1;t<20;t++){unsigned size=t==5?96:t==6?64:(t==16||t==19)?6:16;if(t==1||t==2||t==5||t==6||t==7||t==8||t==16||t==17||t==18||t==19){assert(!b5q_bt_root_write(t,a,size));assert(!b5q_bt_root_read(t,b,96,&n)&&n==size&&!memcmp(a,b,size));}}
 a[0]^=1;fail_write=1;assert(b5q_bt_root_write(1,a,16)!=0);fail_write=0;assert(!b5q_bt_root_read(1,b,16,&n)&&a[0]!=b[0]);fail_rename=1;assert(b5q_bt_root_write(1,a,16)!=0);fail_rename=0;assert(!b5q_bt_root_read(1,b,16,&n)&&a[0]!=b[0]);
 assert(b5q_bt_root_write(1,a,17)!=0&&b5q_bt_root_read(1,b,1,&n)!=0);assert(!b5q_bt_root_write(1,NULL,0));assert(b5q_bt_root_read(1,b,16,&n)!=0&&n==0);assert(!b5q_bt_root_read(2,b,16,&n));
 assert(!chmod(file,0644));assert(b5q_bt_root_write(2,a,16)!=0);assert(!chmod(file,0600));char hard[512];snprintf(hard,sizeof hard,"%s/alias",B5Q_BT_KEY_DIRECTORY);assert(!link(file,hard));assert(b5q_bt_root_write(2,a,16)!=0);unlink(hard);
 int fd=open(file,O_WRONLY);assert(fd>=0);assert(pwrite(fd,"bad",3,0)==3);close(fd);assert(b5q_bt_root_read(2,b,16,&n)!=0&&n==0);assert(!b5q_bt_root_write(2,a,16));assert(!b5q_bt_root_read(2,b,16,&n)&&n==16&&!memcmp(a,b,16));
 unlink(file);assert(!symlink("/etc/passwd",file));assert(b5q_bt_root_read(2,b,16,&n)!=0&&b5q_bt_root_write(2,a,16)!=0);unlink(file);
 assert(b5q_bt_root_read(99,b,16,&n)!=0);puts("PASS native-size roots,partialwrites,restart,atomicIOfaults,CRCcorruption,0600,hardlink/symlink,delete,preservation");
}
