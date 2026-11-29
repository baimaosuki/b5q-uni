#!/usr/bin/env python3
"""Read only b5q's primary/backup GPT and two authorized identity headers.

Never writes the device, mounts a volume, repartitions, flashes or reboots it.
Device identities in raw GPT files stay in the private local output directory.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import uuid
import zlib

R=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
from b5q_apfs_layout import SECTOR, _header, metadata_delta


def capture(source, runner=subprocess.run):
    def adb(*args):
        result=runner(['adb',*map(str,args)],capture_output=True,timeout=30)
        if result.returncode:raise ValueError('Read-only ADB request failed')
        return result.stdout
    rows=[line.split()for line in adb('devices').decode().splitlines()[1:]if line.strip()]
    if len(rows)!=1 or len(rows[0])<2 or rows[0][1]not in ('recovery','device'):
        raise ValueError('Exactly one authorized TWRP device must be connected')
    def shell(*args):return adb('shell',*args).decode().strip()
    if shell('getprop','ro.product.device')!='b5q' or not shell('getprop','ro.twrp.version'):
        raise ValueError('Expected Samsung b5q in TWRP')
    names=['userdata','macosroot','esp','boot']
    paths={name:shell('readlink','-f','/dev/block/by-name/'+name)for name in names}
    disk=None
    for name,path in paths.items():
        match=re.fullmatch(r'/dev/block/(sd[a-z])(\d+)',path)
        if not match or disk and match[1]!=disk:raise ValueError('Partition disk identity mismatch')
        disk=match[1]
    if shell('cat','/sys/class/block/'+disk+'/queue/logical_block_size')!='4096':
        raise ValueError('Expected actual 4Kn logical sectors')
    units512=int(shell('cat','/sys/class/block/'+disk+'/size'))
    if units512%8:raise ValueError('Unaligned sysfs512 capacity')
    capacity=units512//8
    hctl=shell('readlink','-f','/sys/class/block/'+disk+'/device').split('/')[-1]
    if not re.fullmatch(r'\d+:\d+:\d+:0',hctl):
        raise ValueError('Actual sysfs does not identify the expected UFS LUN0')
    listing={p['name']:p for p in source['partitions']}
    for name,path in paths.items():
        block=path.split('/')[-1];p=listing[name]
        start=int(shell('cat','/sys/class/block/'+block+'/start'))
        size=int(shell('cat','/sys/class/block/'+block+'/size'))
        if (start,size)!=(p['first_lba']*8,p['size_bytes']//512):
            raise ValueError('Actual sysfs partition bounds differ from saved listing: '+name)
    def disk_read(first,blocks):
        data=adb('exec-out','dd','if=/dev/block/'+disk,'bs=4096','skip='+str(first),'count='+str(blocks),'status=none')
        if len(data)!=blocks*SECTOR:raise ValueError('Incomplete metadata read')
        return data
    # All whole-disk reads are GPT metadata. Partition contents below are only
    # the user-authorized userdata/macOS root identity headers, never EFS etc.
    primary=disk_read(1,1);backup=disk_read(capacity-1,1)
    p=_header(primary,1,capacity-1,capacity);b=_header(backup,capacity-1,1,capacity)
    if p['entries']!=2 or not b['last']<b['entries']<=capacity-1-b['blocks']:
        raise ValueError('Unexpected GPT metadata locations')
    ptable=disk_read(p['entries'],p['blocks']);btable=disk_read(b['entries'],b['blocks'])
    delta=metadata_delta(source,primary,ptable,backup,btable,capacity)
    payloads={'primary-header.bin':primary,'primary-table.bin':ptable,
              'backup-header.bin':backup,'backup-table.bin':btable,
              'protective-mbr.bin':disk_read(0,1)}
    for name in ['userdata','macosroot']:
        data=adb('exec-out','dd','if='+paths[name],'bs=4096','count=1','status=none')
        if len(data)!=4096:raise ValueError('Incomplete authorized identity-header read')
        payloads[name+'-identity-header.bin']=data
    if payloads['userdata-identity-header.bin'][:8]!=b'B5QDATA1':
        raise ValueError('Actual Data identity is not the expected existing B5QDATA1')
    if payloads['macosroot-identity-header.bin'][:8]!=b'SHNGROOT':
        raise ValueError('Actual macOS root identity is not SHNGROOT')
    root=payloads['macosroot-identity-header.bin'];data=payloads['userdata-identity-header.bin']
    if struct.unpack_from('<II',root,8)!=(2,6)or hashlib.sha256(root[:4064]).digest()!=root[4064:]:
        raise ValueError('SHNGROOT identity-header digest/version invalid')
    entry=ptable[(36-1)*p['stride']:36*p['stride']]
    first,last=listing['userdata']['first_lba'],listing['userdata']['last_lba']
    if struct.unpack_from('<4I5Q',data,8)!=(1,3,4096,0,first,last,first+256,last-first+1-256,struct.unpack_from('<Q',root,16)[0]):
        raise ValueError('Data identity-header typed geometry differs')
    if data[64:96]!=hashlib.sha256(root).digest()or data[96:112]!=primary[56:72]or data[112:128]!=entry[16:32]:
        raise ValueError('Data envelope root/GPT identity binding differs')
    if data[128:144]!=uuid.UUID('1552cfee-78ff-48d8-8a6c-694b867d61ac').bytes or not any(data[144:160]):
        raise ValueError('Unexpected Data/container identity')
    if zlib.crc32(data[:4092])!=struct.unpack_from('<I',data,4092)[0]or any(data[160:4092]):
        raise ValueError('Data envelope CRC or reserved bytes invalid')
    result=dict(read_only=True,TWRP_verified=True,device='b5q',logical_sector_bytes=4096,
                disk_capacity_blocks=capacity,LUN=0,sysfs_bounds_verified=True,
                matching_primary_backup_GPT_CRCs=True,listing_matches_actual_GPT=True,
                GPT_write_count=0,partition_write_count=0,
                identity_header_checksums_and_GPT_binding_verified=True,
                root_manifest_signature_verified=False,
                full_Data_backup=False,full_root_backup=False,
                files={n:dict(bytes=len(v),sha256=hashlib.sha256(v).hexdigest())for n,v in payloads.items()},
                proposed_delta=dict(changed_entries=delta['changed_entries'],deployable=False),
                deployable=False)
    return payloads,result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,default=R/'scripts/b5q-install/gpt-input.json')
    p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    out=a.out.resolve()
    if not out.is_relative_to(R)or out==R or out.exists():
        raise ValueError('Capture must use a NEW directory inside the workspace')
    if a.source.is_symlink()or not stat.S_ISREG(a.source.stat().st_mode):
        raise ValueError('Source listing must be a regular file')
    payloads,result=capture(json.loads(a.source.read_text()))
    out.mkdir(parents=True,mode=0o700)
    for name,data in payloads.items():
        with (out/name).open('xb')as f:f.write(data)
        os.chmod(out/name,0o600)
    (out/'capture.json').write_text(json.dumps(result,indent=2)+'\n')
    os.chmod(out/'capture.json',0o600)
    print('PASS actual TWRP b5q GPT backup and identity headers; GPT/partitions unchanged')
    print('Captured metadata is not a full Data backup or a deployable merged boot image')
