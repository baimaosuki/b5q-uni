#!/usr/bin/env python3
"""Rebuild kernel/ADT/menu in a verified native payload without rebuilding System/Data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib


def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def fixups(data,rules):
    """Replace only the existing chosen/text-fixups property, preserving every other byte."""
    edits=[]
    def walk(at,parent=None):
        count,children=struct.unpack_from('<II',data,at);at+=8;props={};items=[]
        for _ in range(count):
            begin=at;name,n=struct.unpack_from('<32sI',data,at);at+=36;name=name.rstrip(b'\0').decode()
            assert name not in props and n<=len(data)-at
            props[name]=data[at:at+n];items.append((name,begin,at,n));at+=(n+3)&~3
        name=props['name'].rstrip(b'\0').decode();here='/' if parent is None else parent.rstrip('/')+'/'+name
        if here=='/chosen':
            for name,begin,value,n in items:
                if name=='text-fixups':edits.append((begin,value+((n+3)&~3)))
        for _ in range(children):at=walk(at,here)
        return at
    assert walk(0)==len(data) and len(edits)==1
    body=b''.join(r.encode()+b'\0' for r in rules);begin,end=edits[0]
    return data[:begin]+struct.pack('<32sI',b'text-fixups',len(body))+body+bytes((-len(body))%4)+data[end:]


def menu_args(text,line):
    before=tomllib.loads(text);old=[e['args'] for e in before['entry'] if e.get('type')=='xnu']
    assert len(old)==1 and len(line.encode())<=1023
    needle='args = '+json.dumps(old[0]);assert text.count(needle)==1
    updated=text.replace(needle,'args = '+json.dumps(line));after=tomllib.loads(updated)
    expected=json.loads(json.dumps(before));next(e for e in expected['entry'] if e.get('type')=='xnu')['args']=line
    assert after==expected
    return updated


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('unixnu','device','source','font-source'):p.add_argument('--'+n,type=Path,required=True)
    a=p.parse_args();core,device,source=a.unixnu.resolve(),a.device.resolve(),a.source.resolve()
    sys.path[:0]=[str(core/'scripts'),str(device/'scripts')]
    from unixnu.cli import parser,prepare
    from unixnu.config import Context
    from unixnu import payload,ramdisk,kernel,feeds,patches,pipeline
    from b5q_display import prepare as prepare_display,runtime_reusable
    ctx=Context(parser().parse_args(['build','payload','--device',str(device),'--os','macos-27.3-26C5035r']))
    template=json.loads((source/'template-source.json').read_text())
    for n,h in template['files'].items():assert sha(source/n)==h,n
    prior=json.loads((source/'package.manifest.json').read_text())
    report=json.loads((source/'payload/payload.json').read_text())
    assert prior['os_profile']=='macos-27.3-26C5035r'
    assert prior['storage']['layout']=='native APFS System/Data group'
    geometry=ctx.board['userdata'];layout=json.loads((source/'native-system/disk.json').read_text())
    assert (prior['storage']['partition_first'],prior['storage']['partition_last'])==(geometry['first_lba'],geometry['last_lba'])
    assert layout['bytes']==ctx.board['payload']['runtime']['data_bytes']
    assert sha(source/'payload/payload.img')==prior['outputs']['payload.img']['sha256']==report['payload_sha256']
    prepare(ctx,['payload']);prepare_display(ctx.tree)
    kernel.require_adreno_abi(ctx.work/'kernel/kernel.macho',kernel.adreno_abi_sha256(ctx))
    runtime=ctx.work/'runtime';generated=json.loads((runtime/'generated.json').read_text())
    inputs=json.loads((runtime/'inputs.json').read_text())['inputs']
    for n,row in inputs.items():assert sha(Path(row['path']))==row['sha256'],n
    assert runtime_reusable(ctx.tree,Path(generated['gpu_addon']))
    assert sha(Path(generated['gpu_addon']))==json.loads((source/'native-system/build-inputs.json').read_text())['addon_sha256']
    line=payload.check_args(ctx.board['payload']['kernel_args']);out=ctx.work/'payload';out.mkdir(exist_ok=True)
    target=out/'payload.img';payload.begin_build(ctx)
    def run(*args,**kw):subprocess.run(list(map(str,args)),check=True,**kw)
    with tempfile.TemporaryDirectory(prefix='native-payload-',dir=out) as td:
        t=Path(td);image=source/'payload/payload.img'
        if ramdisk.packed(image):raw=t/'template.fat';ramdisk.decode(image,raw);image=raw
        run('mcopy','-s','-i',image,'::/EFI',t)
        boot=t/'EFI/UniXNU';assets=boot/'Payloads'
        for n,key in [('kernel.macho','payload_kernel_sha256'),('kernel.macho.adt','adt_sha256'),('kernel.macho.trustcache','trust_cache_sha256'),('scratch-data.img','data_ramdisk_sha256')]:
            assert sha(assets/n)==report[key],n
        assert sha(assets/'kernel.macho.trustcache')==inputs['trust_cache']['sha256']
        assert sha(assets/'scratch-data.img')==inputs['data_ramdisk']['sha256']
        shutil.copyfile(ctx.work/'kernel/kernel.macho',assets/'kernel.macho')
        env=dict(os.environ,**kernel.version_env({},ctx),UNIXNU_UEFI=str(a.font_source.resolve()))
        run(sys.executable,ctx.tree/'scripts/patch-xnu-entry-probe.py',assets/'kernel.macho','--no-reset','--panic-screen',env=env)
        run(sys.executable,ctx.tree/'scripts/seal-source-crypto-kernel.py',assets/'kernel.macho','--kernel-args',line,env=env)
        adt=assets/'kernel.macho.adt';adt.write_bytes(fixups(adt.read_bytes(),ctx.board['payload']['text_fixups']))
        menu=boot/'unixnu.toml';menu.write_text(menu_args(menu.read_text(),line))
        shutil.copyfile(image,target)
        for n in ('kernel.macho','kernel.macho.crypto-hmac.json','kernel.macho.adt'):
            path=assets/n
            if path.is_file():run('mcopy','-o','-i',target,path,'::/EFI/UniXNU/Payloads/'+n)
        run('mcopy','-o','-i',target,menu,'::/EFI/UniXNU/unixnu.toml')
        report.update(kernel_sha256=sha(ctx.work/'kernel/kernel.macho'),payload_kernel_sha256=sha(assets/'kernel.macho'),
            adt_sha256=sha(adt),kernel_args=line,payload_sha256=sha(target),payload_bytes=target.stat().st_size,
            native_template_source=template,system_rebuilt=False,runtime_rebuilt=False)
    (out/'payload.json').write_text(json.dumps(report,indent=2)+'\n');payload.finish_build(ctx)
    native=ctx.work/'native-system';shutil.copytree(source/'native-system',native,dirs_exist_ok=True)
    modules=feeds.resolve(ctx);plan=patches.plan(ctx,modules)
    manifest=pipeline.write_manifest(ctx,modules,plan,{'kernel.macho':ctx.work/'kernel/kernel.macho','payload.img':target})
    data=json.loads(manifest.read_text());data['storage']=prior['storage'];data['hardware_tested']=False
    data['runtime_build']=dict(source='SHA-verified completed runtime and native payload',reuse=template,
        kernel_recompiled=True,runtime_rebuilt=False,system_rebuilt=False)
    manifest.write_text(json.dumps(data,indent=2)+'\n')
    print('Built current native payload; unchanged real System/Data/addon/trust/UUID reused')


if __name__=='__main__':main()
