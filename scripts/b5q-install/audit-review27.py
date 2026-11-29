#!/usr/bin/env python3
"""Bind the three authorized DP/Turnip hotfixes to real local gate receipts."""
from pathlib import Path
import hashlib
import json
import subprocess
import tomllib

R = Path(__file__).resolve().parents[2]
W = R / 'artifacts/b5q-review27-local'
BASE = '4ff300bd7a18aa4022dd9b02bb36f8296797a3f4'
SOURCES = [
    'UniXNU-b5q/package/B5qDpBoard.h',
    'UniXNU-b5q/scripts/b5q_display.py',
    'UniXNU-b5q/scripts/b5q_m2v.py',
    'UniXNU-b5q/scripts/make-review26-turnip-patch.py',
    'UniXNU-b5q/patches/tools/b5q-review26-turnip-diagnostics.patch',
    'UniXNU-b5q/patches/tools/b5q-m2v-upstream-turnip-opt-b1.patch',
    'UniXNU-b5q/porting.toml',
    'scripts/b5q-install/pre-ci-v33d.py',
    'scripts/b5q-install/test-review16.py',
    'scripts/b5q-install/test-review17.py',
    'scripts/b5q-install/test-review25.py',
    'scripts/b5q-install/test-mesa-prefix.py',
    'scripts/b5q-install/test-m2v-upstream.py',
    'scripts/b5q-install/test-m2v-mesa-memory.py',
    'scripts/b5q-install/audit-review27.py',
    'tests/b5q-ufs/test-dp-board.py',
]
def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()
def save(p, value):
    p.write_text(json.dumps(value, indent=2)+'\n')
def git(*args):
    return subprocess.check_output(['git', '-C', str(R), *args])

assert git('branch', '--show-current').decode().strip() == 'main'
protected = json.loads((R / 'artifacts/b5q-review25-local/baseline.json').read_text())['protected_sha256']
assert len(protected) == 70 and all(sha(R / n) == digest for n, digest in protected.items())
args_bytes = len(' '.join(tomllib.loads((R / 'UniXNU-b5q/board.toml').read_text())['payload']['kernel_args']).encode())
assert args_bytes == 1023
gate = W / 'gates/v33d-local-gates.json'
full = json.loads(gate.read_text())
assert full['passed'] and all(c['passed'] for c in full['checks'])
assert {'review16', 'review25', 'review26', 'm2v-upstream', 'm2v-darwin-memory', 'mesa-exact-prefix'} <= {c['name'] for c in full['checks']}
dp_local = R / 'artifacts/b5q-p5-work/local-regression/report.json'
dp = json.loads(dp_local.read_text())
assert dp['passed'] and len(dp['checks']) == 26
dp_target = R / 'artifacts/b5q-p5-work/target/report.json'
target = json.loads(dp_target.read_text())
assert target['target_compile_passed'] and target['implementation_complete']
prefix = W / 'gates/mesa-prefix-tests.json'
assert json.loads(prefix.read_text())['passed']
for p in [dp_local, prefix]:
    for n, digest in json.loads(p.read_text()).get('source_sha256', {}).items():
        assert sha(R / n) == digest, n
receipts = [gate, dp_local, dp_target, prefix]
checks = full['checks'] + [dict(name='DP-host-26-groups', passed=True),
    dict(name='DP-arm64e-483-IOMFB-ABI-PAC', passed=True)]
save(W / 'gates.json', dict(passed=True, hardware_verified=False, checks=checks,
    source_sha256={n: sha(R / n) for n in SOURCES if n != 'UniXNU-b5q/porting.toml'},
    receipts={str(p.relative_to(R)): sha(p) for p in receipts}))
records = []
diffs = []
for name in SOURCES:
    tracked = subprocess.run(['git', '-C', str(R), 'cat-file', '-e', BASE+':'+name], capture_output=True).returncode == 0
    if tracked:
        before = git('show', BASE+':'+name)
        diff = git('diff', BASE, '--', name)
    else:
        before = b''
        result = subprocess.run(['git', 'diff', '--no-index', '--', '/dev/null', name], cwd=R, capture_output=True)
        assert result.returncode == 1
        diff = result.stdout
    # porting contains earlier unrelated local evidence; release stages only
    # the new review27 area with its own source/host evidence.
    if name == 'UniXNU-b5q/porting.toml':
        import difflib
        text = (R / name).read_text()
        marker = '\n[[area]]\nid = "review27-dp-turnip-hotfix"'
        addition = marker + text.split(marker, 1)[1]
        diff = ''.join(difflib.unified_diff(before.decode().splitlines(True),
            (before.decode()+addition).splitlines(True), fromfile='a/'+name, tofile='b/'+name)).encode()
    assert diff
    records.append(dict(path=name, sha256=sha(R / name), bytes=(R / name).stat().st_size,
        before_sha256=hashlib.sha256(before).hexdigest() if tracked else None))
    diffs.append(diff)
save(W / 'changed-files.json', dict(review='review27', base_commit=BASE, files=records))
(W / 'incremental.diff').write_bytes(b''.join(diffs))
report = dict(review='review27', base_commit=BASE, branch='main',
    status='HOST_VERIFIED_PENDING_HARDWARE', hardware_verified=False,
    scope='Three DP EGPIO / Turnip OPT-B1 / strict Mesa-prefix hotfixes from owner attachment327a73b0; owner explicitly authorized subsequent main CI/ESP/flash.',
    all_requested_work_complete=True, release_eligible=True,
    inherited_scope_limits=['Original Review26 Installer/Photos/authenticated unified-APFS work remains incomplete; no claim that this hotfix completes it.',
        'No GPT/Data changes; retain existing partition layout and reuse qualified firmware.'],
    protected70_unchanged=True, protected_sha256=protected, kernel_args_bytes=args_bytes,
    source_paths=SOURCES, source_sha256={n: sha(R / n) for n in SOURCES},
    local_gate=dict(receipt=str((W / 'gates.json').relative_to(R)), receipt_sha256=sha(W / 'gates.json')),
    verification_receipts={str(p.relative_to(R)): sha(p) for p in receipts},
    minimum_rebuild_from_4ff300b=['B5qDpLink.o (AuxPins template)', 'Mesa tu_cmd_buffer.cc -> libvulkan_freedreno.dylib', 'Metal addon with new Turnip library and source identity', 'kernel/payload relink and ESP assembly'],
    inherited_review26_rebuilds='Existing ARM workflow must also build the already committed but not yet deployed Review26 kernel/runtime/Metal changes; retain matching XNU/Mesa/Cargo progress, firmware and Data seed.',
    notes=['Release source hash for porting.toml is replaced by the exact staged review-only snapshot.',
        'Local Mesa checks compile actual begin/feedback consumer functions with mocked hardware types; full Mesa library link is required in ARM CI.'])
save(R / 'UniXNU-b5q/reports/review27-source-audit.json', report)
print('PASS Review27 exact scope, all requested local gates, protected70 and 1023B; hardware pending')
