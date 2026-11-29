#!/usr/bin/env python3
"""Build the upstream native APFS layout using the just-built runtime addon.

Native macOS tools create real System/Data roles and volume-group metadata.
Only workspace image files are involved. Export allocated extents for ordinary
Actions artifact transport, so a230GiB sparse logical image is not uploaded as
230GiB of zeros. The result is not hardware qualification.
"""
import argparse,hashlib,json,os,subprocess,sys,tempfile,tomllib
from pathlib import Path

def completed_runtime(ctx):
 from b5q_display import runtime_reusable
 directory=ctx.work/'runtime'
 generated=json.loads((directory/'generated.json').read_text())
 inputs=json.loads((directory/'inputs.json').read_text())['inputs']
 for name in ('data_ramdisk','gpu_addon','trust_cache'):
  item=inputs[name];path=Path(item['path'])
  if not path.is_file()or hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']:
   raise ValueError('native container runtime input changed: '+name)
  if Path(generated[name]).resolve()!=path.resolve():
   raise ValueError('native container generated input differs: '+name)
 addon=Path(generated['gpu_addon'])
 if not runtime_reusable(ctx.tree,addon):raise ValueError('native container addon differs from the selected current Metal sources')
 return addon

def export(source,out,ranges):
 rows=[];piece=512<<20
 with source.open('rb',buffering=0)as stream:
  for first,last in ranges(stream,0,source.stat().st_size):
   while first<last:
    length=min(piece,last-first);name=f'extent-{len(rows):04d}.bin';p=out/name;h=hashlib.sha256();left=length;stream.seek(first)
    with p.open('xb')as target:
     while left:
      b=stream.read(min(8<<20,left))
      if not b:raise ValueError('short sparse container read')
      target.write(b);h.update(b);left-=len(b)
    rows.append(dict(file=name,offset=first,bytes=length,sha256=h.hexdigest()));first+=length
 record=dict(format='b5q-native-file-extents-v1',bytes=source.stat().st_size,extents=rows,allocated_bytes=sum(r['bytes']for r in rows),hardware_verified=False)
 (out/'transport.json').write_text(json.dumps(record,indent=2)+'\n');return record

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--unixnu',type=Path,required=True);p.add_argument('--device',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 if sys.platform!='darwin':raise ValueError('native APFS construction requires macOS')
 core=a.unixnu.resolve();device=a.device.resolve();out=a.out.resolve();out.parent.mkdir(parents=True,exist_ok=True)
 sys.path[:0]=[str(core/'scripts'),str(device/'scripts')]
 from unixnu.cli import parser
 from unixnu.config import Context
 from unixnu.ipsw import Ipsw
 ctx=Context(parser().parse_args(['build','payload','--device',str(device),'--os','macos-27.3-26C5035r']))
 addon=completed_runtime(ctx)
 source=Ipsw(ctx);spec=ctx.board['payload']['runtime'];geometry=ctx.board['userdata']
 command=['sudo','-n',sys.executable,str(ctx.tree/'scripts/make-macos-disk.py'),
  '--os-image',str(source.disk_image('OS')),'--systemos',str(source.disk_image('Cryptex1,SystemOS')),
  '--appos',str(source.disk_image('Cryptex1,AppOS')),'--source-uuid',geometry['source_system_uuid'],
  '--addon',str(addon),'--device',str(device),'--log-reserve-mib','0','--size-bytes',str(spec['data_bytes']),
  '--skip-setup','--user',os.environ.get('B5Q_INSTALL_USER','baimao:1234'),'--auto-login',str(out)]
 from b5q_native_policy import stage as stage_policy
 with tempfile.TemporaryDirectory(prefix='native-policy-',dir=out.parent)as temporary:
  policies=stage_policy(Path(temporary)/'policy')
  command[-1:-1]=['--launchd-policy-dir',str(policies)]
  subprocess.run(command,check=True)
 # Reuse the exact upstream serialization/prefix path, including all byte
 # geometry checks. The CoW clone consumes no second full container copy.
 subprocess.run([str(core/'unixnu'),'build','userdata','--device',str(device),'--os','macos-27.3-26C5035r','--apfs-container',str(out)],check=True)
 sys.path.insert(0,str(ctx.tree/'scripts'));from macos_container import data_ranges,read_layout
 layout=read_layout(out,expected_bytes=spec['data_bytes'],expected_source_uuid=geometry['source_system_uuid'])
 from unixnu.userdata import paths
 image=paths(ctx)[1];receipt=export(image,out,data_ranges)
 (out/'build-inputs.json').write_text(json.dumps(dict(addon_sha256=hashlib.sha256(addon.read_bytes()).hexdigest(),container_bytes=layout['bytes'],gpt_first=geometry['first_lba'],gpt_last=geometry['last_lba'],tail_bytes=10*2**30,storage_image=str(image),transport_bytes=receipt['allocated_bytes'],hardware_verified=False),indent=2)+'\n')
 print('Built real native APFS System/Data group; allocated extents exported for local image reconstruction')
if __name__=='__main__':main()
