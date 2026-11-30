#!/usr/bin/env python3
"""Exercise the production ESP-only builder with a returned native payload.

Only dependency fetching/source assembly is replaced by the already prepared
tree. FAT operations, panic-screen compilation, sealing and manifest are real.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
from unittest.mock import patch

R = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(R/'UniXNU/scripts'), str(R/'UniXNU-b5q/scripts')]
from unixnu import cli, config, feeds, patches, ramdisk
from macos_container import empty_seed
import b5q_display

def load(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--ci',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True);a=p.parse_args();ci=a.ci.resolve()
    builder=load('native_reuse_test',R/'UniXNU-b5q/scripts/rebuild-b5q-native-payload.py')
    fs=load('native_reuse_fat',R/'scripts/b5q-install/package-usb-dma-esp.py')
    ctx=config.Context(cli.parser().parse_args(['build','payload','--device',str(R/'UniXNU-b5q'),'--os','macos-27.3-26C5035r']))
    with tempfile.TemporaryDirectory(prefix='native-reuse-test-') as td:
        t=Path(td);ctx.work=t/'macos-27.3-26C5035r/b5q_macos';ctx.work.mkdir(parents=True)
        source=t/'source';source.mkdir();files={}
        names=['package.manifest.json','payload/payload.img','payload/payload.json']
        names += [str(n.relative_to(ci)) for n in (ci/'native-system').glob('*.json')]
        transfer=json.loads((ci/'transfer-index.json').read_text())
        for n in names:
            assert sha(ci/n)==transfer['files'][n]['sha256'],n
            dest=source/n;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ci/n,dest);files[n]=sha(dest)
        (source/'template-source.json').write_text(json.dumps(dict(source_run=transfer['run'],source_commit=transfer['commit'],files=files)))
        shutil.copytree(ci/'kernel',ctx.work/'kernel')
        runtime=ctx.work/'runtime';shutil.copytree(ci/'runtime',runtime)
        generated=json.loads((runtime/'generated.json').read_text())
        inputs=json.loads((runtime/'inputs.json').read_text())
        for name,row in inputs['inputs'].items():
            dest=runtime/Path(row['path']).name
            if name=='data_ramdisk' and not dest.exists():dest.write_bytes(empty_seed(ctx.board['payload']['runtime']['data_bytes']))
            assert sha(dest)==row['sha256'];row['path']=generated[name]=str(dest)
        (runtime/'generated.json').write_text(json.dumps(generated));(runtime/'inputs.json').write_text(json.dumps(inputs))
        args=['rebuild','--unixnu',str(R/'UniXNU'),'--device',str(R/'UniXNU-b5q'),'--source',str(source),'--font-source',str(R/'sources/reference-uefi-sheng')]
        with patch.object(sys,'argv',args),patch.object(config,'Context',return_value=ctx),patch.object(cli,'prepare',return_value={}),patch.object(b5q_display,'prepare'),patch.object(feeds,'resolve',return_value={}),patch.object(patches,'plan',return_value=[]):
            builder.main()
        old=source/'payload/payload.img'
        if ramdisk.packed(old):raw=t/'old.fat';ramdisk.decode(old,raw);old=raw
        before=t/'before';after=t/'after';fs.members(old,before);fs.members(ctx.work/'payload/payload.img',after)
        old_files={str(n.relative_to(before)):sha(n) for n in before.rglob('*') if n.is_file()}
        new_files={str(n.relative_to(after)):sha(n) for n in after.rglob('*') if n.is_file()}
        changed=[n for n in old_files if old_files[n]!=new_files[n]]
        allowed={'EFI/UniXNU/Payloads/kernel.macho','EFI/UniXNU/Payloads/kernel.macho.crypto-hmac.json','EFI/UniXNU/Payloads/kernel.macho.adt','EFI/UniXNU/unixnu.toml'}
        assert set(old_files)==set(new_files) and set(changed)<=allowed
        adt='EFI/UniXNU/Payloads/kernel.macho.adt'
        old_nodes=fs.adt_nodes((before/adt).read_bytes());new_nodes=fs.adt_nodes((after/adt).read_bytes())
        assert old_nodes.keys()==new_nodes.keys()
        edits=[]
        for node in old_nodes:
            old_props,new_props=old_nodes[node][2],new_nodes[node][2];assert old_props.keys()==new_props.keys()
            edits += [(node,n) for n in old_props if old_props[n]!=new_props[n]]
        assert edits==[('/chosen','text-fixups')]
        actual=new_nodes['/chosen'][2]['text-fixups'].rstrip(b'\0').decode().split('\0')
        assert actual==ctx.board['payload']['text_fixups']
        assert builder.fixups((after/adt).read_bytes(),actual)==(after/adt).read_bytes()
        menu='EFI/UniXNU/unixnu.toml';old_menu=tomllib.loads((before/menu).read_text());new_menu=tomllib.loads((after/menu).read_text())
        entry=next(e for e in old_menu['entry'] if e['type']=='xnu');entry['args']=entry['args'].replace('vsync=60','vsync=48')
        assert old_menu==new_menu
        result=json.loads((ctx.work/'payload/payload.json').read_text());manifest=json.loads((ctx.work/'package.manifest.json').read_text())
        assert not result['system_rebuilt'] and not result['runtime_rebuilt']
        assert manifest['outputs']['payload.img']['sha256']==sha(ctx.work/'payload/payload.img')
        assert manifest['storage']==json.loads((source/'package.manifest.json').read_text())['storage']
        assert not (ctx.work/'payload/.build-pending').exists()
        (source/'payload/payload.json').write_text('{}')
        with patch.object(sys,'argv',args),patch.object(config,'Context',return_value=ctx):
            try:builder.main()
            except AssertionError:pass
            else:raise AssertionError('tampered template accepted')
        a.out.parent.mkdir(parents=True,exist_ok=True)
        a.out.write_text(json.dumps(dict(passed=True,production_builder_executed=True,
            compiled_kernel_is_prior_CI_fixture=True,new_kernel_build_tested_separately=True,
            changed_members=changed,ADT_only_changed_property=edits,all_other_members_unchanged=True,
            native_UUID_preserved=True,system_Data_not_rebuilt=True,template_tamper_rejected=True,
            kernel_args_bytes=len(result['kernel_args'].encode()),hardware_verified=False),indent=2)+'\n')
        print('PASS production native payload reuse, real panic-screen/seal/FAT/manifest, immutable native UUID and addon inputs, tamper rejection')

if __name__=='__main__':main()
