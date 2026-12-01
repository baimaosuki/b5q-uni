#!/usr/bin/env python3
"""Check CI-built callbacks/zero-apps_smmu against actual new core objects."""
import argparse,hashlib,importlib.util,json,os,shutil,subprocess,sys
from pathlib import Path
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
p=argparse.ArgumentParser(description=__doc__)
for key in ['ci','out']:p.add_argument('--'+key,type=Path,required=True)
a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
origins={}
names=['QcomDwc3.o','ArmCpu.o','BoardClock.o','ArmDTPlatform.o','ButtonProbe.o','NativeHidInput.o','B5qTouch.o','ThermalLevel.o','IOUserClient.cpo']
for name in names:
 matches=list(a.ci.rglob(name));assert len(matches)==1,(name,matches)
 src=matches[0];shutil.copyfile(src,a.out/name);origins[name]=dict(source='actual new CI',path=str(src),sha256=hashlib.sha256(src.read_bytes()).hexdigest())
archive,=a.ci.rglob('libAdreno740.a')
ar=R/'tools/llvm21/usr/lib/llvm-21/bin/llvm-ar'
env=dict(os.environ,LD_LIBRARY_PATH=str(R/'tools/llvm21/usr/lib/x86_64-linux-gnu'))
for name in ['B5qGpu.o','ShengGmu.kit.o']:
 data=subprocess.check_output([str(ar),'p',str(archive),name],env=env)
 (a.out/name).write_bytes(data)
 origins[name]=dict(source='actual returned GPU archive',path=str(archive),member=name,sha256=hashlib.sha256(data).hexdigest())
subprocess.run([sys.executable,str(R/'scripts/b5q-install/check-usb-gmu-pac.py'),'--usb',str(a.out/'QcomDwc3.o'),
 '--armcpu',str(a.out/'ArmCpu.o'),'--gpu',str(a.out/'B5qGpu.o'),'--gmu',str(a.out/'ShengGmu.kit.o'),
 '--extended-dir',str(a.out),'--out',str(a.out/'callbacks.json')],check=True)
spec=importlib.util.spec_from_file_location('pacscan',R/'scripts/b5q-install/check-proctop-pac.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
checks={}
for path in sorted(a.ci.rglob('*.o')):
 # Core/platform objects legitimately contain other unrelated addresses;
 # apply this boundary to every newly returned b5q board/USB object.
 if not any(part in str(path)for part in ['/native-legacy-display/','/qcom-dwc3/']):continue
 scan=m.scan(path);values={};identity_comparisons=[]
 for index,ins in enumerate(scan['instructions']):
  op=ins.op_str.replace(' ','').split(',')
  if ins.mnemonic in ('mov','movz','movn','movk')and len(op)>=2 and op[1].startswith('#'):
   reg='x'+op[0][1:];imm=int(op[1][1:],0);shift=int(op[2].removeprefix('lsl#'),0)if len(op)>2 else 0
   value=((values.get(reg,0)&~(65535<<shift))|(imm<<shift))if ins.mnemonic=='movk'else ~(imm<<shift)if ins.mnemonic=='movn'else imm<<shift
   values[reg]=value&((1<<(32 if op[0][0]=='w'else 64))-1)
   if 0x15000000<=values[reg]<0x150d0000:
    # The handoff validator compares a firmware-supplied base with its
    # identity. It neither creates an MMIO descriptor nor dereferences it.
    following=scan['instructions'][index+1]
    imports={n for n,_,k in scan['symbols']if k==1}
    assert path.name=='B5qVideoMemory.o' and values[reg]==0x15000000
    args=[r.strip()for r in following.op_str.split(',')]
    compare=following.mnemonic=='cmp'and reg in ['x'+r[1:]for r in args]
    # Clang can also materialize the validated constant when copying the
    # handoff to *out; it is a stored value, never a dereference address.
    store=following.mnemonic in ('str','stp')and reg in ['x'+r[1:]for r in args[:1 if following.mnemonic=='str'else 2]]and '['+reg not in following.op_str.replace(' ','')
    assert compare or store
    assert not any(any(v in n for v in ('IODeviceMemory','ioremap','IOMap','withRange','IOMemoryDescriptor'))for n in imports)
    identity_comparisons.append(hex(ins.address))
  elif ins.mnemonic in ('ret','retab','bl','blr','blraa','braa')or ins.mnemonic.startswith('b.'):values.clear()
 assert not any('smmu_configure_bypass'in n or 'smmu_plan_bypass'in n for n,_,_ in scan['symbols'])
 checks[str(path.relative_to(a.ci))]=dict(sha256=scan['sha256'],instructions=len(scan['instructions']),apps_smmu_MMIO_materializations=0,handoff_identity_comparisons=identity_comparisons)
assert {'QcomDwc3.o','B5qVideoMemory.o','VideoProbe.o'}<={Path(n).name for n in checks}
result=dict(passed=True,origins=origins,actual_new_board_objects=checks,hardware_PAuth_execution_tested=False)
(a.out/'report.json').write_text(json.dumps(result,indent=2)+'\n')
print('PASS actual CI callback PAC and',len(checks),'board objects: no global apps_smmu MMIO; VIDEO identity comparison is not an MMIO access')
