#!/usr/bin/env python3
"""Run real CLI/runtime preparation in a fresh fixture; mock only build/fetch/OS tools.

This proves dependency and artifact handoff, not a macOS native build or a
full kernel link. No pre-existing generated.json/addon/cache is used.
"""
from pathlib import Path
import contextlib,hashlib,importlib.util,json,os,subprocess,sys,tempfile,tomllib,types
from unittest.mock import patch
R=Path(__file__).resolve().parents[2];W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-mainline-alignment-local')).resolve();W.mkdir(parents=True,exist_ok=True)
sys.path[:0]=[str(R/'UniXNU/scripts'),str(R/'UniXNU-b5q/scripts')]
from unixnu import cli,runtime
from b5q_display import runtime_source_id

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
builder=load('native_builder_handoff',R/'UniXNU-b5q/scripts/build-b5q-native-system.py');codec=load('addon_handoff',R/'UniXNU/scripts/addon-add-dir.py')
checks=[]
with tempfile.TemporaryDirectory(prefix='clean-ci-handoff-',dir=W)as td:
 t=Path(td);tree=t/'tree';(tree/'scripts').mkdir(parents=True);(tree/'drivers/AdrenoMetal/bridge').mkdir(parents=True)
 (tree/'drivers/AdrenoMetal/bridge/input.rs').write_text('// fixture source identity\n')
 (tree/'scripts/addon-add-dir.py').write_bytes((R/'UniXNU/scripts/addon-add-dir.py').read_bytes())
 board=tomllib.loads((R/'UniXNU-b5q/board.toml').read_text());board['payload']['runtime']['tool']='scripts/fixture-runtime-builder.py'
 work=t/'work';work.mkdir();seed=t/'native-empty.dbr'
 from macos_container import empty_seed
 seed.write_bytes(empty_seed(board['payload']['runtime']['data_bytes']))
 args=cli.parser().parse_args(['build','kernel','runtime','--device',str(R/'UniXNU-b5q'),'--os','macos-27.3-26C5035r','--data-ramdisk',str(seed)])
 ctx=types.SimpleNamespace(args=args,board=board,work=work,tree=tree,device=R/'UniXNU-b5q',logs=t/'logs',modules={},need_config=lambda:{},refuse_example=lambda:None)
 calls=[]
 class FakeIPSW:
  def __init__(self,context):pass
  def disk_image(self,name):return t/(name.replace(',','-')+'.dmg')
  def extract(self,name):return t/(name.replace(',','-')+'.trust')
 def runtime_tool(command,**kwargs):
  request=json.loads(Path(command[-1]).read_text());directory=Path(request['output']);calls.append('runtime-builder')
  assert [r['name']for r in request['prime_images']]==['OS','SystemOS','App']
  assert request['data_ramdisk']==str(seed) and seed.stat().st_size==32
  addon=directory/'media-addon.bin';trust=directory/'media-owner-trust.bundle';trust.write_bytes(b'fixture-trust')
  codec.write(addon,[('GPUBundles/NativeAdrenoMetal.bundle/Contents/Resources/gpu-build.json',0o644,json.dumps({'target':'macos27','metal_source_sha256':runtime_source_id(tree)}).encode())])
  (directory/'generated.json').write_text(json.dumps(dict(data_ramdisk=str(seed),gpu_addon=str(addon),trust_cache=str(trust))))
 def kernel_build(context,modules):
  assert calls==['runtime-builder'];assert builder.completed_runtime(context).name=='media-addon.bin';calls.append('kernel-build');return None
 with patch.object(cli,'prepare',return_value={}),patch.object(cli.kernel,'preflight'),patch.object(cli.kernel,'build',side_effect=kernel_build),patch.object(cli.kernel,'prelink',side_effect=lambda *a:calls.append('kernel-link')),patch.object(cli.toolchain,'environment',return_value=contextlib.nullcontext()),patch.object(runtime,'Ipsw',FakeIPSW),patch.object(runtime,'run',side_effect=runtime_tool),patch.object(runtime,'bind_seed',side_effect=AssertionError('empty native seed must never use legacy UUID binder')):
  cli.cmd_build(ctx)
 assert calls==['runtime-builder','kernel-build','kernel-link'] and ctx._runtime_prepared
 assert (work/'runtime/generated.json').is_file() and(work/'runtime/inputs.json').is_file()
 assert builder.completed_runtime(ctx)==work/'runtime/media-addon.bin'
 checks.append('actual-CLI-kernel-runtime-produces-generated-and-stamped-addon-before-kernel-without-bind_seed')
 addon=work/'runtime/media-addon.bin';original=addon.read_bytes();addon.write_bytes(original+b'corrupt')
 try:builder.completed_runtime(ctx)
 except ValueError:pass
 else:raise AssertionError('changed runtime artifact accepted')
 addon.write_bytes(original);checks.append('native-system-rejects-tampered-completed-runtime')
 # Execute the real dependency selector: only fetch/submodule/tree effects are mocked.
 edk=types.SimpleNamespace(name='edk2',kind='refer',origin='git',path=t/'edk2')
 (edk.path/'MdePkg').mkdir(parents=True);(edk.path/'MdePkg/MdePkg.dec').write_text('fixture')
 modules={('refer','edk2'):edk};seen=[]
 def fetch(context,mods,only):seen.append(only);assert 'edk2'in only
 with patch.object(cli.feeds,'update_submodules'),patch.object(cli.feeds,'resolve',return_value=modules),patch.object(cli.feeds,'fetch',side_effect=fetch),patch.object(cli.tree,'assemble'):
  got=cli.prepare(ctx,['payload','package'])
 from unixnu.package import edk2_dir
 ctx.option=lambda *a:None
 assert edk2_dir(ctx,got)==edk.path and seen
 checks.append('real-prepare-payload-package-fetches-and-resolves-edk2-on-clean-tree')
 workflow=(R/'.github/workflows/b5q-p0-p5.yml').read_text()
 assert './unixnu build kernel runtime --device'in workflow and 'gpu-v1'not in workflow and workflow.count('gpu-v2')==2
 assert "prepare(ctx,['payload','package'])"in(R/'UniXNU-b5q/scripts/build-b5q-loader.py').read_text()
 checks.append('workflow-kernel-runtime-loader-package-and-gpu-v2-contracts')
(W/'ci-handoff-tests.json').write_text(json.dumps(dict(passed=True,checks=checks,native_macos_build_performed=False,scope='Real CLI/runtime/dependency code with mocked kernel/tool/fetch; macOS BaseTools compilation remains native-build evidence',hardware_verified=False),indent=2)+'\n')
for name in checks:print('PASS',name,flush=True)
