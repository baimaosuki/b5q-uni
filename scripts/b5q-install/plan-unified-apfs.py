#!/usr/bin/env python3
"""Generate an offline unified APFS plan, optionally using captured GPT files.

Never opens a device, changes a partition table or migrates a filesystem.
"""
import argparse
import json
from pathlib import Path
import stat
import sys

R=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
from b5q_apfs_layout import layout, metadata_delta, sha


def regular(path, limit):
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size > limit:
        raise ValueError('Only bounded regular captured input files are accepted')
    return path.read_bytes()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,default=R/'scripts/b5q-install/gpt-input.json')
    p.add_argument('--out',type=Path,default=R/'artifacts/b5q-unified-apfs-plan')
    p.add_argument('--primary-header',type=Path)
    p.add_argument('--primary-table',type=Path)
    p.add_argument('--backup-header',type=Path)
    p.add_argument('--backup-table',type=Path)
    p.add_argument('--capacity-blocks',type=int)
    a=p.parse_args();source_bytes=regular(a.source,1048576);source=json.loads(source_bytes)
    result=layout(source)
    result['source']['listing_sha256']=sha(source_bytes)
    result['source']['planner_sha256']=sha(Path(__file__).read_bytes())
    result['source']['layout_module_sha256']=sha((R/'UniXNU-b5q/scripts/b5q_apfs_layout.py').read_bytes())
    captures=[a.primary_header,a.primary_table,a.backup_header,a.backup_table,a.capacity_blocks]
    if any(v is not None for v in captures) and not all(v is not None for v in captures):
        raise ValueError('Both GPT headers, both complete tables and capacity must be supplied together')
    delta=None
    if all(v is not None for v in captures):
        delta=metadata_delta(source,regular(a.primary_header,4096),regular(a.primary_table,1048576),
                             regular(a.backup_header,4096),regular(a.backup_table,1048576),a.capacity_blocks)
    out=a.out.resolve()
    if not out.is_relative_to(R) or out==R or out.exists():
        raise ValueError('Output must be a NEW directory inside this workspace')
    out.mkdir(parents=True)
    (out/'layout.json').write_text(json.dumps(result,indent=2)+'\n')
    if delta:(out/'gpt-metadata-delta.json').write_text(json.dumps(delta,indent=2)+'\n')
    print('Offline APFS target:',result['target']['bytes'],'bytes;',result['target']['GiB_binary'],'GiB;',
          '4Kn LBA',str(result['target']['first_lba'])+'..'+str(result['target']['last_lba']))
    reserve=result['reserved_tail']
    print('Reserved tail:',reserve['bytes'],'bytes;',reserve['blocks'],'4Kn blocks;',
          'LBA',str(reserve['first_lba'])+'..'+str(reserve['last_lba']),'; unallocated, unformatted, unused')
    print('NOT DEPLOYABLE: compatible boot/root authentication, actual Data migration and recovery remain required')


if __name__=='__main__':main()
