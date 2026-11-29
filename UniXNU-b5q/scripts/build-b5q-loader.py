#!/usr/bin/env python3
"""Build the selected upstream DarwinBoot with Samsung handoff only.

This builds a UEFI driver file, not the phone firmware. Existing HAL producers,
page tables and the64MiB PCIe pool remain unchanged. Reserved/no-map pages are
not declared free by this tool.
"""
import argparse,hashlib,json,os,shutil,subprocess,sys
from pathlib import Path

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--unixnu',type=Path,required=True);p.add_argument('--device',type=Path,required=True);a=p.parse_args()
 core=a.unixnu.resolve();device=a.device.resolve();sys.path.insert(0,str(core/'scripts'))
 from unixnu.cli import parser,prepare
 from unixnu.config import Context
 from unixnu.package import edk2_dir
 from unixnu.util import clang_bin
 ctx=Context(parser().parse_args(['build','payload','--device',str(device),'--os','macos-27.3-26C5035r']))
 modules=prepare(ctx,['payload','package']);edk=edk2_dir(ctx,modules);loader=ctx.tree/'drivers/DarwinBoot'
 from b5q_loader import prepare as prepare_loader
 prepare_loader(loader)
 patch=device/'patches/components/darwinboot-samsung-handoff.patch'
 out=ctx.work/'loader';conf=out/'Conf';conf.mkdir(parents=True,exist_ok=True)
 tools=edk/'BaseTools'
 if not (tools/'Source/C/bin/GenFw').is_file():subprocess.run(['make','-C',str(tools/'Source/C'),'-j',str(ctx.jobs)],check=True)
 for n in ['target','tools_def','build_rule']:shutil.copyfile(tools/'Conf'/(n+'.template'),conf/(n+'.txt'))
 env=dict(os.environ,WORKSPACE=str(out),PACKAGES_PATH=os.pathsep.join(map(str,[loader,ctx.tree/'package',edk])),
  EDK_TOOLS_PATH=str(tools),CONF_PATH=str(conf),PYTHON_COMMAND=sys.executable,
  CLANG_BIN=os.environ.get('CLANG_BIN') or clang_bin(ctx.work/'toolchain'),PATH=os.pathsep.join([str(tools/'BinWrappers/PosixLike'),str(tools/'Source/C/bin'),os.environ['PATH']]))
 subprocess.run(['build','-p','DarwinBootPkg/DarwinBoot.dsc','-a','AARCH64','-b','DEBUG','-t','CLANGPDB','-n',str(ctx.jobs)],env=env,cwd=out,check=True)
 result=out/'build/DarwinBoot/DEBUG_CLANGPDB/AARCH64/DarwinBoot.efi'
 if not result.is_file():raise ValueError('standalone DarwinBoot build output missing')
 target=ctx.work/'runtime/DarwinBoot.efi';target.parent.mkdir(exist_ok=True);shutil.copyfile(result,target)
 target.with_suffix('.json').write_text(json.dumps(dict(upstream='98f528dd3c367c22de8635254494b52a0d67e343',board_patch_sha256=hashlib.sha256(patch.read_bytes()).hexdigest(),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),firmware_rebuilt=False,hardware_verified=False),indent=2)+'\n')
if __name__=='__main__':main()
