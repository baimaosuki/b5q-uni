#!/usr/bin/env python3
"""Execute current pooled readLba/command with status changes at slot release."""
import re
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
source = (root / 'UniXNU-b5q/package/B5qUfs/B5qUfs.cpp').read_text()
command = re.search(r'static int command\(.*?\n\}', source, re.S)[0]
read = re.search(r'static bool readLba\(.*?\n\}', source, re.S)[0]
harness = r'''
#include "B5qUfsProtocol.h"
#include "B5qUnifiedFormat.h"
#include <cassert>
#include <cstring>
#include <initializer_list>
using namespace B5qUfsProtocol;
using IOReturn=unsigned;
constexpr unsigned kIOReturnSuccess=0,maxTransfer=128*1024,kRspOffset=0;
alignas(8) static uint8_t ucd[512],utrd[32],data[4096];
struct UfsSlot{uint8_t *ucd,*utrd,*data;};
static struct{bool poisoned=false,selected=true;Status status;unsigned commandLun=0,opcode=0,lastOcs=0,lastResponse=0;uint8_t lun=3;uint64_t capacity[8]={};}host;
static struct{bool poisoned=false;}gHost;
static bool nativeContainer=false;static unsigned condition=0,reads=0,readResult=0;
static UfsSlot hostSlotTake(bool *pooled){*pooled=true;memset(ucd,0,sizeof ucd);memset(utrd,0,sizeof utrd);return {ucd,utrd,data};}
static void hostSlotGive(const UfsSlot&,bool pooled){assert(pooled);host.status={};host.status.scsi=0;host.status.exact=true;}
static IOReturn hostScsiDir(const UfsSlot &slot,uint8_t lun,const uint8_t*,unsigned,unsigned,uint32_t,unsigned,uint32_t *status){
 auto*r=slot.ucd;r[0]=0x21;r[2]=lun;r[7]=uint8_t(condition);*status=condition;
 if(condition==2){r[11]=20;r[33]=18;r[34]=0x70;r[36]=6;r[46]=0x29;}
 memset(data,0x5a,sizeof data);return condition?1:0;
}
static IOReturn hostRead4k(uint8_t lun,uint64_t,uint32_t blocks,void *out){
 assert(lun==host.lun);++reads;if(!readResult)memset(out,0x5a,blocks*4096);return readResult;
}
COMMAND
READ
int main(){host.capacity[3]=62275584;uint8_t out[4096],cdb[16];assert(readCdb(cdb,firstLba,1));
 for(unsigned code:{0u,8u,0x28u,2u}){condition=code;Status status;
  assert(command(3,cdb,4096,out,&status)==int(code));assert(status.scsi==code);
  if(code==2)assert(status.sense==0x062900);
  assert(host.status.scsi==0&&host.status.exact); // another completion after slot release
 }
 for(bool native:{false,true}){
  nativeContainer=native;uint64_t first=native?B5qUnified::first:firstLba,last=native?B5qUnified::last:lastLba;
  host.poisoned=gHost.poisoned=false;host.selected=true;readResult=0;
  assert(readLba(3,first,1,out));for(auto b:out)assert(b==0x5a);
  reads=0;assert(!readLba(0,first,1,out)&&!readLba(3,first-1,1,out));
  assert(!readLba(3,last,2,out)&&!readLba(3,1,1,out,true)&&reads==0);
  readResult=1;memset(out,0xcc,sizeof out);assert(!readLba(3,first,1,out));for(auto b:out)assert(b==0xcc);
 }
}
'''.replace('COMMAND',command).replace('READ',read)
with tempfile.TemporaryDirectory(prefix='b5q-read-status-') as tmp:
    tmp = Path(tmp)
    (tmp / 'test.cpp').write_text(harness)
    subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    '-Wno-misleading-indentation', '-fsanitize=address,undefined',
                    '-I', str(root / 'UniXNU-b5q/package/B5qUfs'),
                    str(tmp / 'test.cpp'), '-o', str(tmp / 'test')], check=True)
    subprocess.run([str(tmp / 'test')], check=True)
print('PASS production read/command: slot-release status race, exact data, native/legacy root and LUN bounds; retries covered by shared RootCommands tests')
