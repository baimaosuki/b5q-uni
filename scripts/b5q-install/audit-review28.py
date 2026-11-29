#!/usr/bin/env python3
"""Record Review28 and its explicitly adopted Review27 payload-blocker fix."""
from pathlib import Path
import difflib
import hashlib
import json
import mmap
import struct
import subprocess
import sys
import tomllib

R=Path(__file__).resolve().parents[2]
W=R/'artifacts/b5q-review28-local'
SCOPE=W/'gates'
BASE='0523038a59c2f649edaacaf2d36e1d2169a535dd'
CARRY_IN=[
 'UniXNU-b5q/patches/tools/b5q-review26-turnip-diagnostics.patch',
 'UniXNU-b5q/scripts/make-review26-turnip-patch.py',
 'scripts/b5q-install/audit-review27.py',
 'scripts/b5q-install/test-m2v-mesa-memory.py',
 'scripts/b5q-install/test-mesa-prefix.py',
]
SOURCES=[
 'UniXNU-b5q/package/B5qDpBoard.h','UniXNU-b5q/package/B5qDpDisplay.cpp',
 'UniXNU-b5q/package/B5qBtRootKeys.c','UniXNU-b5q/package/B5qUfs/B5qUfs.cpp',
 'UniXNU-b5q/patches/tools/b5q-review28-swap-completion.patch',
 'UniXNU-b5q/scripts/b5q_display.py','UniXNU-b5q/scripts/build-b5q-gop-27.py',
 'UniXNU-b5q/porting.toml','scripts/b5q-install/pre-ci-v33d.py',
 'scripts/b5q-install/test-review15.py','scripts/b5q-install/test-review16.py','scripts/b5q-install/test-review17.py',
 'scripts/b5q-install/test-review26.py','scripts/b5q-install/test-review28.py',
 'scripts/b5q-install/audit-review28.py','tests/b5q-ufs/test-dp-board.py',
 'tests/b5q-ufs/test-dp-display.py','tests/b5q-ufs/review26-bt-bonds.c',
]+CARRY_IN
def sha(p):
 with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def save(p,j):p.write_text(json.dumps(j,indent=2)+'\n')
def git(*a):return subprocess.check_output(['git','-C',str(R),*a])
def line(path,needle):
 rows=(R/path).read_text().splitlines()
 hits=[i for i,s in enumerate(rows,1) if needle in s]
 assert hits,(path,needle)
 return dict(path=path,line=hits[0],text=rows[hits[0]-1])

baseline=json.loads((W/'baseline.json').read_text())
assert git('rev-parse','HEAD').decode().strip()==BASE
assert git('branch','--show-current').decode().strip()=='main'
assert not git('diff','--cached','--name-only').strip()
protected=baseline['protected_sha256']
assert len(protected)==70 and all(sha(R/n)==h for n,h in protected.items())
assert len(' '.join(tomllib.loads((R/'UniXNU-b5q/board.toml').read_text())['payload']['kernel_args']).encode())==1023
gate=W/'gates/v33d-local-gates.json';j=json.loads(gate.read_text())
assert j['passed'] and len(j['checks'])==50 and all(c['passed'] for c in j['checks'])
for check in j['checks']:
 if 'log_sha256' in check:
  assert sha(W/'gates'/(check['name']+'.log'))==check['log_sha256'],check['name']
focused=W/'gates/review28-tests.json';f=json.loads(focused.read_text());assert f['passed']
dp=R/'artifacts/b5q-p5-work/local-regression/report.json';d=json.loads(dp.read_text());assert d['passed'] and len(d['checks'])==26
target=R/'artifacts/b5q-p5-work/target/report.json';t=json.loads(target.read_text())
assert t['target_compile_passed'] and t['external_IOMFB_PAC_match'] and t['external_IOMFB_vtable_slots']==483
xnu=R/'UniXNU-b5q/reports/xnu-patch-application.json';x=json.loads(xnu.read_text())
assert x['result']=='PASS' and len(x['patches'])==147 and all(p['result']=='PASS' for p in x['patches'])
scope_gate=SCOPE/'local-gates.json';sg=json.loads(scope_gate.read_text())
assert sg['passed'] and all(c['passed'] for c in sg['checks'])
for check in sg['checks']:
 if 'log_sha256' in check:
  assert sha(SCOPE/(check['name']+'.log'))==check['log_sha256'],check['name']
prefix=SCOPE/'mesa-prefix-tests.json';mp=json.loads(prefix.read_text())
assert mp['passed'] and all(c['passed'] for c in mp['checks'])
assert {'actual-production-validator-reproduces-original-CI-missing-Git-header-failure',
 'actual-production-Mesa-validator-accepts-recorded-added-diagnostic-header',
 'actual-production-Mesa-validator-still-rejects-unrecorded-files',
 'diagnostic-generator-reproduces-patch-and-old-new-CXX-byte-identity',
 'diagnostic-patch-header-change-invalidates-production-Metal-source-identity'} <= {c['name'] for c in mp['checks']}
diagnostic=SCOPE/'diagnostic-release-blocker-tests.json';dg=json.loads(diagnostic.read_text())
assert dg['passed'] and dg['generated_CPP_byte_identical'] and dg['before']==dg['after']
assert dg['fixed_patch_sha256']==sha(R/CARRY_IN[0])
memory=R/'sources/b5q-m2v-sync/mesa-memory/results.json';mm=json.loads(memory.read_text())
assert mm['passed'] and mm['regression_sha256']==sha(R/CARRY_IN[3])
for row in mm['prefix']:assert sha(R/row['path'])==row['sha256'],row['path']
# The authoritative complete suite is rerun after all source edits and the
# historical capture-tool move. Every recorded input must still match.
prior=json.loads((SCOPE/'local-gates.json').read_text())
changed_since_full=[n for n,h in prior['source_sha256'].items() if sha(R/n)!=h]
assert not changed_since_full,changed_since_full
bound={}
for receipt in [scope_gate,SCOPE/'static-gates.json',SCOPE/'failure-gates.json',prefix]:
 value=json.loads(receipt.read_text());assert value['passed']
 for n,h in value.get('source_sha256',{}).items():
  assert sha(R/n)==h,(receipt,n)
  assert n not in bound or bound[n]==h,n
  bound[n]=h
dirty=git('diff','--name-only','HEAD','--',*bound).decode().splitlines()
dirty+=git('ls-files','--others','--exclude-standard','--',*bound).decode().splitlines()
outside=sorted(set(dirty)-set(SOURCES))
assert not outside,outside
archive=W/'capture-tools-archive.json';archived=json.loads(archive.read_text())
assert archived['passed'] and len(archived['files'])==3
for item in archived['files']:
 assert not (R/item['source']).exists() and sha(R/item['archive'])==item['sha256'],item
base_porting=git('show','HEAD:UniXNU-b5q/porting.toml').decode()
current_porting=(R/'UniXNU-b5q/porting.toml').read_text()
import importlib.util
release_spec=importlib.util.spec_from_file_location('review28_release_contract',R/'scripts/b5q-release.py')
release=importlib.util.module_from_spec(release_spec);release_spec.loader.exec_module(release)
projected_porting,projected_areas=release.porting_snapshot(base_porting,current_porting,'reports/review28-source-audit.json','review28')
assert projected_areas==['review28-local-source-closure']

# Independently read the original arm64e implementation, rather than treating
# the supplied x86_64 causal report as evidence about this phone.
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
import b5q_cache_audit as cache
symbols=cache.D/'dyld_shared_cache_arm64e.a2s'
symbol=b'__ZNK2CA6Render17DisplayableObject11did_displayEjddd'
with symbols.open('rb') as stream:
 table=mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ)
 assert table[:4]==b'A2S\x02'
 count,strings_bytes=struct.unpack_from('<II',table,4)
 strings=12+12*count;assert strings+strings_bytes==len(table)
 offset=table.find(symbol+b'\0',strings)-strings;assert offset>=0
 encoded=struct.pack('<I',offset);at=table.find(encoded,12,strings)
 while at>=0 and (at-20)%12:at=table.find(encoded,at+1,strings)
 assert at>=0 and struct.unpack_from('<Q',table,at-8)[0]==0x18df3087c
 table.close()
ranges=[('DisplayableObject::did_display',0x18df3087c,0x360),
        ('CAHostTimeWithTime',0x18de28a4c,0x84),
        ('AccelServer frame-info subscription gate',0x18df51364,0x80)]
original=[];backing={};functions={}
for label,address,length in ranges:
 code=cache.read(address,length)
 instructions=list(cache.cs.disasm(code,address))
 functions[label]={i.address:(i.mnemonic,i.op_str) for i in instructions}
 original.append(label+'\n'+''.join(f'{i.address:#x}: {i.mnemonic} {i.op_str}\n' for i in instructions))
 for lo,hi,fo,blob,name,*rest in cache.maps:
  if lo<=address and address+length<=hi:
   path=cache.D/name
   backing[str(path.relative_to(R))]=sha(path)
   break
did=functions[ranges[0][0]]
assert did[0x18df30994]==('cbz','x25, #0x18df309f4')
assert did[0x18df30a2c]==('bl','#0x18de28a4c')
assert did[0x18df30a30]==('str','x0, [x19, #0x28]')
assert did[0x18df30a34]==('b','#0x18df30ad4')
assert did[0x18df30abc]==('casal','w9, w10, [x8]')
convert=functions[ranges[1][0]]
assert convert[0x18de28a64]==('fmov','d2, #0.50000000')
assert convert[0x18de28a68]==('fmadd','d0, d1, d0, d2')
assert convert[0x18de28a6c]==('fcvtzu','x0, d0')
original_path=W/'C2-original-QuartzCore.disasm.txt'
original_path.write_text('\n'.join(original))
original_proof=dict(architecture='arm64e',OS_build='26C5035r',
 source_mapping_sha256=backing,disassembly=str(original_path.relative_to(R)),sha256=sha(original_path),
 symbol=symbol.decode(),symbol_address='0x18df3087c',
 finding='Zero presentation time converts to host time zero and the store branch skips the slot-state CAS; the same zero-time branch remains eligible on a later callback. Original binary behavior, not physical b5q telemetry.')
report=json.loads((R/'UniXNU-b5q/reports/review28-source-audit.json').read_text())
evidence={
 '1':[line('UniXNU-b5q/patches/tools/b5q-review28-swap-completion.patch','pendingSwapTime=confirmedTime'),
      line('UniXNU-b5q/package/B5qDpDisplay.cpp','self->pendingSwapTime=a.time'),
      line('UniXNU-b5q/scripts/build-b5q-gop-27.py','slots[461]=='),
      line('artifacts/b5q-review28-local/C2-original-ABI.disasm.txt','stp x20, x9, [x19, #0x108]'),
      line('artifacts/b5q-review28-local/C2-original-QuartzCore.disasm.txt','0x18df30a30: str x0, [x19, #0x28]')],
 '2':[line('UniXNU-b5q/package/B5qDpBoard.h','owned=false;return false;'),
      line('tests/b5q-ufs/test-dp-board.py','io.failEnable=io.sticky=true')],
 '3':[line('UniXNU-b5q/package/B5qBtRootKeys.c','*actual=0;unsigned char *data=calloc'),
      line('UniXNU-b5q/package/B5qBtRootKeys.c','leave(d,l);wipe(data,BOND_MAX+HEADER);free(data)'),
      line('UniXNU-b5q/package/B5qBtBond.m','b5q_bt_bond_read(bytes')],
 '4':[line('UniXNU-b5q/package/B5qUfs/B5qUfs.cpp','if(!protocol||!location||!connection){OSSafeReleaseNULL')],
 '5':[line('artifacts/b5q-review28-local/prepared/drivers/AdrenoMetal/NativeBridgeMetalFrontend.mm','if(setDontCare)'),
      line('artifacts/b5q-review28-local/prepared/drivers/AdrenoMetal/NativeBridgeMetalFrontend.mm','if(querySurfaceGen)'),
      line('artifacts/b5q-review28-local/mesa-audit/tu_autotune.cc','algo = algorithm::PROFILED;')],
 '6':[line('.github/workflows/b5q-p0-p5.yml','gpu-v1-${{ hashFiles'),
      line('UniXNU-b5q/scripts/b5q_display.py',"path.suffix in ('.h','.mm','.cpp','.rs','.patch')"),
      line('scripts/b5q-install/test-review28.py','assert b5q_display.runtime_source_id(t)==stamp')],
}
for k,v in evidence.items():report['findings'][k]['line_evidence']=v
receipts=[gate,focused,dp,target,xnu,scope_gate,prefix,diagnostic,memory,archive]
aggregate=gate
aggregate_checks=j['checks']
carry_in_before={n:hashlib.sha256(git('show',BASE+':'+n)).hexdigest() for n in CARRY_IN}
report.update(status='HOST_VERIFIED_PENDING_HARDWARE',hardware_verified=False,
 protected70_unchanged=True,protected_sha256=protected,kernel_args_bytes=1023,
 original_arm64e_C2=original_proof,before_source_sha256=baseline['source_sha256'],
 source_paths=SOURCES,source_sha256={n:sha(R/n) for n in SOURCES},
 adopted_payload_blocker=dict(CI_run=46253047437,
  first_error='Unrecorded Mesa source changes: src/freedreno/vulkan/b5q_darwin_memory_log.h',
  source_paths=CARRY_IN,before_sha256=carry_in_before,source_sha256={n:sha(R/n) for n in CARRY_IN},
  packaging_only=True,generated_CPP_byte_identical=True,receipt=str(diagnostic.relative_to(R)),sha256=sha(diagnostic)),
 all_requested_work_complete=True,release_eligible=not outside,
 local_gate=dict(receipt=str(aggregate.relative_to(R)),receipt_sha256=sha(aggregate)),
 verification_receipts={str(p.relative_to(R)):sha(p) for p in receipts},
 final_full_gate_source_fresh=True,changed_since_full_pre_ci=changed_since_full,
 archived_capture_tools=archived['files'],
 release_authorization='Owner explicitly authorized archival, final complete local suite, main commit/push, ARM CI and ESP delivery. No phone access authorized in this release.',
 release_scope_preflight=dict(read_only=True,missing_metadata_fields=[],
  tested_dirty_inputs_outside_audit=outside,passed=not outside,
  projected_porting_areas=projected_areas,projected_porting_sha256=hashlib.sha256(projected_porting.encode()).hexdigest(),
  blocker='Existing unrelated capture scripts are source-bound gate inputs and remain outside the authorized release scope; the release guard must continue rejecting them.' if outside else None),
 gates=dict(full_pre_ci=dict(passed=True,checks=len(j['checks']),path=str(gate.relative_to(R)),sha256=sha(gate),log='artifacts/b5q-review28-local/pre-ci-final.log'),
            focused=dict(checks=len(f['checks']),path=str(focused.relative_to(R)),sha256=sha(focused)),
            DP=dict(groups=26,receipt=str(dp.relative_to(R)),sha256=sha(dp)),
            target=dict(slots=483,receipt=str(target.relative_to(R)),sha256=sha(target)),
            XNU_patches=dict(passed=True,count=147,receipt=str(xnu.relative_to(R)),sha256=sha(xnu)),
            current_source_gate=dict(passed=True,checks=len(sg['checks']),receipt=str(scope_gate.relative_to(R)),sha256=sha(scope_gate)),
            Mesa_prefix=dict(passed=True,checks=len(mp['checks']),receipt=str(prefix.relative_to(R)),sha256=sha(prefix)),
            memory=dict(passed=True,checks=len(mm['checks']),receipt=str(memory.relative_to(R)),sha256=sha(memory))),
 minimum_future_rebuild=['NativeLegacyDisplay.o','B5qDpDisplay.o','B5qDpLink.o (AuxPins template)',
  'B5qUfs.o','QcaBTType0.dylib (B5qBtRootKeys.c)',
  'Mesa/Turnip complete patch identity validation and incremental libvulkan_freedreno build/link as required by qualified inputs',
  'Recompute Metal component identity; rebuild/reseal NativeAdrenoMetal owner addon and its trust records',
  'kernel relink and payload'],
 reusable=['Unchanged XNU core','Adreno740 archive','Source-qualified Mesa/Ninja object and Rust/Cargo caches; no unconditional old Vulkan library or Metal addon reuse','UEFI/boot firmware','qualified Data seed'],
 cache_followup_plan='Bind .ll AIR shaders, runtime/bridge builder inputs and Mesa pin/patch identity into board addon reuse identity before claiming complete cache coverage; no workflow change in this review.',
 GPU_followup_plan='OPT-A1: optional hook ABI + fence-retired BO trim only; OPT-C: exact source-qualified FDL height delta with modifier/compression/layout tests. Both require separate scope and physical performance validation.',
 scope_limits=['No device evidence validates a three-frame stall on this b5q; original ABI/source defects are confirmed, physical C2 correction remains pending.',
  'Do not write VBL pair0x108/0x110 merely to synthesize a presentation timestamp; confirmed per-swap completion is used.',
  'The five explicitly named Review27 diagnostic-patch packaging fixes are now adopted in the Review28 source scope.',
  'Local checks do not claim a full ARM Mesa library build; retained caches must pass current input identity before reuse.'],
 commit_performed=False,push_performed=False,CI_triggered=False,ESP_created=False,phone_accessed=False)
p=R/'UniXNU-b5q/reports/review28-source-audit.json';save(p,report)
records=[];diff=[]
for n in SOURCES:
 path=R/n
 if n=='UniXNU-b5q/porting.toml':before=(W/'porting-before.toml').read_bytes()
 else:
  old=subprocess.run(['git','show',BASE+':'+n],cwd=R,capture_output=True)
  before=old.stdout if old.returncode==0 else b''
 # Include the five adopted carry-ins; retain other unrelated historical work.
 delta=''.join(difflib.unified_diff(before.decode().splitlines(True),path.read_text().splitlines(True),fromfile='a/'+n,tofile='b/'+n))
 records.append(dict(path=n,bytes=path.stat().st_size,sha256=sha(path)))
 diff.append(delta)
records.append(dict(path=str(p.relative_to(R)),bytes=p.stat().st_size,sha256=sha(p)))
diff.append(''.join(difflib.unified_diff([],p.read_text().splitlines(True),fromfile='/dev/null',tofile='b/'+str(p.relative_to(R)))))
save(W/'changed-files.json',dict(base_commit=BASE,files=records))
(W/'incremental.diff').write_text(''.join(diff))
save(W/'gates.json',dict(passed=True,hardware_verified=False,checks=aggregate_checks,receipts=report['gates'],
 source_sha256={n:sha(R/n) for n in SOURCES if n!='UniXNU-b5q/porting.toml'},
 release_eligible=not outside,release_scope_blockers=outside,
 protected70_unchanged=True,kernel_args_bytes=1023,commit_performed=False,push_performed=False,CI_triggered=False,ESP_created=False,phone_accessed=False))
print('PASS Review28 local-only source closure; no publication or phone access; all hardware claims remain pending')
