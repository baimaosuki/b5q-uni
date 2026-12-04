#!/usr/bin/env python3
"""Commit main, run the native incremental build, return verified boot/ESP images.

Source identity is the Git commit. Runtime/addon and firmware binaries retain
upstream identity checks. No per-review source audit or parallel release tool.
"""
import argparse
from datetime import datetime,timezone
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

ROOT=Path(__file__).resolve().parents[1]


def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(data,indent=2)+'\n');temporary.replace(path)


def git(*args):
    return subprocess.check_output(['git','-C',str(ROOT),*args],text=True).strip()


def verified_previous_package(path):
    """Validate the actual signed previous binaries, not just copied CDHashes."""
    path=Path(path);record=json.loads(path.read_text())
    if not record.get('passed'):raise ValueError('Previous package is not verified')
    sys.path.insert(0,str(ROOT/'UniXNU-b5q/scripts'))
    from b5q_codesign import inspect_code_directories
    def binary(relative,expected):
        source=path.parent/relative;raw=source.read_bytes()
        directories=inspect_code_directories(raw)
        if (not directories or any(not d['page_hashes_valid'] or raw[d['offset']+39]!=12 for d in directories)
                or {d['cdhash']for d in directories}!=set(expected)):
            raise ValueError('Previous signed executable differs: '+relative)
        return sha(source)
    if record.get('GPUBundle_cdhashes'):
        expected=set(record['GPUBundle_cdhashes']);actual=set()
        code=path.parent/'NativeAdrenoMetal.bundle/Contents/MacOS'
        names={'NativeAdrenoMetal'}
        architecture=record.get('GPUBundle_driver_arch') or record.get('GPUBundle_trust',{}).get('driver_arch')
        if architecture!='NativeAdrenoMetalV2':
            names.add('libvulkan_freedreno.dylib')
        if {p.name for p in code.iterdir()}!=names:raise ValueError('Unexpected previous GPUBundle executable member')
        if architecture=='NativeAdrenoMetalV2':
            from b5q_native_metal import dependencies
            dependencies((code/'NativeAdrenoMetal').read_bytes())
        for name in sorted(names):
            relative='NativeAdrenoMetal.bundle/Contents/MacOS/'+name
            raw=(path.parent/relative).read_bytes();dirs=inspect_code_directories(raw)
            hashes={d['cdhash']for d in dirs}
            binary(relative,hashes);actual.update(hashes)
        if actual!=expected:raise ValueError('Previous GPUBundle differs from its package')
    else:raise ValueError('Previous package has no GPUBundle identity')
    if record.get('AudioHAL'):
        hal=record['AudioHAL'];digest=binary('B5qAudio.driver/Contents/MacOS/B5qAudio',[hal['cdhash']])
        if digest!=hal['executable']['sha256']:raise ValueError('Previous HAL hash differs')
    return record


class Release:
    def __init__(self,args):
        self.args=args;self.config=json.loads((ROOT/args.config).read_text())
        self.work=(ROOT/args.work_dir).resolve();self.work.mkdir(parents=True,exist_ok=True)
        self.repo=self.config['repo'];self.workflow=self.config['workflow']
        self.token=os.environ.get('GH_TOKEN')or(Path.home()/'.config/gh/token').read_text().strip()
        self.headers={'Authorization':'Bearer '+self.token,'User-Agent':'b5q-release','Accept':'application/vnd.github+json'}
        self.env=dict(os.environ,PATH='/usr/lib/llvm-17/bin:'+os.environ['PATH'],PYTHONUNBUFFERED='1')
        self.state={'status':'RUNNING','hardware_verified':False,'stages':[]}
        self.started=time.monotonic()
        self.prior_plugin_cdhashes=[]
        self.prior_audio_hal_cdhashes=[]

    def api(self,path,data=None):
        url='https://api.github.com/repos/'+self.repo+path
        req=urllib.request.Request(url,headers=self.headers,
            data=json.dumps(data).encode()if data is not None else None,
            method='POST'if data is not None else 'GET')
        if data is not None:req.add_header('Content-Type','application/json')
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req,timeout=45)as f:
                    return json.load(f)if f.status not in (201,204)else None
            except (urllib.error.URLError,http.client.IncompleteRead,TimeoutError) as error:
                # A GET can be repeated safely. Never repeat a dispatch POST
                # whose response was lost, because it may already be accepted.
                if data is not None or attempt==3:raise
                if isinstance(error,urllib.error.HTTPError) and error.code<500:raise
                time.sleep(2**attempt)

    def stage(self,name,callback):
        print('START',name,flush=True);start=time.monotonic();row={'name':name,'passed':False}
        self.state['stages'].append(row)
        try:
            value=callback();row['passed']=True;return value
        finally:
            row['seconds']=round(time.monotonic()-start,2)
            self.state['elapsed_seconds']=round(time.monotonic()-self.started,2)
            save(self.work/'release.json',self.state)
            print('PASS'if row['passed']else'FAIL',name,flush=True)

    def command(self,name,*args):
        with(self.work/(name+'.log')).open('w')as out:
            p=subprocess.run(list(map(str,args)),cwd=ROOT,env=self.env,stdout=out,stderr=subprocess.STDOUT)
        if p.returncode:raise RuntimeError(name+' failed; see '+str(self.work/(name+'.log')))

    def preflight(self):
        if git('branch','--show-current')!='main':raise ValueError('Use main only')
        if self.args.reuse_firmware_run is not None and not self.args.reuse_loader_ci and not getattr(self.args,'fresh_loader',False):
            raise ValueError('Firmware reuse requires --reuse-loader-ci from its verified paired build (or --fresh-loader)')
        if git('diff','--','AGENTS.md'):raise ValueError('AGENTS.md must remain unchanged')
        import tomllib
        board=tomllib.loads((ROOT/'UniXNU-b5q/board.toml').read_text())
        assert board['payload']['text_fixups']==[
            'dyld_shared_cache_arm64e.03,5de1134,08060037,1f2003d5',
            'dyld_shared_cache_arm64e.03,5de63cc,1811981a,f803082a']
        assert len(' '.join(board['payload']['kernel_args']).encode())<1023
        boot=(ROOT/'UniXNU-b5q/package/B5qBootPolicy.c').read_text()
        for value in ['gpu-owned-coherent=1','timebase-user=0']:assert value in boot
        assert 'wifip2pd'not in boot
        if self.args.mode=='start':
            if not self.args.scope or not self.args.checks:raise ValueError('start requires --scope and --checks')
            allowed=set((ROOT/self.args.scope).read_text().splitlines())
            staged=set(git('diff','--cached','--name-only').splitlines())
            if not staged or staged-allowed:raise ValueError('Staged files differ from the authorized scope')
            if 'AGENTS.md'in staged or any(n.endswith(('-source-audit.json','-delivery.json'))for n in staged):
                raise ValueError('Forbidden policy/audit file in release')
            checks=json.loads((ROOT/self.args.checks).read_text())
            if not checks['passed']or any(not c['passed']for c in checks['checks']):raise ValueError('Changed-module checks failed')
        prior=list(self.args.keep_prior_plugin_cdhash)
        record=self.args.prior_plugin_package
        if record:
            previous=verified_previous_package(ROOT/record)
            prior+=previous['GPUBundle_cdhashes']
        if any(not isinstance(value,str)for value in prior):raise ValueError('Prior plugin CDHash must be text')
        prior=sorted(set(value.strip().lower() for value in prior))
        if len(prior)>(2 if record else 1) or any(not re.fullmatch('[0-9a-f]{40}',v)for v in prior):
            raise ValueError('Keep at most one verified previous plugin/Turnip pair')
        if not prior:raise ValueError('Plugin update requires --prior-plugin-package or --keep-prior-plugin-cdhash for first-boot compatibility')
        self.prior_plugin_cdhashes=prior
        hal_prior=list(getattr(self.args,'keep_prior_audio_hal_cdhash',[]))
        hal_record=getattr(self.args,'prior_audio_hal_package',None) or record
        if hal_record:
            previous=verified_previous_package(ROOT/hal_record)
            if previous.get('AudioHAL'):hal_prior.append(previous['AudioHAL']['cdhash'])
        if any(not isinstance(v,str) for v in hal_prior):raise ValueError('Prior HAL CDHash must be text')
        hal_prior=sorted(set(v.strip().lower() for v in hal_prior))
        if len(hal_prior)>1 or any(not re.fullmatch('[0-9a-f]{40}',v) for v in hal_prior):
            raise ValueError('Keep at most one previous HAL')
        if not hal_prior:raise ValueError('HAL update requires a verified previous HAL CDHash')
        self.prior_audio_hal_cdhashes=hal_prior
        if getattr(self.args,'reuse_metal_overlay',None):
            sys.path.insert(0,str(ROOT/'UniXNU-b5q/scripts'))
            from b5q_display import validate_overlay
            validate_overlay(ROOT/'UniXNU/out/b5q/macos-27.3-26C5035r/b5q_macos/tree',ROOT/self.args.reuse_metal_overlay)
        self.command('staged-whitespace','git','diff','--cached','--check')

    def commit(self):
        message=self.args.message
        if self.args.reuse_firmware_run is not None and '[reuse-firmware]'not in message:message+=' [reuse-firmware]'
        self.command('commit','git','commit','-m',message+' [skip ci]')
        commit=git('rev-parse','HEAD');self.state['commit']=commit
        self.command('push','git','push','origin','HEAD:refs/heads/main')
        return commit

    def dispatch(self,commit):
        inputs=dict(reuse_runtime_run='46309736254',reuse_runtime_commit='d8dca65ab071d20dc0de33c8a8962a278f373de2',
            native_payload_only='true',reuse_firmware='true'if self.args.reuse_firmware_run is not None else'false',build_metal_overlay='false'if self.args.reuse_metal_overlay else'true')
        if self.args.reuse_kernel_run:inputs['reuse_kernel_run']=str(self.args.reuse_kernel_run)
        self.api('/actions/workflows/'+self.workflow+'/dispatches',dict(ref='main',inputs=inputs))
        save(self.work/'dispatch.json',dict(commit=commit,inputs=inputs))
        for _ in range(36):
            runs=self.api('/actions/workflows/'+self.workflow+'/runs?branch=main&event=workflow_dispatch&per_page=10')['workflow_runs']
            matching=[r for r in runs if r['head_sha']==commit]
            if matching:return max(matching,key=lambda r:r['id'])['id']
            time.sleep(5)
        raise RuntimeError('Dispatch accepted; lookup delayed. Resume that run, do not redispatch')

    def wait(self,run,commit):
        previous=None
        while time.monotonic()-self.started<self.args.timeout:
            info=self.api('/actions/runs/'+str(run))
            if info['head_sha']!=commit:raise ValueError('CI source commit differs')
            jobs=self.api('/actions/runs/'+str(run)+'/jobs')['jobs']
            save(self.work/'ci-run.json',info);save(self.work/'ci-jobs.json',jobs)
            state=[(j['name'],j['status'],j['conclusion'],[s['name']for s in j.get('steps',[])if s['status']=='in_progress'])for j in jobs]
            if state!=previous:print(json.dumps(state),flush=True);previous=state
            for job in jobs:
                if job['conclusion']=='cancelled':
                    check_id=job['check_run_url'].rsplit('/',1)[-1]
                    check=self.api('/check-runs/'+check_id)
                    annotations=(self.api('/check-runs/'+check_id+'/annotations')
                        if check['output'].get('annotations_count') else [])
                    save(self.work/'CI-first-failure.json',annotations)
                    detail='; '.join(x['message'] for x in annotations)
                    raise RuntimeError('CI job cancelled: '+job['name']+' '+detail+'; no automatic retry')
            if info['status']=='completed':
                if info['conclusion']!='success':
                    failures=[]
                    for job in jobs:
                        if job['conclusion']in ('failure','cancelled'):
                            check_id=job['check_run_url'].rsplit('/',1)[-1]
                            check=self.api('/check-runs/'+check_id)
                            if check['output'].get('annotations_count'):
                                failures+=self.api('/check-runs/'+check_id+'/annotations')
                    save(self.work/'CI-first-failure.json',failures)
                    # Return runner-capacity cancellation immediately. Never
                    # launch unlimited retries while the owner is absent.
                    raise RuntimeError('CI '+info['conclusion']+': '+('; '.join(x['message']for x in failures)or'Inspect CI steps'))
                firmware_conclusion='skipped'if self.args.reuse_firmware_run is not None else'success'
                assert any(j['name']=='b5q UEFI source build'and j['conclusion']==firmware_conclusion for j in jobs)
                return info
            time.sleep(5)
        raise TimeoutError('Resume this CI run; do not start a new build')

    def verify_firmware_reuse(self,base,current):
        import tomllib
        if git('diff','--name-only',base,current,'--','patches/uefi-b5q','UniXNU-b5q/scripts/check-b5q-uefi.py'):
            raise ValueError('Firmware patches or preflight changed; rebuild firmware')
        boards=[tomllib.loads(git('show',commit+':UniXNU-b5q/board.toml'))['firmware']for commit in (base,current)]
        if boards[0]!=boards[1]:raise ValueError('Board firmware configuration changed; rebuild firmware')
        edk2=[tomllib.loads(git('show',commit+':UniXNU-b5q/unixnu.lock'))['source']['edk2']for commit in (base,current)]
        if edk2[0]!=edk2[1]:raise ValueError('Firmware edk2 pin changed; rebuild firmware')
        # Only external checkout pins in the firmware job are firmware inputs.
        # Kernel pins and workflow trigger/skip conditions may change independently.
        def pins(commit):
            job=git('show',commit+':.github/workflows/'+self.workflow).split('\n  firmware:\n',1)[1]
            job=re.split(r'\n  \S',job,maxsplit=1)[0]
            values={}
            for step in re.split(r'\n      - ',job):
                if 'uses: actions/checkout@'not in step:continue
                fields=dict(re.findall(r'^\s+(repository|ref|path):\s*(\S+)\s*$',step,re.M))
                if 'repository'in fields:values[fields['path']]=(fields['repository'],fields['ref'])
            if not {'UniXNU','UniXNU/drivers/DarwinBoot','uefi-b5q'}<=values.keys():
                raise ValueError('Cannot identify firmware checkout pins')
            return values
        if pins(base)!=pins(current):raise ValueError('Firmware checkout pins changed; rebuild firmware')

    def firmware(self,run):
        info=self.api('/actions/runs/'+str(run))
        if self.args.reuse_firmware_run is not None:self.verify_firmware_reuse(info['head_sha'],self.state['commit'])
        artifacts=self.api('/actions/runs/'+str(run)+'/artifacts?per_page=100')['artifacts']
        matches=[a for a in artifacts if a['name']=='b5q-uefi-fd-'+info['head_sha']and not a['expired']]
        if len(matches)!=1:raise ValueError('Expected the current compiled firmware artifact')
        artifact=matches[0]
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*args,**kw):return None
        with tempfile.TemporaryDirectory(prefix='firmware-transfer-',dir=self.work)as td:
            archive=Path(td)/'artifact.zip'
            req=urllib.request.Request('https://api.github.com/repos/'+self.repo+'/actions/artifacts/'+str(artifact['id'])+'/zip',headers=self.headers)
            try:response=urllib.request.build_opener(NoRedirect).open(req,timeout=60)
            except urllib.error.HTTPError as error:
                if error.code!=302:raise
                url=error.headers['Location'];parts=urllib.parse.urlsplit(url)
                if parts.scheme!='https'or not any((parts.hostname or'').endswith(x)for x in ['.blob.core.windows.net','.githubusercontent.com','.amazonaws.com']):raise ValueError('Unexpected artifact host')
                response=urllib.request.urlopen(url,timeout=120)
            with response,archive.open('wb')as out:
                while block:=response.read(1<<20):out.write(block)
            if artifact.get('digest')!='sha256:'+sha(archive):raise ValueError('Firmware artifact digest mismatch')
            with zipfile.ZipFile(archive)as z:
                members=[m for m in z.infolist()if Path(m.filename).name=='SILICIUM_UEFI.fd']
                if len(members)!=1:raise ValueError('Expected one actual FD')
                m=members[0];assert '..'not in Path(m.filename).parts and not Path(m.filename).is_absolute()
                assert stat.S_IFMT(m.external_attr>>16)!=stat.S_IFLNK
                target=self.work/'SILICIUM_UEFI.fd';target.write_bytes(z.read(m))
            save(self.work/'firmware.json',dict(commit=info['head_sha'],run=run,github_digest_verified=True,
                sha256=sha(target),bytes=target.stat().st_size))
            return target

    def finish(self,run):
        fd=self.stage('download-firmware',lambda:self.firmware(
            self.args.reuse_firmware_run if self.args.reuse_firmware_run is not None else run))
        ci=self.work/'ci'
        if not ci.exists():self.stage('download-kernel',lambda:self.command('download-kernel',sys.executable,
            ROOT/'scripts/b5q-install/download-ci-artifact.py','--run',run,'--out',ci))
        if (self.work/'esp.img').exists():
            packaged=json.loads((self.work/'package.json').read_text())
            if set(packaged.get('GPUBundle_transition_cdhashes',[]))!=set(self.prior_plugin_cdhashes)-set(packaged['GPUBundle_cdhashes']):
                raise ValueError('Existing ESP lacks the requested previous-plugin transition; use a clean output directory')
            hal=packaged.get('AudioHAL',{})
            if set(hal.get('transition_cdhashes',[]))!=set(self.prior_audio_hal_cdhashes)-{hal.get('cdhash')}:
                raise ValueError('Existing ESP lacks the requested previous-HAL transition; use a clean output directory')
        if not(self.work/'esp.img').exists():self.stage('verify-and-package-ESP',lambda:self.command('package-ESP',sys.executable,
            ROOT/'UniXNU-b5q/scripts/rebuild-b5q-native-payload.py','package-return',ci,self.work,fd,
            *([ROOT/self.args.reuse_loader_ci]if self.args.reuse_loader_ci else []),
            *[arg for value in self.prior_plugin_cdhashes for arg in ('--keep-prior-plugin-cdhash',value)],
            *[arg for value in self.prior_audio_hal_cdhashes for arg in ('--keep-prior-audio-hal-cdhash',value)],
            *(['--reuse-metal-overlay',ROOT/self.args.reuse_metal_overlay]if self.args.reuse_metal_overlay else [])))
        if self.args.reuse_firmware_run is None and not(self.work/'boot.img').exists():self.stage('package-boot',lambda:self.command('package-boot',sys.executable,
            ROOT/'scripts/b5q-install/package-usb-dma-boot.py','--fd',fd,'--esp',self.work/'esp.img',
            '--baseline',ROOT/'artifacts/b5q-boot-memory-v8/boot.img','--out',self.work,'--physical-esp',
            '--standalone-loader',ci/'runtime/DarwinBoot.efi'))
        self.state.update(status='HOST_VERIFIED_PENDING_HARDWARE',passed=True,
            outputs={n:dict(path=str(self.work/n),bytes=(self.work/n).stat().st_size,sha256=sha(self.work/n))for n in (['esp.img'] if self.args.reuse_firmware_run is not None else ['boot.img','esp.img'])})
        overlay=self.work/'NativeAdrenoMetal.bundle'
        if not overlay.is_dir():raise ValueError('Paired GPUBundle is missing')
        executable=overlay/'Contents/MacOS/NativeAdrenoMetal'
        self.state['GPUBundle']=dict(path=str(overlay),executable_sha256=sha(executable),
            files={str(p.relative_to(overlay)):dict(bytes=p.stat().st_size,sha256=sha(p)) for p in sorted(overlay.rglob('*')) if p.is_file()})
        packaged=json.loads((self.work/'package.json').read_text())
        if packaged.get('GPUBundle_driver_arch')=='NativeAdrenoMetalV2':
            publish_marker=self.work/'NativeAdrenoMetal.publish'
            if not publish_marker.is_file() or not publish_marker.read_text().strip():
                raise ValueError('V2 package is missing NativeAdrenoMetal.publish')
            self.state['GPUBundle']['publish']=dict(path=str(publish_marker),
                bytes=publish_marker.stat().st_size,sha256=sha(publish_marker))
        save(self.work/'release.json',self.state);print(json.dumps(self.state['outputs'],indent=2),flush=True)

    def execute(self):
        self.stage('preflight',self.preflight)
        if self.args.mode=='start':
            commit=self.stage('commit-and-push-main',self.commit)
            run=self.stage('dispatch',lambda:self.dispatch(commit))
        else:
            if not self.args.run:raise ValueError('resume requires --run')
            run=self.args.run;commit=self.api('/actions/runs/'+str(run))['head_sha']
            if commit!=git('rev-parse','HEAD'):raise ValueError('Resume the source commit matching the returned build')
            self.state['commit']=commit
        self.state['ci_run']=run;save(self.work/'release.json',self.state)
        self.stage('CI',lambda:self.wait(run,commit));self.finish(run)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['start','resume'])
    p.add_argument('--config',default='scripts/b5q-release.json');p.add_argument('--review',default='current')
    p.add_argument('--work-dir',default='artifacts/b5q-dynamic-video-release');p.add_argument('--scope');p.add_argument('--checks')
    p.add_argument('--message',default='b5q: fix DP teardown, dynamic VIDEO DMA and SDR Metal compatibility')
    p.add_argument('--run',type=int);p.add_argument('--timeout',type=int,default=21600)
    p.add_argument('--reuse-kernel-run',type=int,help='Reuse an already completed kernel for a frontend-only correction')
    p.add_argument('--keep-prior-plugin-cdhash',action='append',default=[])
    p.add_argument('--prior-plugin-package',help='Verified previous package.json; retain only its current plugin, never its older transitions')
    p.add_argument('--keep-prior-audio-hal-cdhash',action='append',default=[])
    p.add_argument('--prior-audio-hal-package',help='Verified previous HAL package; retain its current HAL only')
    p.add_argument('--reuse-metal-overlay',help='Reuse an existing validated GPUBundle and pair its trust without recompiling Metal')
    p.add_argument('--reuse-loader-ci',help='Reuse a verified standalone loader paired with the selected firmware run')
    p.add_argument('--fresh-loader',action='store_true',help='Package the freshly built DarwinBoot.efi from CI alongside a reused FD')
    p.add_argument('--reuse-firmware-run',type=int,help='Reuse a digest-verified FD from a run with identical firmware inputs')
    args=p.parse_args();release=Release(args)
    try:release.execute()
    except Exception as e:
        release.state.update(status='FAILED',passed=False,error=str(e));save(release.work/'release.json',release.state)
        raise SystemExit(str(e))from None


if __name__=='__main__':main()
