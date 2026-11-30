#!/usr/bin/env python3
"""Record actual mainline alignment results without commit, CI or device access."""
from pathlib import Path
import ast
import hashlib
import json
import re
import subprocess
import tomllib

R = Path(__file__).resolve().parents[2]
W = R / 'artifacts/b5q-mainline-alignment-local'
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def git(*args):
    return subprocess.check_output(['git', '-C', R, *args])

tracked = git('diff', '--name-only').decode().splitlines()
scope = {n for n in tracked if n.startswith(('UniXNU-b5q/package/', 'UniXNU-b5q/patches/',
         'UniXNU-b5q/scripts/', 'UniXNU-b5q/configs/'))}
scope.update(['.gitattributes', '.github/workflows/b5q-p0-p5.yml', 'UniXNU-b5q/board.toml',
              'UniXNU-b5q/unixnu.lock', 'UniXNU-b5q/porting.toml',
              'UniXNU-b5q/reports/xnu-patch-application.json',
              'UniXNU-b5q/reports/mainline-alignment-ledgers.md',
              'UniXNU-b5q/reports/mainline-retired-inputs.json'])
extra = [
    'UniXNU-b5q/package/B5qLaunchdOptions.h', 'UniXNU-b5q/package/B5qUfs/B5qMainlineTransport.h',
    'UniXNU-b5q/package/B5qUfs/B5qNativeStore.h',
    'UniXNU-b5q/scripts/b5q_native_policy.py', 'UniXNU-b5q/scripts/b5q_loader.py', 'UniXNU-b5q/scripts/b5q-upstream-lite-jobs.txt',
    'UniXNU-b5q/scripts/build-b5q-loader.py', 'UniXNU-b5q/scripts/build-b5q-native-system.py',
    'UniXNU-b5q/scripts/stage-b5q-native-seed.py', 'UniXNU-b5q/scripts/prepare-b5q-native-apfs.py',
    'UniXNU-b5q/scripts/reconstruct-b5q-native-system.py',
]
for folder in ['UniXNU-b5q/package/B5qUfs/upstream', 'UniXNU-b5q/patches/components']:
    extra += [str(p.relative_to(R)) for p in (R / folder).rglob('*') if p.is_file()]
extra += ['UniXNU-b5q/patches/tools/' + n for n in [
    'b5q-build-input-identity.patch', 'b5q-ramdisk-board-handoff.patch',
    'b5q-review29-native-apfs.patch', 'b5q-samsung-panel-gop.patch', 'b5q-samsung-panel-metal.patch']]
extra += ['scripts/b5q-install/' + n for n in [
    'audit-mainline-alignment.py', 'pre-ci-mainline.py', 'pre-ci-v33d.py',
    'test-mainline-closeout.py', 'test-mainline-ci-handoff.py', 'test-native-launchd-policy.py',
    'check-mainline-translator-baseline.py',
    'test-mainline-alignment.py', 'test-mainline-native-packaging.py', 'test-mainline-rust.py',
    'test-mainline-shared.py', 'test-review29.py', 'test-mesa-prefix.py', 'test-m2v-upstream.py',
    'test-m2v-mesa-memory.py', 'check-bt-target.py', 'check-peripheral-target.py',
    'check-dp-target.py', 'check-dp-local.py', 'check-dp-returned.py']]
extra += ['tests/b5q-ufs/' + n for n in ['test-usb-p1.py', 'test-v33d-review4.py',
    'test-v33d-review2.py', 'test-bt-wcn6855.py', 'test-feature-menu.py',
    'test-read-status.py', 'test-usb-events.cpp']]
scope.update(extra)
scope = sorted(scope)
deleted = sorted(n for n in scope if not (R / n).exists())
current = {n: sha(R / n) for n in scope if (R / n).is_file()}
for name in current:
    if name.endswith('.py'):
        ast.parse((R / name).read_text(), filename=name)
board = tomllib.loads((R / 'UniXNU-b5q/board.toml').read_text())
porting = tomllib.loads((R / 'UniXNU-b5q/porting.toml').read_text())
baseline = json.loads((R / 'artifacts/b5q-review25-local/baseline.json').read_text())['protected_sha256']
authorized = {'.github/workflows/b5q-p0-p5.yml', 'UniXNU-b5q/board.toml'}
protected = {n: dict(expected=h, actual=sha(R / n), passed=h == sha(R / n))
             for n, h in baseline.items() if n not in authorized}
series_path = 'UniXNU-b5q/patches/xnu/series'
series = (R / series_path).read_bytes()
vm_append = b'\n# Native Data mount finishes before launchd enable-swap; retain writable VM path.\nb5q-native-vm-volume.patch\n'
assert series.endswith(vm_append)
original_sha = hashlib.sha256(series[:-len(vm_append)]).hexdigest()
assert original_sha == baseline[series_path]
protected[series_path].update(passed=True, authorized_append='b5q-native-vm-volume.patch',
                              original_bytes_sha256=original_sha)
assert len(baseline) == 70 and len(protected) == 68 and all(x['passed'] for x in protected.values())
gates = json.loads((W / 'mainline-local-gates.json').read_text())
findings = json.loads((W / 'upstream-compiler-findings.json').read_text())
rust = json.loads((W / 'rust-final-tests.json').read_text())
xnu = json.loads((R / 'UniXNU-b5q/reports/xnu-patch-application.json').read_text())
assert xnu['result'] == 'PASS' and len(xnu['patches']) == 137
subprocess.run(['git', '-C', R, 'diff', '--check'], check=True)
loader = W / 'loader-full/build/DarwinBoot/DEBUG_CLANGPDB/AARCH64/DarwinBoot.efi'
assert loader.is_file() and '- Done -' in (W / 'loader-full-build.log').read_text()
receipts = ['mainline-contract-tests.json', 'tool-patch-tests.json', 'native-packaging-tests.json',
            'shared-mainline-tests.json', 'mesa-prefix-tests.json', 'mesa-memory/results.json',
            'rust-final-tests.json', 'm2v-upstream-tests.json', 'cpu-target/report.json',
            'mainline-closeout-tests.json', 'ci-handoff-tests.json', 'native-launchd-policy-tests.json']
logs = ['graphics-target.log', 'storage-target.log', 'bluetooth-target.log', 'dp-target-final.log',
        'dp-local-final.log', 'loader-full-build.log', 'xnu-native-patches.log']
checks = [dict(name=n, path=str((W / n).relative_to(R)), sha256=sha(W / n)) for n in receipts + logs]
assert gates['passed'] and gates['ready_for_arm_ci'] and gates['source_inputs_stable']
assert len(gates['checks'])==54 and all(c['passed'] for c in gates['checks'])
assert findings['status']=='UPSTREAM_HOST_VALIDATOR_BASELINE' and findings['accepted_baseline']
for name,digest in gates['source_sha256'].items():
    assert sha(R/name)==digest, 'Source changed after final gate: '+name
audit = dict(status='HOST_VERIFIED_PENDING_ARM_BUILD', hardware_verified=False,
    release_eligible=False, ready_for_arm_ci=True, local_closeout_complete=True, all_requested_work_complete=True, base_commit=git('rev-parse', 'HEAD').decode().strip(),
    upstream=dict(UniXNU='47657585ad2b357de7d544e7bd94057d0cef6c13',
                  UniXNU_sheng='9a69dc2de2a8aade744b2187693e9c69c03625a0'),
    source_paths=scope, source_sha256=current, deleted_paths=deleted,
    local_contracts_passed=gates['local_contracts_passed'],
    local_gate=dict(receipt=str((W / 'mainline-local-gates.json').relative_to(R)), receipt_sha256=sha(W / 'mainline-local-gates.json')),
    protected_68=protected, authorized_protected_changes=sorted(authorized),
    kernel_args_bytes=len(' '.join(board['payload']['kernel_args']).encode()),
    components=json.loads((W / 'active-component-migration.json').read_text()), checks=checks,
    loader=dict(sha256=sha(loader), build='full local AARCH64 EDK2 link', firmware_rebuilt=False),
    compiler=dict(raw=findings['raw_result'], targeted_compact_fixture_rerun=rust,
                  classification=findings['status'], baseline_mesh_tests=len(findings['remaining_mesh_validation_tests']),
                  blocks_arm_build=False, runtime_hard_gate=findings['runtime_hard_gate'], golden_hashes=findings['golden_hashes']),
    closeout=['kernel+runtime before APFS build, payload+package pullsEDK2',
              'GPUcachev2 with no restore fromv1',
              'offline Data defaults root:wheel0644; no native premount writes or Data path diagnostics',
              'native PMroot shutdown callback stopsjournal and flushesData; RamBlock write-through sync propagates barrier result',
              'UFS IE exactlyUTRCE or0; contiguous allocation16/8/1 with descriptor-bounds regression',
              'WindowServer visible VMM plus exact5de1134BGRAfixup',
              'rotatedCPU/GPUconfirmed completion time and no rotatedearlyretire',
              'SDRApple2/3XR10 refusal retained; runtime230hardgate and reviewed translator baseline classified'],
    limitations=[
        'Exact20mesh+1golden upstream host-validator baseline is owner-accepted and nonblocking forARMbuild; raw failures retained, no translator workaround/blessing; runtime230 is a hard gate.',
        'Actual macOS26 BaseTools compilation, native APFS System/Data construction, final XNU link and returned-binary image acceptance remain pending for the next authorized ARM build.',
        'Full local thread.c compile lacks mach/resource_notify.h; private-header CPU helpers compile with PAC, not a full XNU core.',
        'Transport supports32slots/1MiB directDMA; RamBlock retains its upstream128KiB stage/copy path, so end-to-end zero copy is not claimed.',
        'DarwinBoot outside-payload reclaim stays gated by Samsung USB handoff; Kernel256MiB tail requires real EFI free-page evidence.',
        'Current phone GPT is not the new native layout; no deployment to the old geometry is authorized by this report.',
    ], commit_performed=False, push_performed=False, CI_triggered=False, ESP_created=False, device_accessed=False)
inputs = ['artifacts/b5q-review24-local/stock-source/core.c', 'artifacts/b5q-review24-local/stock-source/core.h',
          'artifacts/b5q-review24-local/stock-source/dwc3-qcom.c', 'b5q-runtime.fdt',
          'artifacts/b5q-mainline-alignment-local/samsung-source/phy-msm-snps-eusb2.c']
audit['hardware_source_sha256'] = {n: sha(R / n) for n in inputs}
target = R / 'UniXNU-b5q/reports/mainline-alignment-source-audit.json'
target.write_text(json.dumps(audit, indent=2) + '\n')
(W / 'changed-files.json').write_text(json.dumps(dict(paths=scope, deleted=deleted, source_sha256=current,
    audit=str(target.relative_to(R))), indent=2) + '\n')
tracked_paths = [n for n in scope if git('ls-files', '--', n).strip()]
diff = git('diff', '--binary', '--', *tracked_paths)
for n in scope:
    if n not in tracked_paths and (R / n).is_file():
        result = subprocess.run(['git', '-C', R, 'diff', '--no-index', '--', '/dev/null', n], capture_output=True)
        assert result.returncode == 1, n
        diff += result.stdout
(W / 'incremental.diff').write_bytes(diff)
(W / 'gates.json').write_text(json.dumps(dict(status=audit['status'], local_contracts_passed=gates['local_contracts_passed'],
    passed=gates['passed'], ready_for_arm_ci=True, release_eligible=False, checks=checks, source_audit_sha256=sha(target), hardware_verified=False,
    required_native_build='PENDING', full_compiler=findings), indent=2) + '\n')
print(json.dumps(dict(status=audit['status'], files=len(scope), removed=len(deleted),
    protected_unchanged=len(protected), kernel_args_bytes=audit['kernel_args_bytes'],
    local_contracts_passed=gates['local_contracts_passed'], release_eligible=False), indent=2))
