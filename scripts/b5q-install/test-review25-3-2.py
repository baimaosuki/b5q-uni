#!/usr/bin/env python3
"""Exercise native VM mapping, safe timebase and bounded backlight transport."""
from pathlib import Path
import hashlib
import json
import os
import re
import subprocess
import tempfile
import tomllib

R=Path(__file__).resolve().parents[2]
W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-review25-3-2-local')).resolve()
W.mkdir(parents=True,exist_ok=True)
patch=(R/'UniXNU-b5q/patches/xnu/b5q-native-vm-volume.patch').read_text()
body=''.join(n[1:]+'\n'for n in patch.splitlines()if n.startswith('+')and not n.startswith('+++'))
body=body[:body.index('#if XNU_TARGET_OS_OSX',body.index('#endif')+6)]
assert 'if (!error) b5q_native_vm_after_mount(mp);'in patch
assert 'vnode_setasfirmlink(source, target)'in body and 'UIO_SYSSPACE'in body
board=tomllib.loads((R/'UniXNU-b5q/board.toml').read_text())
assert board['payload']['text_fixups']==['dyld_shared_cache_arm64e.03,5de1134,08060037,1f2003d5','dyld_shared_cache_arm64e.03,5de63cc,1811981a,f803082a']
assert 'vsync=48'in board['payload']['kernel_args']
policy=(R/'UniXNU-b5q/package/B5qBootPolicy.c').read_text()
builtin=''.join(re.findall(r'"([^"\n]*)"',policy.split('char PE_builtin_boot_args[] =',1)[1])).split()
for value in ['timebase-user=0','cpufreq-cap=1950','deny-exec=/usr/libexec/mobileactivationd,/usr/libexec/cryptexd','gpu-dcvs-min=1','gpu-dcvs-span=3','gpu-dcvs-boost-ms=200']:assert value in builtin,value
assert 'timebase-user=1'not in builtin
backlight=(R/'UniXNU-b5q/package/B5qBacklight.cpp').read_text()
assert backlight.index('publish(level);',backlight.index('IOReturn setProperties'))<backlight.index('__atomic_store_n(&requested',backlight.index('IOReturn setProperties'))
assert 'if(++self->failures<=8)self->timer->setTimeoutMS(13);'in backlight
assert 'stage=busy status=%08x pattern=%08x retry=%u/8'in backlight
assert 'count<=16||!(count%1024)'in backlight
header=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#define XNU_TARGET_OS_OSX 1
#define NULLVP NULL
#define VNODE_LOOKUP_NOFOLLOW 1
#define UIO_SYSSPACE 1
#define AT_FDCWD -2
#define CAST_USER_ADDR_T(v) ((uintptr_t)(v))
#define VATTR_INIT(v) memset((v),0,sizeof(*(v)))
#define VATTR_SET(v,k,value) ((v)->k=(value))
#define VATTR_WANTED(v,k) ((void)(v))
typedef uintptr_t user_addr_t;
typedef void *vfs_context_t;
enum uio_seg {segment};
struct statfs_fake {const char *f_fstypename,*f_mntonname;};
struct mount_fake {bool readonly;struct statfs_fake stat;uint32_t mnt_kern_flag;};
#define MNTK_NOSWAP 0x80u
static void vfs_clearnoswap(struct mount_fake *m){m->mnt_kern_flag&=~MNTK_NOSWAP;}
typedef struct mount_fake *mount_t;
struct node {mount_t mount;bool directory;unsigned uid,mode,refs;};
typedef struct node *vnode_t;
struct vnode_attr {unsigned va_uid,va_gid,va_mode;};
static struct mount_fake dataMount,systemMount,vmMount,foreignMount;
static struct node dataNode,sourceNode,targetNode;
static vnode_t rootvnode=&sourceNode;
volatile int native_owner_root_accepted=1;
static unsigned native=1,links,creates,lookup_error,mkdir_error;
static bool target_missing;
static int PE_parse_boot_argn(const char *name,void *out,unsigned bytes){assert(!strcmp(name,"root-container")&&bytes==sizeof(native));memcpy(out,&native,bytes);return 1;}
static bool vfs_isrdonly(mount_t p){return p->readonly;}
static struct statfs_fake *vfs_statfs(mount_t p){return &p->stat;}
static vfs_context_t vfs_context_kernel(void){return NULL;}
static int vnode_lookup(const char *path,int flags,vnode_t *out,vfs_context_t ctx){
 (void)flags;(void)ctx;if(lookup_error)return lookup_error;
 if(!strcmp(path,"/System/Volumes/VM"))*out=&sourceNode;
 else if(!strcmp(path,"/System/Volumes/Data"))*out=&dataNode;
 else {assert(!strcmp(path,"/System/Volumes/Data/private/var/vm"));if(target_missing)return ENOENT;*out=&targetNode;}
 ++(*out)->refs;return 0;
}
static bool vnode_isdir(vnode_t n){return n->directory;}
static mount_t vnode_mount(vnode_t n){return n->mount;}
static void vnode_put(vnode_t n){assert(n->refs);--n->refs;}
static int vnode_getattr(vnode_t n,struct vnode_attr *v,vfs_context_t c){(void)c;v->va_uid=n->uid;v->va_mode=n->mode;return 0;}
static int vnode_setasfirmlink(vnode_t source,vnode_t target){assert(source==&sourceNode&&target==&targetNode);assert(!target->mount->readonly);++links;return 0;}
static int mkdir1at(vfs_context_t c,user_addr_t path,struct vnode_attr *v,int fd,enum uio_seg seg){
 (void)c;assert(!strcmp((const char *)path,"/System/Volumes/Data/private/var/vm")&&fd==AT_FDCWD&&seg==UIO_SYSSPACE&&v->va_mode==0755&&v->va_uid==0&&v->va_gid==0);
 ++creates;if(mkdir_error)return mkdir_error;bool existed=!target_missing;target_missing=false;return existed?EEXIST:0;
}
static void reset(void){
 dataMount=(struct mount_fake){false,{"apfs","/System/Volumes/Data"},MNTK_NOSWAP|0x1000};
 systemMount=(struct mount_fake){true,{"apfs","/"},MNTK_NOSWAP};
 vmMount=(struct mount_fake){false,{"apfs","/System/Volumes/VM"},0};
 foreignMount=(struct mount_fake){false,{"apfs","/foreign"},MNTK_NOSWAP};
 dataNode=(struct node){&dataMount,true,0,0755,0};sourceNode=(struct node){&systemMount,true,0,0755,0};targetNode=(struct node){&dataMount,true,0,0755,0};
 native=1;native_owner_root_accepted=1;links=creates=lookup_error=mkdir_error=0;target_missing=false;
}
static void released(void){assert(!dataNode.refs&&!sourceNode.refs&&!targetNode.refs);}
'''
tests=r'''
int main(void){
 reset();b5q_native_vm_after_mount(&dataMount);assert(links==1&&creates==1&&b5q_native_vm_volume_status==0&&dataMount.mnt_kern_flag==0x1000&&systemMount.mnt_kern_flag==MNTK_NOSWAP);released();
 reset();target_missing=true;b5q_native_vm_after_mount(&dataMount);assert(links==1&&!target_missing);released();
 reset();sourceNode.mount=&vmMount;b5q_native_vm_after_mount(&dataMount);assert(!links&&!creates&&b5q_native_vm_volume_status==0);released();
 reset();native=0;b5q_native_vm_after_mount(&dataMount);assert(!links&&!creates);released();
 reset();native_owner_root_accepted=0;b5q_native_vm_after_mount(&dataMount);assert(!links&&!creates);released();
 reset();dataMount.readonly=true;b5q_native_vm_after_mount(&dataMount);assert(!links&&!creates);released();
 reset();b5q_native_vm_after_mount(&systemMount);assert(!links&&!creates);released();
 reset();mkdir_error=EROFS;b5q_native_vm_after_mount(&dataMount);assert(!links&&b5q_native_vm_volume_status==EROFS);released();
 reset();lookup_error=ENOENT;b5q_native_vm_after_mount(&dataMount);assert(!links&&!creates&&b5q_native_vm_volume_status==ENOENT);released();
 reset();targetNode.mount=&foreignMount;b5q_native_vm_after_mount(&dataMount);assert(!links&&b5q_native_vm_volume_status==EXDEV);released();
 reset();targetNode.directory=false;b5q_native_vm_after_mount(&dataMount);assert(!links&&b5q_native_vm_volume_status==EXDEV);released();
 reset();targetNode.uid=501;b5q_native_vm_after_mount(&dataMount);assert(!links&&b5q_native_vm_volume_status==EPERM&&(dataMount.mnt_kern_flag&MNTK_NOSWAP));released();
 reset();targetNode.mode=0777;b5q_native_vm_after_mount(&dataMount);assert(!links&&b5q_native_vm_volume_status==EPERM&&(dataMount.mnt_kern_flag&MNTK_NOSWAP));released();
 puts("PASS production VM helper: writable native/Data path, real VM preferred, mkdir, ref balance and fail-closed errors");
}
'''
with tempfile.TemporaryDirectory(prefix='review25-3-2-')as td:
    t=Path(td);source=t/'vm.c';source.write_text(header+body+tests)
    subprocess.run(['cc','-std=c11','-O1','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie',source,'-o',t/'vm'],check=True)
    subprocess.run([t/'vm'],check=True)
    scaled=(R/'UniXNU/profiles/os/macos-27.3-26C5035r/patches/xnu-12377/timebase-user-scaled-read.patch').read_text()
    added=''.join(n[1:]+'\n'for n in scaled.splitlines()if n.startswith('+')and not n.startswith('+++'))
    start=added.index('bool ml_timebase_user_scaled(void);')
    end=added.index('\n\treturn changed;\n}',start)+len('\n\treturn changed;\n}')
    source=t/'timebase.c'
    source.write_text('''#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define PAGE_SIZE 4096
uint32_t ml_timebase_scale_num=5,ml_timebase_scale_den=4;
static int PE_parse_boot_argn(const char *name,void *p,unsigned n){assert(!strcmp(name,"timebase-user")&&n==4);*(uint32_t *)p=0;return 1;}
'''+added[start:end]+'''
int main(void){
 uint32_t page[1024]={0xd5033fdf,0xf9400061,0xd53be040,0xf9400062,0xeb02003f,0x54ffff81,0x8b010000,0xd65f03c0,0xf9400061,0xd53be0c0};
 uint32_t before[1024];memcpy(before,page,sizeof(page));
 assert(!ml_timebase_user_scaled());assert(ml_timebase_user_fixup(page)==0);
 assert(!memcmp(before,page,sizeof(page))&&ml_timebase_user_fixups==0);
}
''')
    subprocess.run(['cc','-std=c11','-O1','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie',source,'-o',t/'timebase'],check=True)
    subprocess.run([t/'timebase'],check=True)
    assert 'return ml_timebase_user_scaled() ? USER_TIMEBASE_SPEC : USER_TIMEBASE_NONE;'in scaled
subprocess.run(['python3',R/'tests/b5q-ufs/test-panel-lid.py'],check=True)
report=dict(passed=True,VM_production_helper_tested=True,VM_mount_hook_after_Data=True,real_writable_VM_preserved=True,
    source_mapping_is_volatile_firmlink=True,signed_text_revalidation_unchanged=True,timebase_user=0,cpufreq_cap=1950,
    actual_timebase_fixup_disabled_no_signed_page_writes=True,
    BGRA_pair_preserved=True,kernel_args_bytes=len(' '.join(board['payload']['kernel_args']).encode()),
    panel_busy_to_idle_and_timeout_no_FIFO_write_tested=True,hardware_verified=False)
(W/'review25-3-2-tests.json').write_text(json.dumps(report,indent=2)+'\n')
print('PASS Review25-3-2 source, native VM and panel contracts')
