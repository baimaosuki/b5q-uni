#!/usr/bin/env python3
"""Extract only the signed board stand-in from the issued recovery seed.

The new APFS container is a fresh installation. No old Data, accounts or
partitions are copied; this executable remains byte-identical and trusted.
"""
import argparse,hashlib,importlib.util,json,os,plistlib,shutil,subprocess,sys,tempfile
from pathlib import Path

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def stage(core,seed,out):
 if sys.platform!='darwin':raise ValueError('seed extraction requires native macOS hdiutil')
 policy=load('board_seed_policy',Path(__file__).with_name('update-b5q-launchd-seed.py'))
 blob=seed.read_bytes()
 if hashlib.sha256(blob).hexdigest()!=policy.MIGRATED_SEED_HASH:raise ValueError('issued recovery seed SHA256 mismatch')
 packed=load('seed_packed',core/'drivers/DarwinBoot/Test/packed_ramdisk.py')
 logical,extents=packed.regions(blob)
 if logical!=4*2**30:raise ValueError('unexpected recovery seed geometry')
 out.mkdir(parents=True,exist_ok=True)
 with tempfile.TemporaryDirectory(prefix='b5q-native-seed-',dir=out)as td:
  td=Path(td);raw=td/'recovery.img';mount=td/'mount';mount.mkdir()
  with raw.open('wb')as stream:
   stream.truncate(logical)
   for offset,data in extents:stream.seek(offset);stream.write(data)
  response=plistlib.loads(subprocess.check_output(['hdiutil','attach','-readonly','-nobrowse','-noautoopen','-owners','on','-imagekey','diskimage-class=CRawDiskImage','-mountpoint',str(mount),'-plist',str(raw)]))
  device=response['system-entities'][0]['dev-entry']
  try:
   source=mount/'private/var/ngpu/bin/b5q-absentd';body=source.read_bytes()
   if source.is_symlink()or hashlib.sha256(body).hexdigest()!=policy.ABSENTD_HASH:raise ValueError('signed board stand-in identity mismatch')
   subprocess.run(['codesign','--verify','--strict',str(source)],check=True)
   target=out/'b5q-absentd';target.write_bytes(body);target.chmod(0o755)
  finally:subprocess.run(['hdiutil','detach',device],check=True)
 (out/'stand-in.json').write_text(json.dumps(dict(seed_sha256=policy.MIGRATED_SEED_HASH,executable_sha256=policy.ABSENTD_HASH,source='issued read-only recovery seed',hardware_verified=False),indent=2)+'\n')
 return out/'b5q-absentd'
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--unixnu',type=Path,required=True);p.add_argument('--seed',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();stage(a.unixnu.resolve(),a.seed.resolve(),a.out.resolve())
