# SPDX-License-Identifier: MIT
"""Read-only 26C5035r dyld mappings for source-bound Review25 binary checks.
Slide-v5 decoding follows Apple's dyld_cache_format.h; no image is rewritten.
"""
import mmap,struct,re,json
from pathlib import Path
from capstone import Cs,CS_ARCH_ARM64,CS_MODE_ARM
D=Path(__file__).resolve().parents[2]/'inputs/macos-27.3-26C5035r/shared-cache'
files=[];maps=[]
for p in sorted(D.glob('dyld_shared_cache_arm64e*')):
 if not re.fullmatch(r'dyld_shared_cache_arm64e(?:\.\d+(?:\.dylddata|\.dyldreadonly|\.dyldlinkedit)?)?',p.name):continue
 f=p.open('rb');b=mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ);files.append((p,f,b))
 off,n=struct.unpack_from('<II',b,312)
 for i in range(n):
  va,size,fo,so,ss,flags,mp,ip=struct.unpack_from('<6Q2I',b,off+i*56)
  ver=struct.unpack_from('<I',b,so)[0] if ss else 0
  base=struct.unpack_from('<Q',b,so+16)[0] if ver==5 else 0
  maps.append((va,va+size,fo,b,p.name,ver,base))
main=next(b for p,f,b in files if p.name=='dyld_shared_cache_arm64e');region=struct.unpack_from('<Q',main,224)[0]
def read(va,n):
 for lo,hi,fo,b,*rest in maps:
  if lo<=va and va+n<=hi:return b[fo+va-lo:fo+va-lo+n]
 raise ValueError(hex(va)+' unbacked')
def ptr(va):
 raw=struct.unpack('<Q',read(va,8))[0]
 for lo,hi,fo,b,name,ver,base in maps:
  if lo<=va<hi:
   if ver==5:return base+(raw&((1<<34)-1)) if raw else 0
   if ver:raise ValueError('unsupported slide '+str(ver))
   return raw

def string(va):
 try:return read(va,256).split(b'\0')[0].decode(errors='replace')
 except ValueError:return '?'
def sections(va):
 n,size=struct.unpack('<II',read(va+16,8));b=read(va+32,size);off=0;out=[]
 for i in range(n):
  cmd,sz=struct.unpack_from('<II',b,off)
  if cmd==0x19:
   seg=b[off+8:off+24].rstrip(b'\0').decode();nsec=struct.unpack_from('<I',b,off+64)[0]
   for j in range(nsec):
    at=off+72+j*80;name=b[at:at+16].rstrip(b'\0').decode();addr,length=struct.unpack_from('<QQ',b,at+32);out.append((seg,name,addr,length))
  off+=sz
 return out
images={};off,n=struct.unpack_from('<II',main,448)
for i in range(n):
 va,_,_,po,_=struct.unpack_from('<3Q2I',main,off+i*32);name=main[po:main.find(b'\0',po)].decode();images[name]=va
cs=Cs(CS_ARCH_ARM64,CS_MODE_ARM);cs.detail=True;cs.skipdata=True
if __name__=='__main__':
 print('region',hex(region),'images',len(images),'maps',len(maps))
 for name,va in images.items():
  if any(x in name for x in ['/QuartzCore.framework/','/MetalKit.framework/','/Tungsten.framework/','/Metal.framework/','/RenderBox.framework/']):
   print(name,hex(va),sections(va))
