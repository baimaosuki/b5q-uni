/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <stddef.h>
#include "B5qLaunchdPolicyData.h"
// Replaced atomically before launchd starts, on RAM and existing UFS Data.
// Review26: watchdogd plus the five measured Spotlight index jobs only.
// UID501 stays an empty binary plist; issued58/25 Data seed is unchanged.
#ifdef __cplusplus
#define B5Q_POLICY_ASSERT static_assert
#else
#define B5Q_POLICY_ASSERT _Static_assert
#endif
B5Q_POLICY_ASSERT(sizeof(b5q_policy_0)>0 && sizeof(b5q_policy_0)<=16384,"system policy size");
B5Q_POLICY_ASSERT(sizeof(b5q_policy_1)>0 && sizeof(b5q_policy_1)<=16384,"empty GUI policy remains a complete plist");
int b5q_launchd_policy_blob(unsigned index,const char **name,const unsigned char **data,size_t *bytes){
 if(!name||!data||!bytes)return 0;
 if(index==0){*name="disabled.plist";*data=b5q_policy_0;*bytes=sizeof(b5q_policy_0);return 1;}
 if(index==1){*name="disabled.501.plist";*data=b5q_policy_1;*bytes=sizeof(b5q_policy_1);return 1;}
 return 0;
}
