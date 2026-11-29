#!/usr/bin/env python3
"""Record exact Review26 scope/results without Git writes, CI or device access."""
from pathlib import Path
import difflib,hashlib,json,os,subprocess,tomllib

R=Path(__file__).resolve().parents[2]
W=R/'artifacts/b5q-review26-local'
P=R/'UniXNU-b5q'
SOURCES=[
 'UniXNU-b5q/package/'+n for n in [
  'B5qBacklight.cpp','B5qBacklightMode.m','B5qBtRootKeys.c','B5qBtRootKeys.h','B5qBtBond.m',
  'B5qDpPdic.h','B5qDpPhy.h','B5qDpSession.h','B5qUsbBoard.cpp','B5qLaunchdPolicy.c','b5q-launchd-lite.json']
]+[
 'UniXNU-b5q/patches/tools/b5q-review26-turnip-diagnostics.patch',
 'UniXNU-b5q/patches/tools/b5q-review26-gop-profile.patch',
 'UniXNU-b5q/patches/tools/b5q-review26-icon-diagnostics.patch',
 'UniXNU-b5q/patches/tools/b5q-upstream-m2v-sync.patch',
 'UniXNU-b5q/patches/tools/b5q-m2v-upstream-mesa-sysctl.patch',
 'UniXNU-b5q/reports/m2v-upstream-inputs.json',
 'UniXNU-b5q/patches/xnu/b5q-media-runtime.patch',
 'UniXNU-b5q/porting.toml','UniXNU-b5q/reports/xnu-patch-application.json',
]+['UniXNU-b5q/scripts/'+n for n in [
 'b5q_bt_persistence.py','b5q_display.py','b5q_m2v.py','b5q_brightness.py','b5q_review26_binary.py','b5q_srgb_profile.py',
 'make-review26-turnip-patch.py','build-b5q-bluetooth-userspace.py','build-b5q-media-runtime.py',
]]+['scripts/b5q-install/'+n for n in [
 'check-v33b-static.py','pre-ci-v33d.py','test-review15.py','test-review16.py','test-review17.py','test-review20.py','test-review21.py','test-review22.py',
 'test-review24.py','test-review25.py','test-review26.py','test-review26-colour.py','audit-review26.py',
 'test-review23.py','test-m2v-upstream.py','test-m2v-mesa-memory.py','audit-m2v-upstream.py',
]]+['tests/b5q-ufs/'+n for n in ['test-dp-port.py','test-dp-session.py','review26-bt-bonds.c']]+['scripts/b5q-release.py']

def sha(path):
 with Path(path).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def save(path,value):
 path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value,indent=2)+'\n')
def git(*args):return subprocess.check_output(['git','-C',str(R),*args])

baseline=json.loads((W/'baseline.json').read_text())
protected=json.loads((R/'artifacts/b5q-review25-local/baseline.json').read_text())['protected_sha256']
head=git('rev-parse','HEAD').decode().strip()
if head!=baseline['head']:
 # Owner separately authorized only the native APFS environment preparation.
 # The product Review26 remains uncommitted. Do not silently rebase its scope.
 subprocess.run(['git','merge-base','--is-ancestor',baseline['head'],head],cwd=R,check=True)
 preparatory=set(git('diff','--name-only',baseline['head'],head).decode().splitlines())
 assert preparatory=={'.github/workflows/b5q-apfs-native.yml','scripts/b5q-apfs-native.py','UniXNU-b5q/porting.toml'},preparatory
assert git('branch','--show-current').decode().strip()=='main'
assert len(protected)==70 and all(sha(R/n)==h for n,h in protected.items())
args_bytes=len(' '.join(tomllib.loads((P/'board.toml').read_text())['payload']['kernel_args']).encode())
assert args_bytes==1023
subprocess.run(['git','-C',str(R),'diff','--check'],check=True)
records=[];diff=[]
for name in sorted(SOURCES):
 path=R/name;tracked=subprocess.run(['git','-C',str(R),'ls-files','--error-unmatch','--',name],capture_output=True).returncode==0
 if tracked:
  before=git('show','HEAD:'+name);patch=git('diff','HEAD','--',name)
 else:
  before=b''
  p=subprocess.run(['git','diff','--no-index','--','/dev/null',name],cwd=R,capture_output=True)
  if p.returncode!=1:raise ValueError('Cannot record new source diff: '+name)
  patch=p.stdout
 if name=='UniXNU-b5q/porting.toml':
  # This file had unrelated uncommitted history before Review26. Its review
  # diff must describe only our additive area, preserving that older work.
  before=(W/'porting-before.toml').read_bytes()
  patch=''.join(difflib.unified_diff(before.decode().splitlines(True),path.read_text().splitlines(True),fromfile='a/'+name,tofile='b/'+name)).encode()
 if not patch:raise ValueError('Unchanged path in Review26 scope: '+name)
 records.append(dict(path=name,sha256=sha(path),before_sha256=hashlib.sha256(before).hexdigest()if tracked else None,bytes=path.stat().st_size,new=not tracked))
 diff.append(patch)
(W/'incremental.diff').write_bytes(b''.join(diff))
save(W/'changed-files.json',dict(review='review26',base_commit=baseline['head'],files=records))

gate=Path(os.environ.get('B5Q_GATE_WORK',W/'gates'))/'v33d-local-gates.json'
receipt=json.loads(gate.read_text())if gate.exists()else dict(passed=False,checks=[])
xnu=json.loads((P/'reports/xnu-patch-application.json').read_text())
patch=next(p for p in xnu['patches']if p['name']=='b5q-media-runtime.patch')
patch_current=patch['sha256']==sha(P/'patches/xnu/b5q-media-runtime.patch')
required={'m2v-upstream','m2v-darwin-memory','unified-apfs-layout'}
local_passed=(receipt.get('passed',False)and required<={c['name']for c in receipt['checks']}
 and xnu['result']=='PASS'and len(xnu['patches'])==147 and patch_current)
focused=W/'focused-binary-proof.json'
evidence=json.loads(focused.read_text())if focused.exists()else {}
extended=W/'extended-binary-proof.json'
if extended.is_file():evidence['extended']=json.loads(extended.read_text())
inputs=[R/n for n in [
 'logs/b5q-ssh-review25/REPORT.zh-CN.md','UniXNU-b5q/reports/review25-live-log-audit.json',
 'logs/b5q-ssh-review25/06-metal-refusals.txt','logs/b5q-ssh-review25/14-graphics-stderr-and-display.txt',
 'logs/b5q-ssh-review25/15-iconservices-stacks.txt','logs/b5q-ssh-review25/20-BT-persistence-startup.txt',
 'logs/b5q-ssh-review25/23-brightness-control-registration.txt',
 'logs/b5q-ssh-review25/12-installer-volume-check.txt','logs/b5q-ssh-review25/13-installer-Distribution.xml',
 'logs/b5q-ssh-review25/16-apfs-volume-groups.txt',
 'artifacts/b5q-review25-local/source-audit/mesa/os_misc.c',
 'artifacts/b5q-review25-local/source-audit/mesa/os_misc.h',
 'artifacts/b5q-review26-local/tu_device-review25.cc','artifacts/b5q-review26-local/tu_knl_darwin-review25.cc',
 'artifacts/b5q-review26-local/corebrightnessd.arm64e',
 'artifacts/b5q-review24-local/bluetoothd.arm64e',
 'artifacts/b5q-review26-local/original/System/Applications/Photos.app/Contents/Info.plist',
 'artifacts/b5q-review26-local/original/usr/libexec/ReportMemoryException',
 'artifacts/b5q-review26-local/original/System/Library/LaunchDaemons/com.apple.ReportMemoryException.plist',
 'artifacts/b5q-review26-local/original/System/Library/ColorSync/Profiles/sRGB Profile.icc',
 'artifacts/b5q-p4-work/samsung-source/full/qcom/opensource/display-drivers/msm/dp/dp_pll_4nm.c',
 'artifacts/b5q-p4-work/samsung-source/full/qcom/opensource/display-drivers/msm/dp/dp_catalog_v420.c',
]]
tasks={
 '1_WebKit_OOM':dict(source_work_complete=True,hardware_verified=False,
  findings=['Native host import charge/free is symmetric;100000 production-helper iterations do not leak heap accounting.',
   'Baseline HAVE_SYSCONF branch returns false for nonpositive replies, giving heap0. Upstream0251c95 Darwin sysctl/PAGE_SIZE selection and zeroheap fallback now integrated; host/arm64e checks PASS, actual sandbox replies still UNKNOWN.',
   'Post-charge BO reads and lazy double-finish are confirmed error-path defects and fixed; ASan/UBSan executes actual patched blocks.',
   'Unified os_log_error covers heap-precheck/heap-charge/VA/BoMap/BoAlloc/retired-reap failures; first16 and every1024, independent of fd2.',
   'Saved Review25 logs cannot identify the exact tiny-import OOM branch; this release cannot claim browser rendering fixed.']),
 '2_DP':dict(source_work_complete=True,hardware_verified=False,
  findings=['Samsung4nm-v1.1 AUX power/PLL values were already correct. DP_PHY_MODE orientation now precedes first DPCD.',
   'Original GPIO180/183 selector/invert/enable and QMP4lane TYPEC/reset ownership remain unchanged.',
   'Identity-only timeout disables/re-arms mailbox after1s, maximum3 attempts; other errors remain fail-closed.',
   'No DPCD/EDID/training or second-insertion hardware PASS claimed.']),
 '3_brightness':dict(source_work_complete=True,hardware_verified=False,
  findings=['257 normal Samsung brightness levels tested with real publication code; BrightnessMilliNits added,16.16 request ABI unchanged.',
   'Original CoreBrightness0x1be7b7ca0 selects virtual3/physical1; initBLControl ABI B24@0:8q16.',
   'Daemon-only adapter3->1; original text after offset2912 unchanged. Original identifier/entitlements preserved, strict signing and category1 exact-CDHash trust in build.',
   'MobileGestalt/vmm-present/AMFI decisions unchanged; slider requires physical verification.']),
 '4_Installer':dict(source_work_complete=False,hardware_verified=False,status='NOT_IMPLEMENTED',
  findings=['Original rootVolumeOnly first gate tested with Unicorn; this is NOT complete target acceptance.',
   'Subsequent isROSVSystemVolume/filesystemIsLocked/policy/space paths are retained in original binary evidence.',
   'Current / is sealed readonly SystemCryptex on an independent container; Data has no real APFS volume group with it.',
   'No complete regular System+Data root/VFS solution or validated migration/rollback has been implemented. No .pkg/Installer/statfs/role spoof or signature bypass exists.']),
 '5_Photos_icons_CPU':dict(source_work_complete=False,hardware_verified=False,status='STANDARD_ICC_AND_ICON_DIAGNOSTICS_IMPLEMENTED_PHOTOS_ROOT_CAUSE_NOT_PROVEN',
  findings=['Original Tungsten0x227e48af0 asks NSScreen canRepresentDisplayGamut2; original AppKit0x18b3b3080 checks its actual colorSpace.isWideGamut.',
   'NSScreen profile comes from CGColorSpace at source+0x80 and is stored at screen-state+0x120; existing sRGB EDID is not proof of the selected runtime ColorSync profile.',
   'Original IODisplayCreateInfoDictionary merges IODisplayAttributes; ColorSync consumes DisplayCSProfile CFData. Builtin-only deterministic ICCv2 sRGB now supplied through that standard key; external DP untouched.',
   'Real lcms parser and4096-colour transform pass. Original AppKit default working-profile retention, ColorSync constructor-input branch and Tungsten80vs554 selection execute in Unicorn. This does not establish the runtime selected ICC or exact Review25 wide-gamut origin.',
   'Original Photos Info.plist contains no working-colour-space override. Nondefault app config and runtime profile remain unobserved; no app-specific forced format or swallowed exception.',
   'Saved iconservices stack workers wait in condition waits; earlier CPU percentage alone does not identify a hot stack.',
   'Original RenderBox queries families sequentially starting1001 and stops on firstunsupported family. No direct IconRendering/CoreUI Apple2/3 call found by exact selector-stub scan; independent capability answers remain unchanged.',
   'Board Metal frontend now reports bounded icon process problems, uncached capability answers and base limits in unifiedlog, first16/every1024. Native creation/return/error behavior unchanged; full arm64e frontend and Rust checks pass.',
   'Saved kernel401.653013: pid1007 Safari.SandboxBroker crosses20MB ActiveSoft limit, emitsEXC_RESOURCE/corpse notification. ReportMemoryException pid1033 subsequentlyburns667permille. Originaldaemon/libMemoryResourceException constructs resourceExceptionFromTask and generatesVMU exact-scanning memgraph; specific hot-PC and secondpid1496 trigger UNKNOWN.']),
 '6_BT_bonds':dict(source_work_complete=True,hardware_verified=False,
  findings=['Original native v5 CBNVRAMDevice serializer includes LTK/localLTK/IRK; exact5 native method ABIs checked from SHA-qualified original image.',
   'Type0 redirects missing NVRAM backend to opaque native-v5 root:wheel0600 file,CRC,atomic rename/fsync,tombstone and safe corrupt/unsafe-path refusal.',
   'Existing root-key file format/transport/power unchanged. Newly successful pairing must persist; previously discarded keys cannot be recovered.',
   'Restart/corruption/partial-write/rename-fault/permissions/symlink tests underASan/UBSan andarm64ePAC/link pass; physical two-boot reconnect not tested.',
   'Separate Keychain error150 is not established as fixed by the NVRAM backend.']),
 '7_Spotlight':dict(source_work_complete=True,hardware_verified=False,
  findings=['Only measured5 metadata index jobs and existing watchdogd disabled; all other service groups remain enabled.',
   'Issued58/25 migration seed matching retained; seed not rebuilt.'])
}
blockers=['Installer regular target-volume implementation and complete native acceptance remain incomplete. Separately authorized ARM native APFS fixture46233416527 passed genuine System/Data role-group and read-only/Data-write checks. Boot/root-auth migration to the merged layout with10GiB tail reserve remains unimplemented/unvalidated; no statfs/APFS role spoof is permitted.',
          'Photos explicit builtin sRGB profile is host-tested, but the actual Review25 runtime ICC/working-profile origin and resulting Photos behavior remain unproven. No false full-root-fix claim.']
gates=dict(review='review26',passed=local_passed,scope='Implemented source changes only',
 all_requested_work_complete=False,release_eligible=False,hardware_verified=False,
 full_pre_ci=dict(path=str(gate.relative_to(R)),passed=receipt.get('passed',False),checks=len(receipt['checks']),sha256=sha(gate)if gate.exists()else None),
 xnu_patches=dict(passed=xnu['result']=='PASS'and patch_current,count=len(xnu['patches']),current_patch_hash=patch_current),
 protected70_unchanged=True,kernel_args_bytes=args_bytes,acceptance_blockers=blockers,
 checks=receipt['checks'])
save(W/'gates.json',gates)
audit=dict(review='review26',base_commit=baseline['head'],branch='main',
 preparation_commit=head if head!=baseline['head']else None,
 status='HOST_VERIFIED_PENDING_HARDWARE'if local_passed else'LOCAL_CHECKS_PENDING',
 status_scope='Implemented changes only. Original seven-item request is INCOMPLETE.',
 all_requested_work_complete=False,release_eligible=False,hardware_verified=False,
 protected_count=70,protected_sha256=protected,kernel_args_bytes=args_bytes,
 tasks=tasks,acceptance_blockers=blockers,
 source_paths=sorted(SOURCES),source_sha256={n:sha(R/n)for n in sorted(SOURCES)},
 input_sha256={str(p.relative_to(R)):sha(p)for p in inputs if p.is_file()},
 binary_evidence=evidence,
 local_gate=dict(receipt=str((W/'gates.json').relative_to(R)),receipt_sha256=sha(W/'gates.json')),
 minimal_later_CI_rebuild=[
  'XNUcore REQUIRED: existing b5q-media-runtime.patch adds read-only /usr/libexec addon union.',
  'Mesa/Turnip os_misc.c+tu_device.cc+tu_knl_darwin.cc REQUIRED; unchanged other Mesa objects reuse matching cache.',
  'B5qBacklight.o,B5qDpLink.o (Session/Phy inline),QcomDwc3.o/B5qUsbBoard.o,B5qLaunchdPolicy.o,NativeLegacyDisplay.o (builtin ICC).',
  'Bluetooth userspace/QcaBTType0.dylib with Foundation bond adapter; signed corebrightnessd+B5qBL.dylib.',
  'Metal frontend/plugin/ShaderCache plus Rust bridge/translator/runtime REQUIRED for upstreama4f768f and14runtime patches; compact descriptor layout uses cache semantics2303. Complete source identity includes Turnip patch; repack addon and reuse only matching Rust/Cargo/Mesa progress.',
  'Normal signed runtime/payload/trust metadata; exact verified firmware64MiB and issuedData seed reused.'
 ],
 artifacts={n:str((W/n).relative_to(R))for n in ['changed-files.json','incremental.diff','gates.json']},
 commit_performed=False,push_performed=False,CI_triggered=False,ESP_created=False,phone_accessed=False)
save(P/'reports/review26-source-audit.json',audit)
report_name='UniXNU-b5q/reports/review26-source-audit.json'
report_path=R/report_name
records.append(dict(path=report_name,sha256=sha(report_path),before_sha256=None,bytes=report_path.stat().st_size,new=True))
patch=subprocess.run(['git','diff','--no-index','--','/dev/null',report_name],cwd=R,capture_output=True)
if patch.returncode!=1:raise ValueError('Cannot record new audit report')
save(W/'changed-files.json',dict(review='review26',base_commit=baseline['head'],files=records,
 notes=['porting.toml diff is against the preserved pre-Review26 working file; unrelated prior records excluded.']))
(W/'incremental.diff').write_bytes(b''.join(diff)+patch.stdout)
print('Recorded',len(records),'Review26 paths; local_passed=',local_passed,'seven_item_complete=False release_eligible=False')
