#!/usr/bin/env python3
"""Record source-bound local m2v qualification; never publish or access hardware."""
from pathlib import Path
import difflib
import hashlib
import json
import os
import re
import subprocess
import tomllib

R = Path(__file__).resolve().parents[2]
W = R / 'artifacts/b5q-m2v-upstream-local'
G = Path(os.environ.get('B5Q_GATE_WORK', W / 'gates'))
NAMES = [
    'UniXNU-b5q/scripts/b5q_display.py', 'UniXNU-b5q/scripts/b5q_m2v.py',
    'UniXNU-b5q/patches/tools/b5q-upstream-m2v-sync.patch',
    'UniXNU-b5q/patches/tools/b5q-m2v-upstream-mesa-sysctl.patch',
    'UniXNU-b5q/reports/m2v-upstream-inputs.json', 'UniXNU-b5q/porting.toml',
    'scripts/b5q-install/test-m2v-upstream.py', 'scripts/b5q-install/test-m2v-mesa-memory.py',
    'scripts/b5q-install/audit-m2v-upstream.py', 'scripts/b5q-install/pre-ci-v33d.py',
    'scripts/b5q-install/audit-review26.py',
    *['scripts/b5q-install/test-review' + str(n) + '.py' for n in [21, 22, 23, 24, 25]],
]
def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p, value):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value, indent=2) + '\n')
def git(*args):
    return subprocess.check_output(['git', '-C', R, *args])

protected = json.loads((R / 'artifacts/b5q-review25-local/baseline.json').read_text())['protected_sha256']
assert len(protected) == 70 and all(sha(R / path) == value for path, value in protected.items())
assert len(' '.join(tomllib.loads((R / 'UniXNU-b5q/board.toml').read_text())['payload']['kernel_args']).encode()) == 1023
assert git('branch', '--show-current').decode().strip() == 'main'
subprocess.run(['git', 'diff', '--check'], cwd=R, check=True)
inputs = json.loads((R / 'UniXNU-b5q/reports/m2v-upstream-inputs.json').read_text())
checks = {}
for name in ['m2v-upstream-tests.json', 'review22-tests.json', 'review23-tests.json', 'review24-tests.json', 'v33d-local-gates.json']:
    path = G / name
    assert path.is_file(), path
    value = json.loads(path.read_text())
    assert value['passed'], path
    checks[name] = dict(path=str(path.relative_to(R)), sha256=sha(path), checks=len(value.get('checks', [])))
runtime_log = G / 'GPU-full-runtime-unit-tests.log'
matches = re.findall(r'test result: ok\. (\d+) passed; (\d+) failed; (\d+) ignored;', runtime_log.read_text())
assert matches and all(int(failed) == 0 for passed, failed, ignored in matches)
mesa_path = R / 'sources/b5q-m2v-sync/mesa-memory/results.json'
mesa = json.loads(mesa_path.read_text())
assert mesa['passed'] and mesa['board_patch_sha256'] == sha(R / NAMES[3])
records = []
patches = []
for name in NAMES:
    path = R / name
    tracked = subprocess.run(['git', 'ls-files', '--error-unmatch', '--', name], cwd=R, capture_output=True).returncode == 0
    before = git('show', 'HEAD:' + name).decode() if tracked else ''
    patch = ''.join(difflib.unified_diff(before.splitlines(True), path.read_text().splitlines(True),
        fromfile='a/' + name if tracked else '/dev/null', tofile='b/' + name))
    patches.append(patch)
    records.append(dict(path=name, sha256=sha(path), bytes=path.stat().st_size, new=not tracked))
report = dict(status='HOST_VERIFIED_PENDING_HARDWARE', hardware_verified=False,
    base_commit=git('rev-parse', 'HEAD').decode().strip(), branch='main', inputs=inputs,
    source_sha256={row['path']: row['sha256'] for row in records}, protected70_unchanged=True,
    kernel_args_bytes=1023, checks=checks,
    runtime_unit_results=[dict(passed=int(p), failed=int(f), ignored=int(i)) for p, f, i in matches],
    mesa=dict(path=str(mesa_path.relative_to(R)), sha256=sha(mesa_path), checks=mesa['checks']),
    preserved=['b5q 2MiB noncompositor pools/staging and fence-safe no-reserve retirement',
        'rotation, XR10 family limitations, direct texture-buffer alignment, cached RenderBox caller lookup',
        'all70 protected inputs, existing dirty Review26 work, current device GPT'],
    findings=['AdrenoMetal a4f768f and14 runtime patches integrated on translator87a869f7.',
        'Compiler/runtime compact descriptor limits agree; SEMANTICS_VERSION2303 invalidates old compiled artifacts.',
        'IOSurface16B row alignment accepts288/160B symbol rows; all220 frontend/plugin runtime imports have Rust export declarations.',
        'ShaderCache App/Register/Worker compile arm64e; shared SCReadState is inline to avoid an unused-function warning in standalone consumers.',
        'Darwin physical-memory queries use existing sysctl/PAGE_SIZE paths, with exact upstream zeroheap fallback.',
        'Optional new Mesa hooks remain feature-detected; broader Mesa tuning/Adreno740 ABI updates are outside this scoped sync.'],
    later_CI_rebuild=['AdrenoMetal Rust bridge/translator+runtime, frontend/plugin and ShaderCache; repack signed addon/runtime.',
        'Mesa os_misc.c and tu_knl_darwin.cc, relink Turnip and replace the Metal addon bundled Vulkan library.',
        'This m2v change needs no XNUcore or UEFI rebuild; the separate unfinished Review26 work has its own requirements.'],
    limitations=['No macOS pixel-render execution on the Linux host; no hardware performance claim.',
        'Ignored GPU-only tests remain recorded; no test failure skipped.',
        'Full Review26 Installer/Photos and unified-root boot remain incomplete; this receipt does not authorize partial release.'],
    commit_performed=False, push_performed=False, CI_triggered=False, ESP_created=False, phone_accessed=False)
save(R / 'UniXNU-b5q/reports/m2v-upstream-sync.json', report)
save(W / 'changed-files.json', dict(files=records, notes=['Diff against HEAD includes preexisting Review26 edits in shared files.']))
save(W / 'gates.json', dict(passed=True, status=report['status'], checks=checks, source_sha256=report['source_sha256']))
(W / 'incremental.diff').write_text(''.join(patches))
print('PASS source-bound m2v audit:', len(records), 'paths; hardware pending; no publish/device actions')
