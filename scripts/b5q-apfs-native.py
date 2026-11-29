#!/usr/bin/env python3
"""Create and inspect a disposable native APFS System/Data volume-group fixture.

Accepts only a new workspace directory, never a disk/device or phone target.
This is environment evidence, not an installer/boot migration implementation.
"""
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys


def walk(value):
    if isinstance(value,dict):
        yield value
        for item in value.values():yield from walk(item)
    elif isinstance(value,list):
        for item in value:yield from walk(item)


def roles(container,ident):
    matches=[v for v in walk(container)if v.get('DeviceIdentifier')==ident and 'Roles'in v]
    if len(matches)!=1:raise ValueError('Native APFS Roles missing or ambiguous for '+ident)
    return matches[0]['Roles']


def run(out):
    workspace=Path(__file__).resolve().parents[1]
    out=out.resolve()
    if sys.platform!='darwin':raise ValueError('Native APFS fixture requires macOS; Linux is not a substitute')
    if not out.is_relative_to(workspace)or out==workspace or out.exists():
        raise ValueError('Fixture requires a NEW directory inside the checked-out workspace')
    out.mkdir(parents=True)
    records=[];attached=None;passed=False
    def command(name,args,plist=False):
        p=subprocess.run(args,capture_output=True,timeout=120)
        (out/(name+'.stdout')).write_bytes(p.stdout)
        (out/(name+'.stderr')).write_bytes(p.stderr)
        records.append(dict(name=name,command=args,exit_code=p.returncode,
                            stdout_sha256=hashlib.sha256(p.stdout).hexdigest()))
        if p.returncode:raise RuntimeError('Native command failed: '+name+'; see saved first-error output')
        return plistlib.loads(p.stdout)if plist else p.stdout
    try:
        image=out/'fixture.sparseimage';system=out/'system';data=out/'data';scratch=out/'scratch'
        system.mkdir();data.mkdir();scratch.mkdir()
        command('create',['hdiutil','create','-size','8g','-type','SPARSE','-layout','GPTSPUD',
                          '-fs','APFS','-volname','B5QFixtureScratch',str(image)])
        attached_info=command('attach',['hdiutil','attach','-nobrowse','-owners','on',
                                       '-mountpoint',str(scratch),'-plist',str(image)],True)
        entities=attached_info['system-entities']
        attached=next(e['dev-entry']for e in entities if re.fullmatch(r'/dev/disk\d+',e.get('dev-entry','')))
        info=command('scratch-info',['diskutil','info','-plist',str(scratch)],True)
        container=info['APFSContainerReference'];scratchdev=info['DeviceIdentifier']
        if not re.fullmatch(r'disk\d+',container)or not re.fullmatch(container+r's\d+',scratchdev):
            raise ValueError('Unexpected freshly attached APFS identifiers')
        # Build from Data, then create its System sibling. Native Data->System
        # grouping failed -69624 even at 8GiB; preserve that first evidence.
        command('data-create',['sudo','-n','diskutil','apfs','addVolume',container,'APFS',
                               'B5QFixtureData','-role','D','-mountpoint',str(data)])
        data_info=command('data-info',['diskutil','info','-plist',str(data)],True)
        datadev=data_info['DeviceIdentifier']
        if not re.fullmatch(r'disk\d+s\d+',datadev)or data_info['APFSContainerReference']!=container:
            raise ValueError('New Data volume is outside the fixture container')
        # The temporary format volume is no longer needed; remove ONLY its
        # returned fixture node. Group setup may need auxiliary APFS volumes,
        # so the sparse container has ample logical capacity without a full write.
        if scratchdev==datadev:raise ValueError('scratch/Data device alias')
        command('scratch-remove',['sudo','-n','diskutil','apfs','deleteVolume',scratchdev])
        try:
            command('system-create',['sudo','-n','diskutil','apfs','addVolume',container,'APFS',
                                     'B5QFixtureSystem','-role','S','-groupWith',datadev,'-mountpoint',str(system)])
        except RuntimeError:
            command('failed-topology',['diskutil','apfs','list','-plist',container],True)
            command('failed-group-log',['log','show','--last','2m','--style','compact','--predicate',
                    'process == "diskmanagementd" AND (eventMessage CONTAINS[c] "APFS" OR eventMessage CONTAINS[c] "group")'])
            raise
        sys_info=command('system-group-info',['diskutil','info','-plist',str(system)],True)
        sysdev=sys_info['DeviceIdentifier']
        if not re.fullmatch(r'disk\d+s\d+',sysdev)or sys_info['APFSContainerReference']!=container:
            raise ValueError('New System volume is outside the fixture container')
        data_info=command('data-group-info',['diskutil','info','-plist',datadev],True)
        # Record a marker before making this disposable System volume readonly.
        marker=system/'b5q-system-marker';marker.write_bytes(b'immutable fixture\n')
        marker_sha=hashlib.sha256(marker.read_bytes()).hexdigest()
        topology=command('apfs-topology',['diskutil','apfs','list','-plist',container],True)
        groups=command('volume-groups',['diskutil','apfs','listVolumeGroups','-plist',container],True)
        if roles(topology,sysdev)!=['System']or roles(topology,datadev)!=['Data']:
            raise ValueError('Native APFS roles do not describe a System/Data pair')
        group=sys_info.get('APFSVolumeGroupID')
        if not group or group!=data_info.get('APFSVolumeGroupID'):
            raise ValueError('Native APFS group identity missing or unequal; inspect saved native plists')
        if data_info['APFSContainerReference']!=container:
            raise ValueError('System and Data must share their actual APFS container')
        command('system-unmount',['diskutil','unmount',sysdev])
        command('system-readonly',['sudo','-n','diskutil','mount','readOnly','nobrowse',
                                    '-mountPoint',str(system),sysdev])
        ro=command('system-final',['diskutil','info','-plist',str(system)],True)
        if ro.get('WritableVolume')is not False or ro.get('MountPoint')!=str(system):
            raise ValueError('System fixture did not mount readonly')
        try:(system/'must-not-write').write_bytes(b'forbidden');raise AssertionError('readonly write unexpectedly succeeded')
        except OSError as e:
            if e.errno!=errno.EROFS:raise
        destination=data/'Applications';destination.mkdir()
        (destination/'receipt-fixture').write_bytes(b'actual Data write\n')
        if hashlib.sha256(marker.read_bytes()).hexdigest()!=marker_sha:
            raise ValueError('System marker changed')
        stat=os.statvfs(data)
        if stat.f_bavail*stat.f_frsize<190500*1024:raise ValueError('Data fixture lacks package-sized free space')
        command('native-architecture',['uname','-m'])
        command('native-os',['sw_vers'])
        passed=True
        return dict(native_fixture_passed=True,system_device=sysdev,data_device=datadev,
                    real_group=group,system_readonly=True,data_write=True,
                    data_available_bytes=stat.f_bavail*stat.f_frsize,
                    system_marker_sha256=marker_sha,native_groups=groups,
                    complete_installer_acceptance=False,boot_migration_implemented=False,
                    phone_accessed=False,ESP_created=False)
    finally:
        try:
            if attached:
                # Only the whole-device node returned by THIS hdiutil attach.
                command('detach',['hdiutil','detach',attached])
        finally:
            if not attached or records[-1].get('name')=='detach'and records[-1]['exit_code']==0:
                for image in out.glob('fixture.sparseimage'):image.unlink()
            (out/'commands.json').write_text(json.dumps(dict(passed=passed,commands=records),indent=2)+'\n')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    result=run(a.out)
    (a.out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print('PASS disposable native APFS group fixture; full Installer/boot validation remains separate')
