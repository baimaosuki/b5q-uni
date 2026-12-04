#!/usr/bin/env python3
"""Rebuild kernel/ADT/menu in a verified native payload without rebuilding System/Data."""
import argparse
import hashlib
import importlib.util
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


def fixups(data,rules,options=None,properties=None):
    """Update selected board handoff properties; preserve native volume identities."""
    replacements={'text-fixups':b''.join(r.encode()+b'\0' for r in rules)}
    if options is not None:
        replacements['darwinboot-memory-outside']=bytes(16*options['owned_memory_outside_ranges'])
        replacements['darwinboot-memory-outside-kept']=b''.join(
            struct.pack('<QQ',*[int(v,0) for v in row.split(':')])
            for row in options['owned_memory_outside_reserved'])
    replacements={('/chosen',k):v for k,v in replacements.items()}
    if properties:
        for key in ('b5q-audio-dma-state','b5q-video-dma-state'):
            replacements[('/chosen',key)]=bytes.fromhex(properties['chosen']['bytes'][key])
        for key,value in properties['product']['string'].items():
            replacements[('/product',key)]=value.encode()+b'\0'
        for key,value in properties.get('defaults',{}).get('u32',{}).items():
            replacements[('/defaults',key)]=struct.pack('<I',value)
    edits=[]
    def walk(at,parent=None):
        count,children=struct.unpack_from('<II',data,at);at+=8;props={};items=[]
        for _ in range(count):
            begin=at;name,n=struct.unpack_from('<32sI',data,at);at+=36;name=name.rstrip(b'\0').decode()
            assert name not in props and n<=len(data)-at
            props[name]=data[at:at+n];items.append((name,begin,at,n));at+=(n+3)&~3
        name=props['name'].rstrip(b'\0').decode();here='/' if parent is None else parent.rstrip('/')+'/'+name
        for name,begin,value,n in items:
            if (here,name) in replacements:edits.append((begin,value+((n+3)&~3),(here,name)))
        for _ in range(children):at=walk(at,here)
        return at
    assert walk(0)==len(data) and {n for _,_,n in edits}==set(replacements)
    for begin,end,key in sorted(edits,reverse=True):
        body=replacements[key];name=key[1]
        data=data[:begin]+struct.pack('<32sI',name.encode(),len(body))+body+bytes((-len(body))%4)+data[end:]
    return data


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
    p.add_argument('--metal-overlay',type=Path)
    p.add_argument('--keep-prior-plugin-cdhash',action='append',default=[],help='Trust the one previously installed plugin during the first boot')
    a=p.parse_args();core,device,source=a.unixnu.resolve(),a.device.resolve(),a.source.resolve()
    sys.path[:0]=[str(core/'scripts'),str(device/'scripts')]
    from unixnu.cli import parser,prepare
    from unixnu.config import Context
    from unixnu import payload,ramdisk,kernel,feeds,patches,pipeline
    from b5q_display import prepare as prepare_display,runtime_reusable,runtime_source_id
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
    if a.metal_overlay:
        overlay_meta=json.loads((a.metal_overlay/'overlay.json').read_text())
        assert overlay_meta.get('passed') and overlay_meta.get('baseline_metal_source_sha256')==runtime_source_id(ctx.tree)
    else:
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
        overlay_report=None
        if a.metal_overlay:
            from b5q_display import pair_overlay_trust as pair
            overlay_report=pair(ctx.tree,ctx.tree,a.metal_overlay,assets/'kernel.macho.trustcache',keep_prior_plugin_cdhash=a.keep_prior_plugin_cdhash)
        shutil.copyfile(ctx.work/'kernel/kernel.macho',assets/'kernel.macho')
        env=dict(os.environ,**kernel.version_env({},ctx),UNIXNU_UEFI=str(a.font_source.resolve()))
        run(sys.executable,ctx.tree/'scripts/patch-xnu-entry-probe.py',assets/'kernel.macho','--no-reset','--panic-screen',env=env)
        run(sys.executable,ctx.tree/'scripts/seal-source-crypto-kernel.py',assets/'kernel.macho','--kernel-args',line,env=env)
        adt=assets/'kernel.macho.adt';adt.write_bytes(fixups(adt.read_bytes(),ctx.board['payload']['text_fixups'],ctx.board['payload']['adt'],ctx.board['adt']))
        menu=boot/'unixnu.toml';menu.write_text(menu_args(menu.read_text(),line))
        shutil.copyfile(image,target)
        for n in ('kernel.macho','kernel.macho.crypto-hmac.json','kernel.macho.adt','kernel.macho.trustcache'):
            path=assets/n
            if path.is_file():run('mcopy','-o','-i',target,path,'::/EFI/UniXNU/Payloads/'+n)
        run('mcopy','-o','-i',target,menu,'::/EFI/UniXNU/unixnu.toml')
        report.update(kernel_sha256=sha(ctx.work/'kernel/kernel.macho'),payload_kernel_sha256=sha(assets/'kernel.macho'),
            adt_sha256=sha(adt),kernel_args=line,payload_sha256=sha(target),payload_bytes=target.stat().st_size,
            native_template_source=template,system_rebuilt=False,runtime_rebuilt=False,
            trust_cache_sha256=sha(assets/'kernel.macho.trustcache'),metal_overlay=overlay_report)
    (out/'payload.json').write_text(json.dumps(report,indent=2)+'\n');payload.finish_build(ctx)
    native=ctx.work/'native-system';shutil.copytree(source/'native-system',native,dirs_exist_ok=True)
    modules=feeds.resolve(ctx);plan=patches.plan(ctx,modules)
    manifest=pipeline.write_manifest(ctx,modules,plan,{'kernel.macho':ctx.work/'kernel/kernel.macho','payload.img':target})
    data=json.loads(manifest.read_text());data['storage']=prior['storage'];data['hardware_tested']=False
    reused=ctx.work/'kernel-reuse.json'
    data['runtime_build']=dict(source='SHA-verified completed runtime and native payload',reuse=template,
        kernel_recompiled=not reused.exists(),kernel_reuse=json.loads(reused.read_text())if reused.exists()else None,
        runtime_rebuilt=False,system_rebuilt=False,metal_overlay=report.get('metal_overlay'))
    manifest.write_text(json.dumps(data,indent=2)+'\n')
    print('Built current native payload; unchanged real System/Data/addon/trust/UUID reused')


def validate_kernel_reuse(root,reuse,ci):
    """Keep CI-verified source provenance without hardcoding a historical run."""
    allowed={'UniXNU-b5q/patches/tools/b5q-rust-pac-codegen.patch',
             'UniXNU-b5q/patches/tools/b5q-native-metal-v2.patch',
             'UniXNU-b5q/package/B5qMetalV2.h',
             'UniXNU-b5q/scripts/b5q_display.py','UniXNU-b5q/scripts/b5q_native_metal.py',
             'UniXNU-b5q/scripts/rebuild-b5q-native-payload.py',
             'UniXNU-b5q/porting.toml','.github/workflows/b5q-p0-p5.yml',
             'scripts/b5q-release.py','scripts/b5q-install/test-mainline-native-packaging.py',
             'scripts/b5q-install/check-returned-cache.py','scripts/b5q-install/check-stage-returned-objects.py',
             'tests/b5q-ufs/test-dp-presentation.py'}
    subprocess.run(['git','-C',str(root),'merge-base','--is-ancestor',reuse['source_commit'],'HEAD'],check=True)
    changed=set(subprocess.check_output(['git','-C',str(root),'diff','--name-only',reuse['source_commit'],'HEAD'],text=True).splitlines())
    if changed-allowed:raise ValueError('Reused kernel inputs changed: '+str(sorted(changed-allowed)))
    candidate=json.loads((Path(ci)/'kernel/kernel.json').read_text())
    if (not isinstance(reuse['source_run'],int) or reuse['source_run']<=0 or
            reuse['kernel_sha256']!=candidate['candidate_sha256'] or
            sha(Path(ci)/'kernel/kernel.macho')!=reuse['kernel_sha256']):
        raise ValueError('Reused kernel differs from verified candidate')


def stage_kernel(source,work):
    """Reuse completed kernel/objects only when every kernel input is unchanged."""
    source,work=Path(source).resolve(),Path(work).resolve()
    root=Path(__file__).resolve().parents[2]
    transfer=json.loads((source/'transfer-index.json').read_text())
    if not transfer['artifact']['github_digest_verified']:raise ValueError('Unverified kernel artifact')
    allowed={'UniXNU-b5q/patches/tools/b5q-rust-pac-codegen.patch',
             'UniXNU-b5q/patches/tools/b5q-native-metal-v2.patch',
             'UniXNU-b5q/package/B5qMetalV2.h',
             'UniXNU-b5q/scripts/b5q_display.py','UniXNU-b5q/scripts/b5q_native_metal.py',
             'UniXNU-b5q/scripts/rebuild-b5q-native-payload.py',
             'UniXNU-b5q/porting.toml','.github/workflows/b5q-p0-p5.yml',
             'scripts/b5q-release.py','scripts/b5q-install/test-mainline-native-packaging.py',
             'scripts/b5q-install/check-returned-cache.py','scripts/b5q-install/check-stage-returned-objects.py',
             'tests/b5q-ufs/test-dp-presentation.py'}
    changed=set(subprocess.check_output(['git','-C',str(root),'diff','--name-only',transfer['commit'],'HEAD'],text=True).splitlines())
    if changed-allowed:raise ValueError('Kernel inputs changed: '+str(sorted(changed-allowed)))
    for name,row in transfer['files'].items():
        path=source/name
        if sha(path)!=row['sha256'] or path.stat().st_size!=row['bytes']:raise ValueError('Artifact differs: '+name)
    for name in ('kernel','tree/build'):
        shutil.copytree(source/name,work/name,dirs_exist_ok=True)
    record=dict(source_run=int(transfer['run']),source_commit=transfer['commit'],
                kernel_recompiled=False,kernel_sha256=sha(work/'kernel/kernel.macho'))
    (work/'kernel-reuse.json').write_text(json.dumps(record,indent=2)+'\n')
    print('Reused completed kernel and target objects; kernel inputs unchanged')


def pair_audio_hal(ci, work, trust_path, keep_prior_audio_hal_cdhash=()):
    """Pair a returned signed HAL without changing any upstream trust module."""
    import re
    from b5q_codesign import inspect_code_directories
    ci,work,trust_path=Path(ci),Path(work),Path(trust_path)
    metadata=ci/'audio-hal/report.json'
    if not metadata.exists():return None
    report=json.loads(metadata.read_text());bundle=ci/'audio-hal/B5qAudio.driver'
    if not report.get('built') or report.get('target')!='arm64e-apple-macos27.0':
        raise ValueError('Unqualified native HAL build')
    files={p.relative_to(bundle).as_posix():p for p in bundle.rglob('*') if p.is_file()}
    if set(files)!=set(report['files']) or any(p.is_symlink() for p in bundle.rglob('*')):
        raise ValueError('Unexpected native HAL members')
    for name,path in files.items():
        if hashlib.sha256(path.read_bytes()).hexdigest()!=report['files'][name]:
            raise ValueError('Native HAL file mismatch: '+name)
    exe=bundle/'Contents/MacOS/B5qAudio';cdhash=report['cdhash'];raw=exe.read_bytes()
    directories=inspect_code_directories(raw)
    if (len(raw)<12 or struct.unpack_from('<II',raw)!=(0xfeedfacf,0x100000c) or
        struct.unpack_from('<I',raw,8)[0]&0xffffff!=2 or
        not re.fullmatch('[0-9a-f]{40}',cdhash) or
        {row['cdhash'] for row in directories}!={cdhash} or
        any(not row['page_hashes_valid'] or raw[row['offset']+39]!=12 for row in directories)):
        raise ValueError('Native HAL signature/CDHash/arm64e mismatch')
    from b5q_display import pair_code_trust
    trust_report=pair_code_trust(trust_path,[cdhash],keep_prior_audio_hal_cdhash,
        'org.unixnu.b5q.B5qAudio.overlay.v1',1,1)
    shutil.copytree(bundle,work/'B5qAudio.driver',dirs_exist_ok=True)
    return dict(report,trust=trust_report)


def package_return(ci,work,fd,loader_ci=None,keep_prior_plugin_cdhash=(),reuse_metal_overlay=None,payload_template_ci=None,keep_prior_audio_hal_cdhash=()):
    import concurrent.futures,re
    R=Path(__file__).resolve().parents[2];W=Path(work).resolve()
    OLD=R/'artifacts/b5q-mainline-release';BASE=R/'artifacts/b5q-mainline-ci-46309736254'
    sys.path[:0]=[str(R/'UniXNU/scripts'),str(R/'UniXNU-b5q/scripts')]
    from unixnu import ramdisk
    from b5q_display import runtime_reusable
    from b5q_gpu_adt import verify as verify_gpu_firmware
    def load(name,path):
        spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
    def sha(path):
        with Path(path).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
    def rec(path):return dict(bytes=Path(path).stat().st_size,sha256=sha(path))
    def run(*args,**kw):return subprocess.run(list(map(str,args)),check=True,**kw)
    fd=Path(fd).resolve()
    ci=Path(ci).resolve();transfer=json.loads((ci/'transfer-index.json').read_text())
    expected=json.loads((W/'ci-run.json').read_text())
    assert transfer['commit']==expected['head_sha'] and str(transfer['run'])==str(expected['id'])
    assert transfer['artifact']['github_digest_verified']
    for n,row in transfer['files'].items():assert rec(ci/n)==row,n
    payload_source=ci
    if payload_template_ci is not None:
        payload_source=Path(payload_template_ci).resolve()
        source_transfer=json.loads((payload_source/'transfer-index.json').read_text())
        assert source_transfer['artifact']['github_digest_verified']
        for name in ['package.manifest.json','payload/payload.img','payload/payload.json',
                     *[p.relative_to(payload_source).as_posix()for p in (payload_source/'native-system').glob('*.json')]]:
            assert rec(payload_source/name)==source_transfer['files'][name],name
        # A failed shell wrapper must never hide a compiler/stack-gate error.
        jobs=json.loads((W/'ci-jobs.json').read_text())
        steps=[step for job in jobs for step in job.get('steps',[])]
        for name in ['Build full-component XNU','Reject kernel stack probes and oversized Iris entry frame']:
            assert any(step['name']==name and step['conclusion']=='success'for step in steps)
        assert [step['name']for step in steps if step['conclusion']=='failure']==['Build actual RAM payload and package manifest']
    manifest=json.loads((payload_source/'package.manifest.json').read_text())
    assert manifest['storage']==json.loads((BASE/'package.manifest.json').read_text())['storage']
    build=manifest['runtime_build']
    assert not build['runtime_rebuilt'] and not build['system_rebuilt']
    if payload_template_ci is None:
        if not build['kernel_recompiled']:
            reuse=build['kernel_reuse'];assert reuse and reuse['kernel_sha256']==sha(ci/'kernel/kernel.macho')
            validate_kernel_reuse(R,reuse,ci)
        for n,rel in [('kernel.macho','kernel/kernel.macho'),('payload.img','payload/payload.img')]:assert rec(ci/rel)==manifest['outputs'][n]
    else:
        candidate=json.loads((ci/'kernel/kernel.json').read_text())
        assert rec(ci/'kernel/kernel.macho')==dict(bytes=candidate['candidate_bytes'],sha256=candidate['candidate_sha256'])
    assert build['reuse']['source_run']==46309736254
    km=json.loads((ci/'kernel/kernel.json').read_text())
    assert km['mapping_complete'] and km['missing']=={} and not km['allow_missing'] and km['stub_symbol']is None
    raw=(ci/'kernel/kernel.macho').read_bytes()
    assert sha(ci/'kernel/kernel.macho')!=sha(BASE/'kernel/kernel.macho')
    source=(R/'UniXNU-b5q/package/B5qBootPolicy.c').read_text()
    builtin=''.join(re.findall(r'"([^"\n]*)"',source.split('char PE_builtin_boot_args[] =',1)[1])).encode()
    assert builtin+b'\0'in raw,'linked boot policy is stale'
    assert b'B5qVM: stage=Data-mounted VM-path-ready=%u status=%d\\n'in raw or b'B5qVM: stage=Data-mounted VM-path-ready=%u status=%d\n'in raw
    for value in (b'timebase-user=0',b'cpufreq-cap=1950'):assert value in builtin
    assert b'timebase-user=1'not in builtin
    assert b'B5qBacklight: stage=busy status=%08x pattern=%08x retry=%u/8\n'in raw
    assert b'B5qBacklight: stage=request level=%u count=%u\n'in raw
    for n in ['NativeSandboxGrantProcess','backboardd,WindowServer,corebrightnessd','force-brightness-control']:
        assert n.encode()+b'\0'in raw,n
    for marker in [b'path=framebuffer',b'B5qVM: state phase=',b'B5qVM: enable-swap flags=',b'B5qWifi: power-begin',b'qcom-dwc3: s2-cmd #',b'qcom-dwc3: s2-td stage=',b'qcom-dwc3: s2-ep0-dw4 ',b'B5qVideo: surface-lookup',b'B5qVideo: request-details',b'B5qVideo: tile-format']:
        assert marker in raw,('missing current linked diagnostic',marker)
    # Validate the returned regulatory behavior boundary, not removed log text.
    from b5q_abi import object_symbols
    regulatory=next(p for p in ci.rglob('ath11k_reg.o') if p.parent.name!='raw')
    symbols=object_symbols(regulatory.read_bytes())
    definitions={name for name,_,kind in symbols if kind&14}
    imports={name for name,_,kind in symbols if kind==1}
    assert '_nwk_ath11k_regd_update_chan_list_work' in definitions
    assert '_nwk_lx_queue_delayed_on' in imports
    assert not any('wait_for_completion' in name for name in imports)
    from b5q_peripherals import check_kernel_stack
    stack_llvm=Path('/usr/lib/llvm-17/bin')
    check_kernel_stack(next(ci.rglob('IrisMedia.o')),stack_llvm)
    dp_stack_objects=[p for p in ci.rglob('B5qDp*.o')]
    assert dp_stack_objects
    for obj in dp_stack_objects:check_kernel_stack(obj,stack_llvm)
    media=json.loads(next(ci.rglob('media-build.json')).read_text())
    backlight_sources={n:h for n,h in media['sources'].items()if n.endswith('B5qBacklight.cpp')}
    assert len(backlight_sources)==1 and next(iter(backlight_sources.values()))==sha(R/'UniXNU-b5q/package/B5qBacklight.cpp')
    for marker in [b'B5qAudio: prepare stage=ADSP-wait',b'B5qAudio: prepare stage=container-open',b'B5qAudio: prepare stage=service-register',b'qcom-dwc3: host-ir-bridge',b'ir1Delivered=',b'B5qBattery: charger-ro',b'B5qVideo: dynamic op=',b'allocation-error=',b'B5qDP: train-cr',b'B5qDP: train-phy',b'B5qDP: train-clock',b'B5qBattery: charge-policy',b'B5qVM: stage=swap-mount',b'B5qVM: swap phase=',b'B5qDP: dpu-busy',b'host-input-context',b'host-descriptor8',b'B5qVideo: unknown-message',b'B5qVideo: requirement-total']:
        assert marker in raw,('missing new linked diagnostic',marker)
    for name in ['B5qAudioBoard.cpp','B5qVideoMemory.cpp','B5qDaily.cpp']:
        recorded=[h for n,h in media['sources'].items()if Path(n).name==name]
        assert recorded==[sha(R/'UniXNU-b5q/package'/name)],name
    generated=R/'artifacts/b5q-p4-work/target'
    for group,name in [('generated-audio-service','AudioProbe.cpp'),('generated-video','VtHost.cpp'),('generated-video','IrisMedia.cpp')]:
        recorded=[h for n,h in media['sources'].items()if Path(n).name==name]
        assert recorded==[sha(generated/group/name)],name
    # Metadata is reused for provenance only; no System/Data image is recreated.
    native=payload_source/'native-system';layout=json.loads((native/'disk.json').read_text())
    roles={n:layout[n]['uuid'].lower()for n in ('system','data','preboot','vm','update','hardware','xart')}
    for p in native.glob('*.json'):assert sha(p)==sha(BASE/'native-system'/p.name),p.name
    board=tomllib.loads((R/'UniXNU-b5q/board.toml').read_text());line=' '.join(board['payload']['kernel_args']);assert len(line.encode())<1023
    assert 'vsync=60'in line.split() and len(board['payload']['text_fixups'])==2
    generated=json.loads((ci/'runtime/generated.json').read_text())
    addon=ci/'runtime'/Path(generated['gpu_addon']).name
    assert sha(addon)==sha(BASE/'runtime'/addon.name)==json.loads((native/'build-inputs.json').read_text())['addon_sha256']
    assert json.loads((ci/'runtime/inputs.json').read_text())['inputs']['gpu_addon']['sha256']==sha(addon)
    loader=ci/'runtime/DarwinBoot.efi';loader_source=dict(run=expected['id'],commit=expected['head_sha'])
    if loader_ci is not None:
        prior=Path(loader_ci).resolve();origin=json.loads((prior/'transfer-index.json').read_text())
        assert origin['artifact']['github_digest_verified']
        firmware=json.loads((W/'firmware.json').read_text())
        assert str(origin['run'])==str(firmware['run']) and origin['commit']==firmware['commit']
        paths=['patches/uefi-b5q','UniXNU-b5q/scripts/build-b5q-loader.py','UniXNU-b5q/scripts/check-b5q-uefi.py','UniXNU-b5q/unixnu.lock']
        assert not subprocess.check_output(['git','-C',str(R),'diff','--name-only',origin['commit'],expected['head_sha'],'--',*paths])
        loader=prior/'runtime/DarwinBoot.efi'
        assert rec(loader)==origin['files']['runtime/DarwinBoot.efi']
        loader_source=dict(run=origin['run'],commit=origin['commit'],reused_verified_loader=True)
    assert sha(loader)!=sha(BASE/'runtime/DarwinBoot.efi'),'qualified dynamic media loader is missing'
    from b5q_display import validate_overlay
    if reuse_metal_overlay is None:
        overlay_meta,=ci.rglob('overlay.json');overlay=overlay_meta.parent
    else:overlay=Path(reuse_metal_overlay).resolve()
    # Local resolver trees may symlink clean upstream components. Reproduce
    # CI's prepared board sources in isolation; never patch those symlinks.
    with tempfile.TemporaryDirectory(prefix='paired-display-source-',dir=W) as validation_dir:
     tree=Path(validation_dir)
     for component in ('AdrenoMetal','GopFramebuffer'):
         destination=tree/'drivers'/component;destination.parent.mkdir(parents=True,exist_ok=True)
         run('git','clone','--quiet','--shared',R/'UniXNU/drivers'/component,destination)
     from b5q_display import prepare as prepare_display
     prepare_display(tree)
     overlay_report=validate_overlay(tree,overlay)
     plugin=W/'NativeAdrenoMetal.bundle'
     shutil.copytree(overlay/'NativeAdrenoMetal.bundle',plugin,dirs_exist_ok=True)
     if overlay_report.get('driver_arch')=='NativeAdrenoMetalV2':
         assert not (plugin/'Contents/MacOS/libvulkan_freedreno.dylib').exists()
         shutil.copyfile(overlay/'NativeAdrenoMetal.publish',W/'NativeAdrenoMetal.publish')
         assert b'supportsExtendedXR10Formats' in (plugin/'Contents/MacOS/NativeAdrenoMetal').read_bytes()
     assert b'native-metal: SDR layer format' in (plugin/'Contents/MacOS/NativeAdrenoMetal').read_bytes()

     # Validate the returned archive/source relationship against pinned UniXNU/components.toml.
     load('returned_gpu_proof',R/'scripts/b5q-install/full-gpu-proof.py').verify(ci,W)
     fs=load('native_esp_files',R/'scripts/b5q-install/package-usb-dma-esp.py')
     report=json.loads((payload_source/'payload/payload.json').read_text());assert report['panic_screen'] and report['kernel_args']==line
     with tempfile.TemporaryDirectory(prefix='esp-only-',dir=W)as td:
         t=Path(td);fat=payload_source/'payload/payload.img'
         if ramdisk.packed(fat):raw_fat=t/'payload.fat';ramdisk.decode(fat,raw_fat);fat=raw_fat
         run('fsck.fat','-n',fat)
         stage=t/'files';fs.members(fat,stage);boot=stage/'EFI/UniXNU';assets=boot/'Payloads'
         for n,key in [('kernel.macho','payload_kernel_sha256'),('kernel.macho.adt','adt_sha256'),('kernel.macho.trustcache','trust_cache_sha256'),('scratch-data.img','data_ramdisk_sha256')]:assert sha(assets/n)==report[key],n
         assert (assets/'scratch-data.img').read_bytes()==struct.pack('<8sIIQQ',b'DBRDISK1',1,4096,layout['bytes'],0)
         if payload_template_ci is not None or (ci/'audio-hal/report.json').exists():
             # Reuse only the payload template's immutable assets. Apply the
             # official panic-screen and POST seal to the returned new kernel.
             shutil.copyfile(ci/'kernel/kernel.macho',assets/'kernel.macho')
             env=dict(os.environ,UNIXNU_XNU_ARCH='arm64e',UNIXNU_IOS_VERSION='27.0',UNIXNU_XNU_TARGET='macosx',
                 UNIXNU_IPSW_BUILD='26C5035r',UNIXNU_UEFI=str(R/'sources/reference-uefi-sheng'),
                 PATH=str(R/'tools/llvm21/usr/lib/llvm-21/bin')+':'+os.environ['PATH'],
                 LD_LIBRARY_PATH=str(R/'tools/llvm21/usr/lib/x86_64-linux-gnu'),PYTHONPATH=str(R/'UniXNU/scripts'))
             run(sys.executable,R/'UniXNU-b5q/scripts/patch-xnu-entry-probe.py',assets/'kernel.macho','--no-reset','--panic-screen',env=env)
             run(sys.executable,R/'UniXNU/scripts/seal-source-crypto-kernel.py',assets/'kernel.macho','--kernel-args',line,env=env)
             adt=assets/'kernel.macho.adt';adt.write_bytes(fixups(adt.read_bytes(),board['payload']['text_fixups'],board['payload']['adt'],board['adt']))
             menu=boot/'unixnu.toml';menu.write_text(menu_args(menu.read_text(),line))

         chosen=fs.adt_nodes((assets/'kernel.macho.adt').read_bytes())['/chosen'][2]
         for n in ('boot-uuid','apfs-preboot-uuid'):assert chosen[n].rstrip(b'\0').decode().lower()==roles['system']
         assert roles['system']in chosen['root-matching'].decode().lower()
         assert chosen['text-fixups'].rstrip(b'\0').decode().split('\0')==board['payload']['text_fixups']
         verify_gpu_firmware(chosen)
         assert len(chosen['b5q-video-dma-state'])==144 and len(chosen['b5q-audio-dma-state'])==144
         product=fs.adt_nodes((assets/'kernel.macho.adt').read_bytes())['/product'][2]
         for key in ('artwork-display-gamut','ideal-screen-colorspace'):assert product[key]==b'sRGB\0'
         defaults=fs.adt_nodes((assets/'kernel.macho.adt').read_bytes())['/defaults'][2]
         for key,value in board['adt']['defaults']['u32'].items():
             assert struct.unpack('<I',defaults[key])[0]==value,key
         trust_path=assets/'kernel.macho.trustcache'
         # Always pair from the verified baseline, including kernel-only builds
         # that reuse an installed GPUBundle and whose CI payload has no overlay.
         baseline_trust=ci/'runtime'/Path(generated['trust_cache']).name
         runtime_inputs=json.loads((ci/'runtime/inputs.json').read_text())['inputs']
         assert sha(baseline_trust)==runtime_inputs['trust_cache']['sha256']
         trust_path.write_bytes(baseline_trust.read_bytes())
         from b5q_display import pair_overlay_trust
         overlay_report=pair_overlay_trust(R/'UniXNU',tree,overlay,trust_path,
             keep_prior_plugin_cdhash=keep_prior_plugin_cdhash)
         audio_report=pair_audio_hal(ci,W,trust_path,keep_prior_audio_hal_cdhash)
         trust=trust_path.read_bytes()
         trust_codec=load('paired_trust_codec',R/'UniXNU-b5q/scripts/pair-b5q-seed-trust.py')
         baseline_modules,_=trust_codec.modules(baseline_trust.read_bytes())
         paired_modules,paired_hashes=trust_codec.modules(trust)
         assert all(module in paired_modules for module in baseline_modules),'upstream trust module changed'
         required=set(overlay_report['cdhashes']+overlay_report.get('library_cdhashes',[])+list(keep_prior_plugin_cdhash))
         if audio_report:required.update([audio_report['cdhash'],*keep_prior_audio_hal_cdhash])
         assert required<=paired_hashes,'current/installed previous executable absent from trust'
         for cdhash in overlay_report['overlay_cdhashes']:
             assert bytes.fromhex(cdhash) in trust,'plugin CDHash absent from paired ESP'
         if audio_report:assert bytes.fromhex(audio_report['cdhash']) in trust


         assert len(chosen['darwinboot-memory-outside'])==16*board['payload']['adt']['owned_memory_outside_ranges']
         expected_kept=b''.join(struct.pack('<QQ',*[int(v,0)for v in row.split(':')]) for row in board['payload']['adt']['owned_memory_outside_reserved'])
         assert chosen['darwinboot-memory-outside-kept']==expected_kept
         sealed=t/'seal-verify' ;shutil.copyfile(assets/'kernel.macho',sealed)
         run(sys.executable,R/'UniXNU/scripts/seal-source-crypto-kernel.py',sealed,'--kernel-args',line,env=dict(os.environ,UNIXNU_XNU_ARCH='arm64e',UNIXNU_IOS_VERSION='27.0',UNIXNU_XNU_TARGET='macosx'))
         assert sha(sealed)==sha(assets/'kernel.macho')
         if payload_template_ci is not None or audio_report:
             local_payload=W/'payload.img'
             shutil.copyfile(fat,local_payload)
             for member in ('kernel.macho','kernel.macho.crypto-hmac.json','kernel.macho.adt','kernel.macho.trustcache'):
                 run('mcopy','-o','-i',local_payload,assets/member,'::/EFI/UniXNU/Payloads/'+member)
             run('mcopy','-o','-i',local_payload,boot/'unixnu.toml','::/EFI/UniXNU/unixnu.toml')
             fat=local_payload
         commands=[
           ('linked-PAC','check-stage-linked-PAC.py',['--kernel',assets/'kernel.macho','--out',W/'linked-PAC.json']),
           ('actual-map-cache','check-returned-cache.py',['--ci',ci,'--out',W/'actual-map-cache.json']),
           ('actual-board-callbacks','check-stage-returned-objects.py',['--ci',ci,'--out',W/'actual-board-callbacks']),
           ('media-DP-PAC','check-media-callback-pac.py',['--ci',ci,'--dp','--hid',next(ci.rglob('NativeHidInput.o')),'--out',W/'media-DP-PAC.json']),
           ('wireless-closure','check-wireless-target-closure.py',['--ci',ci,'--esp',fat,'--out',W/'wireless-closure.json']),
           ('media-closure','check-media-target-closure.py',['--ci',ci,'--esp',fat,'--out',W/'media-closure.json']),
           ('DP-native-ABI','check-dp-returned.py',['--ci',ci,'--esp',fat,'--fd',fd,'--source-root',R/'UniXNU-b5q/package','--out',W/'DP-native-ABI'])]
         def gate(row):
             name,script,args=row
             with (W/(name+'.log')).open('w')as log:run(sys.executable,R/'scripts/b5q-install'/script,*args,stdout=log,stderr=subprocess.STDOUT)
             print('PASS '+name,flush=True)
         with concurrent.futures.ThreadPoolExecutor(max_workers=3)as pool:list(pool.map(gate,commands))
         pe=loader.read_bytes();off=struct.unpack_from('<I',pe,0x3c)[0]
         assert pe[:2]==b'MZ' and pe[off:off+4]==b'PE\0\0' and struct.unpack_from('<H',pe,off+4)[0]==0xaa64
         for marker in (b'b5q-usb-dma-ready',b'b5q-dp-dma-ready',b'payload-disk-outside=0'):assert marker in pe
         if loader_ci is None:
             for marker in (b'window-auto=0',b'outside-splash-tail=0'):assert marker in pe
         from unixnu.boot_template import loader_pe
         booter=loader_pe(fd.read_bytes(),'9b665204-a133-47a2-9396-9e2b370a4e25')
         (boot/'Drivers').mkdir(exist_ok=True);shutil.copyfile(loader,boot/'Drivers/DarwinBoot.efi')
         (stage/'EFI/BOOT').mkdir(exist_ok=True);(stage/'EFI/BOOT/BOOTAA64.EFI').write_bytes(booter)
         menu=boot/'unixnu.toml';text=menu.read_text();assert not tomllib.loads(text).get('driver')
         menu.write_text(text+'\n[[driver]]\npath = "Drivers/DarwinBoot.efi"\n')
         (stage/'startup.nsh').write_bytes(b'\\EFI\\BOOT\\BOOTAA64.EFI\r\n')
         token=next(x.split('=',1)[1]for x in board['payload']['kernel_args']if x.startswith('b5q-log-token='))
         run(sys.executable,R/'scripts/b5q-install/make-xnu2log.py','--out',stage/'XNU2LOG.BIN','--token',token)
         assert (stage/'XNU2LOG.BIN').stat().st_size==33566720
         esp=W/'esp.img'
         with esp.open('xb')as f:f.truncate(800<<20)
         run('mformat','-i',esp,'-T','204800','-S','5','-c','1','-F','-v','B5QMACOS','::')
         for name in ('EFI','startup.nsh','XNU2LOG.BIN'):run('mcopy','-s','-i',esp,stage/name,'::/')
         run('fsck.fat','-n',esp);fs.image_format(esp);members={}
         for p in sorted(stage.rglob('*')):
             if not p.is_file():continue
             rel=p.relative_to(stage).as_posix();readback=t/'readback';readback.unlink(missing_ok=True)
             run('mcopy','-i',esp,'::/'+rel,readback);assert rec(readback)==rec(p),rel;members[rel]=rec(p)
         run(sys.executable,R/'scripts/b5q-install/verify-esp-log.py','--esp',esp,'--out',W/'log-allocation.json')
         proof=subprocess.check_output([str(OLD/'verify-native-log'),str(esp),str(OLD/'native-log-gpt.bin')],text=True)
         (W/'native-log-proof.txt').write_text(proof)
    result=dict(passed=True,status='HOST_VERIFIED_PENDING_HARDWARE',ci_run=expected['id'],commit=expected['head_sha'],esp=rec(esp),members=members,
        current_and_previous_executables_trusted=True,upstream_trust_modules_unchanged=True,
        fixups=board['payload']['text_fixups'],kernel_args_bytes=len(line.encode()),linked_boot_policy_verified=True,backlight_source_identity_verified=True,
        GPUBundle=str(plugin),GPUBundle_driver_arch=overlay_report.get('driver_arch','AdrenoMetalV1'),GPUBundle_cdhashes=sorted(set(overlay_report['cdhashes']+overlay_report.get('library_cdhashes',[]))),GPUBundle_transition_cdhashes=overlay_report.get('kept_prior_plugin_cdhashes',[]),GPUBundle_trust=overlay_report,GPUBundle_rebuilt=reuse_metal_overlay is None,firmware_rebuilt=any(j['name']=='b5q UEFI source build' and j['conclusion']=='success' for j in json.loads((W/'ci-jobs.json').read_text())),firmware=rec(fd),loader=rec(loader),loader_source=loader_source,runtime_rebuilt=False,system_Data_rebuilt=False,system_partition_written=False,GPT_written=False,
        native_UUID_preserved=True,hardware_verified=False,payload_built_locally=payload_template_ci is not None or audio_report is not None,CI_conclusion=expected['conclusion'])
    if audio_report:
        result['AudioHAL']=dict(path=str(W/'B5qAudio.driver'),cdhash=audio_report['cdhash'],
            transition_cdhashes=audio_report['trust']['kept_prior_cdhashes'],trust=audio_report['trust'],
            executable=rec(W/'B5qAudio.driver/Contents/MacOS/B5qAudio'),installation_required=True,
            destination='/Library/Audio/Plug-Ins/HAL/B5qAudio.driver')
    (W/'package.json').write_text(json.dumps(result,indent=2)+'\n');print('PASS ESP-only package',esp,flush=True)


if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='stage-kernel':
        stage_kernel(sys.argv[2],sys.argv[3])
    elif len(sys.argv)>1 and sys.argv[1]=='package-return':
        p=argparse.ArgumentParser(description='Verify CI return and package an ESP')
        p.add_argument('ci');p.add_argument('work');p.add_argument('fd');p.add_argument('loader_ci',nargs='?')
        p.add_argument('--keep-prior-plugin-cdhash',action='append',default=[])
        p.add_argument('--keep-prior-audio-hal-cdhash',action='append',default=[])
        p.add_argument('--reuse-metal-overlay',type=Path)
        p.add_argument('--payload-template-ci',type=Path,help='Finish local payload from a verified template after successful kernel/stack CI steps')
        a=p.parse_args(sys.argv[2:])
        package_return(a.ci,a.work,a.fd,a.loader_ci,a.keep_prior_plugin_cdhash,a.reuse_metal_overlay,a.payload_template_ci,a.keep_prior_audio_hal_cdhash)
    else:main()
