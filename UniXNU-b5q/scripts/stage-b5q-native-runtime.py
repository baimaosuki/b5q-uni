#!/usr/bin/env python3
"""Reuse a SHA-verified completed runtime independently of kernel link success."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',type=int,required=True)
    p.add_argument('--commit',required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--payload-out',type=Path,help='Also preserve a successful native payload template; no System/Data reconstruction')
    a=p.parse_args()
    base='https://api.github.com/repos/baimaosuki/b5q-uni'
    headers={'Authorization':'Bearer '+os.environ['GH_TOKEN'],'User-Agent':'b5q-native-runtime'}
    def api(path):
        with urllib.request.urlopen(urllib.request.Request(base+path,headers=headers),timeout=90) as f:
            return json.load(f)
    info=api('/actions/runs/'+str(a.run))
    assert info['status']=='completed' and info['head_sha']==a.commit
    rows=api('/actions/runs/'+str(a.run)+'/artifacts?per_page=100')['artifacts']
    artifact,=[r for r in rows if r['name']==f'b5q-build-{a.run}' and not r['expired']]
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs): return None
    with tempfile.TemporaryDirectory(prefix='native-runtime-') as td:
        archive=Path(td)/'build.zip'
        try:
            response=urllib.request.build_opener(NoRedirect).open(urllib.request.Request(
                base+'/actions/artifacts/'+str(artifact['id'])+'/zip',headers=headers),timeout=90)
        except urllib.error.HTTPError as error:
            if error.code!=302: raise
            url=error.headers['Location'];host=urllib.parse.urlsplit(url)
            assert host.scheme=='https' and any((host.hostname or '').endswith(s) for s in
                ('.githubusercontent.com','.blob.core.windows.net','.amazonaws.com'))
            response=urllib.request.urlopen(url,timeout=120)
        with response,archive.open('wb') as f:
            shutil.copyfileobj(response,f,8<<20)
        with archive.open('rb') as f: digest=hashlib.file_digest(f,'sha256').hexdigest()
        assert artifact['digest']=='sha256:'+digest
        a.out.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(archive) as z:
            metas=[Path(v.filename) for v in z.infolist() if v.filename.endswith('/runtime/generated.json')]
            assert len(metas)==1
            prefix=metas[0].parent
            for v in z.infolist():
                name=Path(v.filename)
                assert not name.is_absolute() and '..' not in name.parts
                assert stat.S_IFMT(v.external_attr>>16)!=stat.S_IFLNK
                if v.is_dir() or not name.is_relative_to(prefix): continue
                rel=name.relative_to(prefix)
                assert len(rel.parts)==1, 'Only final runtime files may be reused'
                target=a.out/rel
                if target.exists(): raise ValueError('Refuse existing runtime output: '+str(rel))
                with z.open(v) as source,target.open('xb') as output:
                    shutil.copyfileobj(source,output,8<<20)
            if a.payload_out:
                assert info['conclusion']=='success','Payload template requires successful source CI'
                a.payload_out.mkdir(parents=True,exist_ok=False)
                work=prefix.parent;files={}
                allowed={'package.manifest.json','payload/payload.img','payload/payload.json'}
                for v in z.infolist():
                    name=Path(v.filename)
                    if v.is_dir() or not name.is_relative_to(work):continue
                    rel=name.relative_to(work)
                    if rel.as_posix() not in allowed and not (rel.parent==Path('native-system') and rel.suffix=='.json'):continue
                    assert not name.is_absolute() and '..' not in name.parts
                    assert stat.S_IFMT(v.external_attr>>16)!=stat.S_IFLNK
                    target=a.payload_out/rel;target.parent.mkdir(parents=True,exist_ok=True)
                    with z.open(v) as source,target.open('xb') as output:shutil.copyfileobj(source,output,8<<20)
                    with target.open('rb') as f:files[rel.as_posix()]=hashlib.file_digest(f,'sha256').hexdigest()
                assert allowed<=files.keys() and 'native-system/disk.json'in files
                (a.payload_out/'template-source.json').write_text(json.dumps(dict(source_run=a.run,
                    source_commit=a.commit,artifact_sha256=digest,files=files),indent=2)+'\n')
        source_inputs=json.loads((a.out/'inputs.json').read_text())
        generated=json.loads((a.out/'generated.json').read_text())
        original_metadata=dict(inputs_sha256=hashlib.sha256((a.out/'inputs.json').read_bytes()).hexdigest(),
                               generated_sha256=hashlib.sha256((a.out/'generated.json').read_bytes()).hexdigest())
        for name,item in source_inputs['inputs'].items():
            candidate=a.out/Path(item['path']).name
            if name=='data_ramdisk' and not candidate.exists():
                import struct
                candidate.write_bytes(struct.pack('<8sIIQQ',b'DBRDISK1',1,4096,230379749376,0))
            with candidate.open('rb') as f: actual=hashlib.file_digest(f,'sha256').hexdigest()
            assert actual==item['sha256'],name
            assert Path(generated[name]).name==candidate.name,name
            item['path']=str(candidate.resolve());generated[name]=str(candidate.resolve())
        (a.out/'inputs.json').write_text(json.dumps(source_inputs,indent=2)+'\n')
        (a.out/'generated.json').write_text(json.dumps(generated,indent=2)+'\n')
        (a.out/'native-runtime-source.json').write_text(json.dumps(dict(source_run=a.run,
            source_commit=a.commit,artifact_id=artifact['id'],artifact_sha256=digest,
            original_metadata=original_metadata,input_SHA_verified=True,
            kernel_link_success_required=False,runtime_recompiled=False),indent=2)+'\n')
    print('Verified and reused completed native runtime; no kernel compilation')


if __name__=='__main__': main()
