#!/usr/bin/env python3
"""Execute strict proposed native-store geometry; never authorizes deployment."""
from pathlib import Path
import json
import os
import struct
import subprocess
import sys
import tempfile

R=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
from b5q_apfs_layout import metadata_delta
capture=R/'artifacts/b5q-unified-apfs-twrp-gpt'
source=json.loads((R/'scripts/b5q-install/gpt-input.json').read_text())
delta=metadata_delta(source,*[(capture/n).read_bytes() for n in
 ('primary-header.bin','primary-table.bin','backup-header.bin','backup-table.bin')],62275584)
table=bytes.fromhex(delta['regions'][0]['after_hex']);header=bytes.fromhex(delta['regions'][1]['after_hex'])
W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-review29-local')).resolve();W.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory(prefix='unified-geometry-',dir=W)as name:
 t=Path(name)
 code='''#include <cassert>
#include <cstdint>
#include <cstring>
#include "B5qUnifiedFormat.h"
using namespace B5qUnified;
static uint8_t h[]={'''+','.join(map(str,header))+'''};
static uint8_t table[]={'''+','.join(map(str,table))+'''};
static void put32(uint8_t *p,uint32_t v){for(unsigned i=0;i<4;i++)p[i]=v>>(8*i);}
static void put64(uint8_t *p,uint64_t v){put32(p,v);put32(p+4,v>>32);}
static void checksum(){put32(h+88,crc32(table,40*128));put32(h+16,0);put32(h+16,crc32(h,le32(h+12)));}
int main(){Store s;const char *why=nullptr;assert(select(h,table,62275584,s,&why));assert(s.valid&&s.start==first&&s.count==blocks);
 uint64_t absolute=0;assert(address(s,0,1,absolute)&&absolute==first);assert(address(s,blocks-1,1,absolute)&&absolute==last);
 assert(!address(s,blocks-1,2,absolute));assert(!address(s,blocks,1,absolute));assert(!address(s,UINT64_MAX,UINT64_MAX,absolute));
 uint8_t saved[sizeof table];memcpy(saved,table,sizeof table);
 put64(table+35*128+40,reserveLast);checksum();assert(!select(h,table,62275584,s));
 memcpy(table,saved,sizeof table);checksum();table[35*128]^=1;checksum();assert(!select(h,table,62275584,s));
 memcpy(table,saved,sizeof table);checksum();memcpy(table+36*128,table+35*128,128);checksum();assert(!select(h,table,62275584,s));
 memcpy(table,saved,sizeof table);checksum();table[7]^=1;assert(!select(h,table,62275584,s));
 memcpy(table,saved,sizeof table);checksum();assert(select(h,table,62275584,s));
 uint8_t nx[4096]{};memcpy(nx+32,"NXSB",4);put32(nx+36,4096);put64(nx+40,blocks);nx[72]=1;
 auto seal=[&](){uint64_t a=0,b=0,mod=0xffffffffULL;for(unsigned i=8;i<4096;i+=4){a=(a+le32(nx+i))%mod;b=(b+a)%mod;}uint64_t c=(mod-(a+b)%mod)%mod;put64(nx,c|((mod-(a+c)%mod)%mod)<<32);};
 seal();assert(container(nx,s));nx[100]^=1;assert(!container(nx,s));nx[100]^=1;put64(nx+40,blocks+reserveBlocks);seal();assert(!container(nx,s));
}
'''
 p=t/'geometry.cpp';p.write_text(code);exe=t/'geometry'
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-I',str(R/'UniXNU-b5q/package/B5qUfs'),str(p),'-o',str(exe)],check=True)
 subprocess.run([str(exe)],check=True)
(W/'review29-geometry.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,deployable=False,native_root_authentication_implemented=False,checks=['real-GPT-delta-native-store','10GiB-reserve-rejected-by-addressing','bad-type-GUID-table-refused','NXSB-size-and-checksum-refused']),indent=2)+'\n')
print('PASS native merged geometry/CRC/bounds ASan+UBSan; root authentication not implied')
