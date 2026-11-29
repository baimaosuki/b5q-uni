/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <stddef.h>
#include <stdbool.h>
#include <libkern/libkern.h>
#include <pexpert/pexpert.h>
#include "B5qLaunchdPolicyData.h"
// Native APFS defaults are installed offline before boot. This blob remains
// available for legacy writable Data and explicit writable-stage consumers.
// Review26: watchdogd plus the five measured Spotlight index jobs only.
// UID501 stays an empty binary plist; issued58/25 Data seed is unchanged.
#ifdef __cplusplus
#define B5Q_POLICY_ASSERT static_assert
#else
#define B5Q_POLICY_ASSERT _Static_assert
#endif
B5Q_POLICY_ASSERT(sizeof(b5q_policy_0)>0 && sizeof(b5q_policy_0)<=16384,"system policy size");
B5Q_POLICY_ASSERT(sizeof(b5q_policy_1)>0 && sizeof(b5q_policy_1)<=16384,"empty GUI policy remains a complete plist");
#include "B5qLaunchdOptions.h"
static char dynamic_policy[8192],disabled_jobs[200],enabled_jobs[200];
static int options_ready=0,options_valid=1;
static size_t dynamic_bytes=0;
int b5q_launchd_policy_blob(unsigned index,const char **name,const unsigned char **data,size_t *bytes){
 if(!name||!data||!bytes)return 0;
 if(!options_ready) {
  unsigned lite=0;
  bool disabled=PE_parse_boot_argn("disable-jobs",disabled_jobs,sizeof(disabled_jobs));
  bool enabled=PE_parse_boot_argn("enable-jobs",enabled_jobs,sizeof(enabled_jobs));
  PE_parse_boot_argn("lite",&lite,sizeof(lite));
  disabled_jobs[sizeof(disabled_jobs)-1]=0;enabled_jobs[sizeof(enabled_jobs)-1]=0;
  if(disabled||enabled||lite)options_valid=b5qPolicyOptions(dynamic_policy,sizeof(dynamic_policy),&dynamic_bytes,disabled_jobs,enabled_jobs,lite);
  options_ready=1;
 }
 if(!options_valid)return 0;
 if(index==0&&dynamic_bytes){*name="disabled.plist";*data=(const unsigned char *)dynamic_policy;*bytes=dynamic_bytes;return 1;}
 if(index==0){*name="disabled.plist";*data=b5q_policy_0;*bytes=sizeof(b5q_policy_0);return 1;}
 if(index==1){*name="disabled.501.plist";*data=b5q_policy_1;*bytes=sizeof(b5q_policy_1);return 1;}
 return 0;
}
