#!/usr/bin/env python3
"""Current mainline host gate; never publishes an unqualified kernel or image.

Historical review gates retain their old-pin contracts. This gate exercises
their still-current hardware algorithms against the newly selected core, plus
the official GPU sequence and the native-container integration contracts.
"""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

R = Path(__file__).resolve().parents[2]
W = Path(os.environ.get('B5Q_GATE_WORK', R / 'artifacts/b5q-mainline-alignment-local')).resolve()
W.mkdir(parents=True, exist_ok=True)
env = dict(os.environ, B5Q_GATE_WORK=str(W))
sys.path.insert(0, str(R / 'UniXNU-b5q/scripts'))
from b5q_loader import prepare as prepare_loader
prepare_loader(R / 'UniXNU/drivers/DarwinBoot')
names = [
    'usb-p1', 'usb-irq', 'usb-events', 'v33d-usb-device', 'v33d-review2', 'v33d-review4',
    'feature-menu', 'feature-selection', 'bt-fifo', 'bt-string-compat', 'bt-wcn6855',
    'touch', 'touch-p0', 'touch-wait', 'v26-geni', 'buttons-irq', 'panel-lid', 'fuel-gauge',
    'pcie-controller', 'pcie-firmware-dma', 'pcie-link-timing', 'media-dma', 'media-loader',
    'media-producer', 'media-firmware', 'audio-math', 'audio-queue', 'audio-tdm',
    'audio-lifecycle', 'tfa9878', 'tfa-container', 'video-pool', 'wifi-platform',
    'wifi-diagnostics', 'wcn-power', 'ath11k-qca6490', 'read-status', 'compiler-auth-metadata',
    'dp-dpu-resources', 'dp-dpu', 'dp-training', 'dp-session', 'dp-phy', 'dp-clock', 'dp-controller', 'dp-native-pipeline',
    'gmu-archive-index', 'gpu-adt-preservation', 'inner-only', 'unified-apfs-layout',
]
commands = [('hardware-' + n, [sys.executable, R / 'tests/b5q-ufs' / ('test-' + n + '.py')]) for n in names]
commands += [(n, [sys.executable, R / 'scripts/b5q-install' / ('test-' + n + '.py')]) for n in
             ['mainline-alignment', 'mainline-native-packaging', 'mainline-shared', 'mainline-closeout', 'mainline-ci-handoff', 'native-launchd-policy', 'm2v-upstream', 'm2v-mesa-memory', 'mesa-prefix', 'review29', 'review25-3-2', 'review25-3-3', 'review25-3-4']]

def snapshot():
    roots = [R / 'UniXNU-b5q/package', R / 'UniXNU-b5q/scripts', R / 'UniXNU-b5q/patches',
             R / 'scripts/b5q-install', R / 'tests/b5q-ufs']
    paths = [p for root in roots for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts
             and p.suffix in ('.py', '.c', '.h', '.cpp', '.m', '.patch', '.json', '.txt')]
    paths += [R / 'UniXNU-b5q/board.toml', R / 'UniXNU-b5q/configs/b5q_macos_defconfig',
              R / '.github/workflows/b5q-p0-p5.yml']
    return {str(p.relative_to(R)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}

before = snapshot()
def run(row):
    name, command = row
    log = W / 'host-gates' / (name + '.log'); log.parent.mkdir(exist_ok=True)
    with log.open('w') as output:
        result = subprocess.run(list(map(str, command)), cwd=R, env=env, stdout=output,
                                stderr=subprocess.STDOUT)
    print(('PASS ' if result.returncode == 0 else 'FAIL ') + name, flush=True)
    return dict(name=name, passed=result.returncode == 0, exit_code=result.returncode,
                log=str(log.relative_to(R)), log_sha256=hashlib.sha256(log.read_bytes()).hexdigest())

# The runtime fixture overlay is transient; finish and restore it before
# parallel source/cache identity checks inspect the production source tree.
checks = [run(('runtime-hard-gate', [sys.executable, R/'scripts/b5q-install/test-mainline-rust.py']))]
checks.append(run(('translator-baseline', [sys.executable, R/'scripts/b5q-install/check-mainline-translator-baseline.py'])))
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    checks += list(pool.map(run, commands))
stable = before == snapshot()
upstream = W / 'upstream-compiler-findings.json'
compiler = json.loads(upstream.read_text()) if upstream.exists() else {'passed': False, 'reason': 'Full compiler result missing'}
passed = stable and all(c['passed'] for c in checks) and compiler.get('accepted_baseline') is True
receipt = dict(passed=passed, ready_for_arm_ci=passed, release_eligible=False, hardware_verified=False,
               local_contracts_passed=stable and all(c['passed'] for c in checks),
               source_inputs_stable=stable, source_sha256=before, checks=checks,
               full_compiler=compiler, native_macOS_build='PENDING', full_XNU_link='PENDING',
               CI_triggered=False, ESP_created=False)
(W / 'mainline-local-gates.json').write_text(json.dumps(receipt, indent=2) + '\n')
if not passed:
    print('Mainline integration remains gated; inspect failed checks and full_compiler in receipt.', flush=True)
    raise SystemExit(1)
