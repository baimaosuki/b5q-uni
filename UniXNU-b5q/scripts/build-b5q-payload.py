#!/usr/bin/env python3
"""Build the official payload with verified Data recovery seed and board inputs."""
import argparse,hashlib,importlib.util,json,os,subprocess,sys
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--unixnu',type=Path,required=True);p.add_argument('--device',type=Path,required=True);p.add_argument('--font-source',type=Path,required=True);p.add_argument('--data-ramdisk',type=Path,required=True);p.add_argument('--reuse-addon',action='store_true');p.add_argument('--apfs-container',type=Path);a=p.parse_args()
core,device,font=a.unixnu.resolve(),a.device.resolve(),a.font_source.resolve()
sys.path.insert(0,str(core/'scripts'))
from unixnu.cli import parser
from unixnu.config import Context
from unixnu import feeds,patches,pipeline
ctx=Context(parser().parse_args(['build','payload','--device',str(device),'--os','macos-27.3-26C5035r']))
work=ctx.work;runtime=work/'runtime';runtime.mkdir(parents=True,exist_ok=True)
# Stable across fresh work directories and CI/cache eviction.
from b5q_identity import write_seed
from unixnu.cli import prepare
from unixnu import payload as payload_step,kernel as kernel_step
from b5q_display import prepare as prepare_display,runtime_reusable
seedfile=runtime/'build-platform-seed';write_seed(seedfile)
if not a.apfs_container:raise ValueError('native APFS payload requires --apfs-container from the actual native builder')
# Use the runtime already built by this kernel invocation. Validate the exact
# source stamp, the source KMD ABI and each paired file's recorded SHA.
modules=prepare(ctx,['payload'])
prepare_display(ctx.tree)
record=json.loads((runtime/'inputs.json').read_text());generated=json.loads((runtime/'generated.json').read_text())
for name,item in record['inputs'].items():
 path=Path(item['path'])
 if not path.is_file()or hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']:raise ValueError('Completed runtime input changed: '+name)
addon=Path(generated['gpu_addon']);trust=Path(generated['trust_cache'])
if not runtime_reusable(ctx.tree,addon):raise ValueError('Completed runtime is stale for current Metal source')
kernel_step.require_adreno_abi(work/'kernel/kernel.macho',kernel_step.adreno_abi_sha256(ctx))
ctx.args.data_ramdisk=str(a.apfs_container.resolve()/'scratch-data.img')
ctx.args.gpu_addon=str(addon);ctx.args.owner_trust_cache=str(trust);ctx.args.trust_cache=None
ctx.args.apfs_container=str(a.apfs_container.resolve());ctx.args.unique_chip_id=seedfile.read_text().strip()
ctx.uefi=font
payload_step.begin_build(ctx);payload_step.build(ctx);payload_step.finish_build(ctx)
files={'kernel.macho':work/'kernel/kernel.macho','payload.img':work/'payload/payload.img'}
modules=feeds.resolve(ctx);plan=patches.plan(ctx,modules)
manifest=pipeline.write_manifest(ctx,modules,plan,files)
data=json.loads(manifest.read_text());data['scope']='b5q macOS27.3 build; baseline hardware evidence is separate from qualification of this new image'
data['storage']={'ramblock':True,'ufs_controller':True,'layout':'native APFS System/Data group',
 'persistent_block_writes':'strict Entry36 SHNGDATA store and separately validated ESP journal slots',
 'system_read_only':True,'root_content_authentication':'explicit CSR-authorized unsealed development System, upstream PR242',
 'smmu_mode':'firmware-owned handoff; zero EL1 apps_smmu MMIO',
 'partition_first':3406336,'partition_last':59654134,'tail_unallocated_bytes':10737418240,
 'container':json.loads((a.apfs_container/'disk.json').read_text())}
data['identity']={'kind':'stable b5q platform namespace retained from review21','published_seed':False}
data['memory_handoff']={'dts_dram':'b5q low physical bank 0x80000000 + 0x80000000 for DRAM classification; not the allocator window','physical_window':'DarwinBoot EFI allocator at load time, not a fabricated b5q physical address'}
data['hardware_tested']=False
if (work/'kernel-reuse.json').is_file():data['kernel_reuse']=json.loads((work/'kernel-reuse.json').read_text())
data['data_seed']={'format':'empty native container seed','logical_bytes':230379749376,'sha256':hashlib.sha256(Path(ctx.args.data_ramdisk).read_bytes()).hexdigest()}
data['runtime_build']={'source':'same kernel invocation; source-stamp/ABI/paired-file hashes verified',
 'watchdogd':'default board policy installed offline in native Data; pre-mount kernel writes skipped',
 'dynamic_policy':'legacy writable Data only; native boot defaults come from the image'}
if (runtime/'native-runtime-source.json').is_file():
 data['runtime_build']['source']='completed earlier runtime; artifact digest, source stamp, KMD ABI and paired input SHA verified'
 data['runtime_build']['reuse']=json.loads((runtime/'native-runtime-source.json').read_text())
if (a.apfs_container/'independent-system-source.json').is_file():
 data['storage']['independent_system_source']=json.loads((a.apfs_container/'independent-system-source.json').read_text())
manifest.write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')
print('Built first-root kernel, FAT payload and package manifest; verification is performed locally after return')
