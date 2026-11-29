#!/usr/bin/env python3
"""Build the official payload with verified Data recovery seed and board inputs."""
import argparse,hashlib,importlib.util,json,os,subprocess,sys
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--unixnu',type=Path,required=True);p.add_argument('--device',type=Path,required=True);p.add_argument('--font-source',type=Path,required=True);p.add_argument('--data-ramdisk',type=Path,required=True);p.add_argument('--reuse-addon',action='store_true');a=p.parse_args()
core,device,font=a.unixnu.resolve(),a.device.resolve(),a.font_source.resolve()
sys.path.insert(0,str(core/'scripts'))
from unixnu.cli import parser
from unixnu.config import Context
from unixnu import feeds,patches,pipeline
ctx=Context(parser().parse_args(['build','payload','--device',str(device),'--os','macos-27.3-26C5035r']))
work=ctx.work;runtime=work/'runtime';runtime.mkdir(parents=True,exist_ok=True)
# Stable across fresh work directories and CI/cache eviction.
from b5q_identity import write_seed
seedfile=runtime/'build-platform-seed'
write_seed(seedfile)
seed=runtime/'data.dbr'
import shutil
provided=a.data_ramdisk.resolve()
# Local pre-CI checks bind source inputs; returned output verification runs locally.
shutil.copyfile(provided,seed)
shutil.copyfile(provided.with_name('data-seed.json'),runtime/'data-seed.json')
trust=provided.with_name('original-ipsw-trust.bundle')
if not trust.is_file():raise SystemExit('Original IPSW trust bundle is missing')
env=dict(os.environ,UNIXNU_UNIQUE_CHIP_ID=seedfile.read_text().strip(),UNIXNU_UEFI=str(font))
# The official runtime invokes boot_shims only when it collects/pairs trust itself.
trust_args=[] if ctx.board.get('payload',{}).get('runtime',{}).get('boot_shims') else ['--trust-cache',str(trust)]
from b5q_display import prepare as prepare_display, runtime_reusable
prepare_display(ctx.tree)
addon_input=provided.with_name('gpu-addon.bin');owner_trust=provided.with_name('owner-trust.bundle')
if a.reuse_addon and not runtime_reusable(ctx.tree,addon_input):
 # The kernel step may already have built this exact new runtime. Prefer
 # that completed pair before asking the official builder to rebuild it.
 completed=runtime/'generated.json'
 record=json.loads(completed.read_text()) if completed.is_file() else {}
 candidate=Path(record.get('gpu_addon',''));candidate_trust=Path(record.get('trust_cache',''))
 if candidate.is_file() and candidate_trust.is_file() and runtime_reusable(ctx.tree,candidate):
  addon_input,owner_trust=candidate,candidate_trust
  print('Reusing the matching runtime completed by the kernel step')
 else:
  print('Display/Metal sources changed; building the matching runtime from source with existing Mesa/Rust caches')
  a.reuse_addon=False
if a.reuse_addon:
 # Refresh the plist explicitly even when the GPU base is reused. The
 # native runtime still builds/merges wireless, media and fresh trust entries.
 refreshed=runtime/'reused-addon-current-policy.bin'
 subprocess.run([sys.executable,str(device/'scripts/refresh-b5q-addon-policy.py'),'--unixnu',str(core),
     '--input',str(addon_input),'--out',str(refreshed)],check=True)
 trust_args=['--gpu-addon',str(refreshed),'--owner-trust-cache',str(owner_trust)]
subprocess.run([str(core/'unixnu'),'build','payload','--device',str(device),'--os','macos-27.3-26C5035r','--data-ramdisk',str(seed),*trust_args],cwd=core,env=env,check=True)
subprocess.run([sys.executable,str(device/'scripts/pair-b5q-seed-trust.py'),'--unixnu',str(core),
 '--payload',str(work/'payload/payload.img'),'--metadata',str(runtime/'data-seed.json'),
 '--report',str(runtime/'seed-trust-pairing.json')],check=True)
files={'kernel.macho':work/'kernel/kernel.macho','payload.img':work/'payload/payload.img'}
modules=feeds.resolve(ctx);plan=patches.plan(ctx,modules)
manifest=pipeline.write_manifest(ctx,modules,plan,files)
data=json.loads(manifest.read_text());data['scope']='b5q macOS27.3 build; baseline hardware evidence is separate from qualification of this new image'
data['storage']={'ramblock':True,'verified_root_implementation':True,'ufs_controller':True,'persistent_block_writes':'validated B5QDATA1 Data window and XNU2LOG.BIN A/B slots only', 'root_read_only':True, 'log_file':'XNU2LOG.BIN','smmu_mode':'firmware-owned handoff; zero EL1 apps_smmu MMIO','persistent_root_windows':True,'root_partition':'macosroot','data_seed':'verified 4GiB RAM recovery seed; default persistent Data selected independently by board arguments'}
data['identity']={'kind':'stable b5q platform namespace retained from review21','published_seed':False}
data['memory_handoff']={'dts_dram':'b5q low physical bank 0x80000000 + 0x80000000 for DRAM classification; not the allocator window','physical_window':'DarwinBoot EFI allocator at load time, not a fabricated b5q physical address'}
data['hardware_tested']=False
if (work/'kernel-reuse.json').is_file():data['kernel_reuse']=json.loads((work/'kernel-reuse.json').read_text())
data['data_seed']=json.loads((runtime/'data-seed.json').read_text())
data['runtime_build']={'boot_shims':bool(ctx.board.get('payload',{}).get('runtime',{}).get('boot_shims')),'tool_patch':'UniXNU-b5q/patches/tools/macos-2g-ram-data.patch','watchdogd':'disabled in RAM Data launchd disabled.plist; v10 has no BootWatchdogPolicy argument handler'}
manifest.write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')
print('Built first-root kernel, FAT payload and package manifest; verification is performed locally after return')
