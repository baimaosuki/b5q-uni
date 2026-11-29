#!/usr/bin/env python3
"""Retrieve the independent native image, verify its pairing and reconstruct sparsely."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',type=int,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--runtime',type=Path,required=True)
    a=p.parse_args()
    base='https://api.github.com/repos/baimaosuki/b5q-uni'
    headers={'Authorization':'Bearer '+os.environ['GH_TOKEN'],'User-Agent':'b5q-native-system'}
    def api(path):
        with urllib.request.urlopen(urllib.request.Request(base+path,headers=headers),timeout=90) as f:return json.load(f)
    for _ in range(270):
        info=api('/actions/runs/'+str(a.run))
        if info['status']=='completed':break
        time.sleep(20)
    assert info['status']=='completed' and info['conclusion']=='success','Native image job must succeed'
    rows=api('/actions/runs/'+str(a.run)+'/artifacts?per_page=100')['artifacts']
    artifact,=[r for r in rows if r['name']==f'b5q-native-system-{a.run}' and not r['expired']]
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):return None
    with tempfile.TemporaryDirectory(prefix='native-system-') as td:
        archive=Path(td)/'system.zip'
        try:
            response=urllib.request.build_opener(NoRedirect).open(urllib.request.Request(
                base+'/actions/artifacts/'+str(artifact['id'])+'/zip',headers=headers),timeout=90)
        except urllib.error.HTTPError as error:
            if error.code!=302:raise
            url=error.headers['Location'];host=urllib.parse.urlsplit(url)
            assert host.scheme=='https' and any((host.hostname or '').endswith(s) for s in
                ('.githubusercontent.com','.blob.core.windows.net','.amazonaws.com'))
            response=urllib.request.urlopen(url,timeout=120)
        with response,archive.open('wb') as f:shutil.copyfileobj(response,f,8<<20)
        with archive.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
        assert artifact['digest']=='sha256:'+digest
        a.out.mkdir(parents=True,exist_ok=False)
        with zipfile.ZipFile(archive) as z:
            layouts=[Path(v.filename) for v in z.infolist() if v.filename.endswith('/native-system/disk.json')]
            assert len(layouts)==1;prefix=layouts[0].parent
            for v in z.infolist():
                name=Path(v.filename)
                assert not name.is_absolute() and '..' not in name.parts
                assert stat.S_IFMT(v.external_attr>>16)!=stat.S_IFLNK
                if v.is_dir() or not name.is_relative_to(prefix):continue
                rel=name.relative_to(prefix);assert len(rel.parts)==1
                with z.open(v) as source,(a.out/rel).open('xb') as output:shutil.copyfileobj(source,output,8<<20)
    layout=json.loads((a.out/'disk.json').read_text())
    assert layout['format']=='UniXNU.NativeAPFS.v1' and layout['bytes']==230379749376
    assert layout['userdata_bytes']==230390984704
    inputs=json.loads((a.out/'build-inputs.json').read_text())
    generated=json.loads((a.runtime/'generated.json').read_text())
    with Path(generated['gpu_addon']).open('rb') as f:addon_sha=hashlib.file_digest(f,'sha256').hexdigest()
    assert addon_sha==inputs['addon_sha256'],'System image and kernel runtime are not paired'
    module=Path(__file__).with_name('reconstruct-b5q-native-system.py')
    spec=importlib.util.spec_from_file_location('native_reconstruct',module)
    reader=importlib.util.module_from_spec(spec);spec.loader.exec_module(reader)
    reader.reconstruct(a.out,a.out/'data-store.img',layout['userdata_bytes'])
    import struct
    (a.out/'scratch-data.img').write_bytes(struct.pack('<8sIIQQ',b'DBRDISK1',1,4096,layout['bytes'],0))
    (a.out/'independent-system-source.json').write_text(json.dumps(dict(source_run=a.run,
        source_commit=info['head_sha'],artifact_sha256=digest,addon_sha256=addon_sha,
        sparse_transport_verified=True,kernel_build_dependency=False),indent=2)+'\n')
    print('Verified native image reused; runtime matched; sparse store reconstructed')


if __name__=='__main__':main()
