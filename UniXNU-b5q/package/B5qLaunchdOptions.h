/* SPDX-License-Identifier: MIT
 * Generic disable-jobs / enable-jobs / lite interface from
 * UniXNU-sheng@9a69dc2d package/BootWatchdogPolicy.c.
 * The b5q caller keeps its atomic no-follow writer and default policy. */
#pragma once
typedef struct B5qJobState {const char *name;size_t length;bool disabled;} B5qJobState;
static bool b5qJobLabel(const char *p,size_t n) {
 if(!n)return false;
 for(size_t i=0;i<n;++i)if(!((p[i]>='a'&&p[i]<='z')||(p[i]>='A'&&p[i]<='Z')||
  (p[i]>='0'&&p[i]<='9')||p[i]=='.'||p[i]=='-'))return false;
 return true;
}
static bool b5qJobSet(B5qJobState *states,unsigned *used,unsigned capacity,const char *name,size_t length,bool disabled) {
 if(!b5qJobLabel(name,length))return false;
 for(unsigned i=0;i<*used;++i)if(states[i].length==length&&!memcmp(states[i].name,name,length)) {
  states[i].disabled=disabled;return true;
 }
 if(*used==capacity)return false;
 states[(*used)++]=(B5qJobState){name,length,disabled};
 return true;
}
static bool b5qJobList(B5qJobState *states,unsigned *used,unsigned capacity,const char *list,bool disabled) {
 for(const char *p=list;*p;) {
  const char *end=p;while(*end&&*end!=',')++end;
  if(!b5qJobSet(states,used,capacity,p,(size_t)(end-p),disabled))return false;
  p=*end?end+1:end;
  if(!*p&&*end==',')return false;
 }
 return true;
}
static bool b5qPolicyOptions(char *out,size_t capacity,size_t *bytes,const char *disabled,const char *enabled,unsigned lite) {
 B5qJobState states[96];unsigned used=0;
 if(lite>2)return false;
 for(unsigned i=0;i<sizeof(b5q_policy_defaults)/sizeof(b5q_policy_defaults[0]);++i) {
  const struct B5qPolicyDefault *s=&b5q_policy_defaults[i];
  if(!b5qJobSet(states,&used,96,s->name,strlen(s->name),s->disabled))return false;
 }
 if(lite&&!b5qJobList(states,&used,96,b5q_lite_jobs,true))return false;
 if(lite==2&&!b5qJobList(states,&used,96,"com.apple.iconservices.iconservicesagent",true))return false;
 if(!b5qJobList(states,&used,96,disabled,true)||!b5qJobList(states,&used,96,enabled,false))return false;
 // The board has no hardware watchdog backend. This invariant also holds
 // when a diagnostic override asks to enable other jobs.
 if(!b5qJobList(states,&used,96,"com.apple.watchdogd",true))return false;
 const char head[]="<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>";
 if(capacity<=sizeof(head))return false;
 memcpy(out,head,sizeof(head));*bytes=sizeof(head)-1;
 for(unsigned i=0;i<used;++i) {
  int n=snprintf(out+*bytes,capacity-*bytes,"<key>%.*s</key><%s/>",(int)states[i].length,states[i].name,states[i].disabled?"true":"false");
  if(n<0||(size_t)n>=capacity-*bytes)return false;
  *bytes+=(size_t)n;
 }
 const char tail[]="</dict></plist>\n";
 if(sizeof(tail)>capacity-*bytes)return false;
 memcpy(out+*bytes,tail,sizeof(tail));*bytes+=sizeof(tail)-1;
 return true;
}
