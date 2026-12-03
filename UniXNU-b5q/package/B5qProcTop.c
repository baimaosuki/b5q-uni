// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <sys/types.h>
#include <sys/proc.h>
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <mach/task_info.h>
#include <mach/mach_time.h>
#include <kern/startup.h>
struct flock;
struct componentname;
struct knote;
struct vnode_attr;
#include <security/mac_policy.h>
#include <libkern/libkern.h>
#include "B5qProcTopFormat.h"
#include "B5qKernelThreads.h"
extern unsigned b5q_kernel_thread_snapshot(struct b5q_kthread_sample *,unsigned,unsigned *);
static void emitLine(const char *,void *);
static struct b5q_kthread_sample kthreads[B5Q_KTHREAD_MAX];
static struct b5q_kthread_window kthread_window;
static void sampleKernelThreads(uint64_t elapsed_ms){
 unsigned dropped=0,count=b5q_kernel_thread_snapshot(kthreads,B5Q_KTHREAD_MAX,&dropped);
 b5q_kthread_update(&kthread_window,kthreads,count,elapsed_ms);
 if(elapsed_ms){b5q_kthread_print(&kthread_window,emitLine,NULL);if(dropped)IOLog("B5qProcTop: kthread overflow=%u sampled=%u\n",dropped,count);}
}


// Exact pinned XNU proc_private.h contracts: exitstatus is specifically safe
// in mpo_proc_notify_exit, after the process has left the PID lookup table.
extern int proc_exitstatus(proc_t);
static struct b5q_proc_top counts;
static struct b5q_proc_row rows[B5Q_PROC_BUCKETS];
static struct mac_policy_ops operations;
static struct mac_policy_conf policy;
static mac_policy_handle_t handle;

static void created(kauth_cred_t cred, proc_t proc) {
    (void)cred; (void)proc;
    b5q_proc_spawn(&counts);
}
static void exited(proc_t proc) {
    b5q_proc_exit(&counts, proc_best_name(proc), (unsigned)proc_exitstatus(proc));
}
static void emitLine(const char *line,void *context) {(void)context;IOLog("%s",line);}
/* Exact exported XNU contracts, proc_iterate retains each proc and waits
 * for exec transitions before its callback (kern_proc.c). task_info takes
 * its own task lock; no logging occurs while an iterator callback runs.
 * bsd_init.c inserts kernproc into allproc and binds kernel_task; PID 0
 * is included by this iterator, not synthesized from user process totals. */
extern void proc_iterate(unsigned,int (*)(proc_t,void *),void *,int (*)(proc_t,void *),void *);
extern task_t proc_task(proc_t);
extern uint64_t proc_uniqueid(proc_t);
extern kern_return_t task_info(task_t,task_flavor_t,task_info_t,mach_msg_type_number_t *);
static struct b5q_cpu_window cpu;
// Read-only identity evidence for the NECP application/responsible UUID
// investigation. Pinned proc_private.h/codesign.h contracts; never access
// proc layout or change CS flags. The iterator retains proc across reads.
extern void proc_getexecutableuuid(proc_t,unsigned char *,unsigned long);
extern int cs_valid(proc_t),csproc_get_platform_binary(proc_t);
struct identity_row {int pid,valid,platform,error;uint64_t flags;unsigned char uuid[16];char name[32];};
static struct identity_row identityRows[16],identityPrevious[16];
static unsigned identityCount,identityPreviousCount;
static void identitySample(proc_t proc){
 const char *name=proc_best_name(proc);
 if(strcmp(name,"Safari")&&strcmp(name,"nehelper")&&strcmp(name,"com.apple.WebKit.Networking"))return;
 if(identityCount>=16)return;
 struct identity_row *row=&identityRows[identityCount++];memset(row,0,sizeof *row);
 row->pid=proc_pid(proc);strlcpy(row->name,name,sizeof row->name);
 proc_getexecutableuuid(proc,row->uuid,sizeof row->uuid);
 row->error=proc_csflags(proc,&row->flags);row->valid=cs_valid(proc);row->platform=csproc_get_platform_binary(proc);
}
static void identityPrint(void){
 for(unsigned i=0;i<identityCount;i++){
  const struct identity_row *row=&identityRows[i];bool unchanged=false;
  for(unsigned j=0;j<identityPreviousCount;j++)if(!memcmp(row,&identityPrevious[j],sizeof *row))unchanged=true;
  if(unchanged)continue;
  const unsigned char *u=row->uuid;
  IOLog("B5qIdentity: pid=%d name=%s uuid=%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x csflags=%llx status=%d valid=%d platform=%d\n",
    row->pid,row->name,u[0],u[1],u[2],u[3],u[4],u[5],u[6],u[7],u[8],u[9],u[10],u[11],u[12],u[13],u[14],u[15],row->flags,row->error,row->valid,row->platform);
 }
 memcpy(identityPrevious,identityRows,sizeof identityRows);identityPreviousCount=identityCount;
}

static int cpuSample(proc_t proc,void *unused){
 (void)unused;identitySample(proc);task_t task=proc_task(proc);if(!task)return 0;
 task_absolutetime_info_data_t info={0};mach_msg_type_number_t count=TASK_ABSOLUTETIME_INFO_COUNT;
 if(task_info(task,TASK_ABSOLUTETIME_INFO,(task_info_t)&info,&count)!=KERN_SUCCESS)return 0;
 uint64_t ns=0;absolutetime_to_nanoseconds(info.total_user+info.total_system,&ns);
 b5q_cpu_sample(&cpu,proc_pid(proc),proc_uniqueid(proc),proc_best_name(proc),ns);return 0;
}
static void reporter(void *arg, wait_result_t result) {
    (void)arg; (void)result;
    thread_set_thread_name(current_thread(),"b5q-proctop");
    sampleKernelThreads(0);
    uint64_t previous=mach_absolute_time();
    b5q_cpu_begin(&cpu,0);proc_iterate(1u,cpuSample,NULL,NULL,NULL);
    for (;;) {
        IOSleep(30000);
        const uint64_t now=mach_absolute_time();uint64_t elapsed=0;absolutetime_to_nanoseconds(now-previous,&elapsed);previous=now;
        identityCount=0;b5q_cpu_begin(&cpu,elapsed/1000000);proc_iterate(1u,cpuSample,NULL,NULL,NULL);identityPrint();
        b5q_cpu_print(&cpu,emitLine,NULL);
        sampleKernelThreads(elapsed/1000000);
        struct b5q_proc_window w = b5q_proc_snapshot(&counts, rows);
        b5q_proc_print(w,rows,emitLine,NULL);
    }
}
static void b5q_proc_top_init(void) {
    operations.mpo_cred_label_associate_fork = created;
    operations.mpo_proc_notify_exit = exited;
    policy.mpc_name = "b5q-proc-top";
    policy.mpc_fullname = "b5q process lifecycle counters";
    policy.mpc_ops = &operations;
    int status = mac_policy_register(&policy, &handle, NULL);
    IOLog("B5qProcTop: observer status=%d spawns=fork-and-spawn exit-status=wait interval=30s\n", status);
    if (status) return;
    thread_t thread = THREAD_NULL;
    kern_return_t kr = kernel_thread_start(reporter, NULL, &thread);
    IOLog("B5qProcTop: reporter status=%d\n", kr);
    if (kr == KERN_SUCCESS) thread_deallocate(thread);
}
// mac_policy_init ran before MACH_IPC; BSD process creation is still ahead.
// The read-only MAC observer adds no access-control decisions or labels.
STARTUP(EARLY_BOOT, STARTUP_RANK_LAST, b5q_proc_top_init);
