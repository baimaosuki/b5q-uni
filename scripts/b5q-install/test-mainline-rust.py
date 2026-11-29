#!/usr/bin/env python3
"""Test the official runtime, restoring its exact production tree on exit.

The fixture overlay updates stale test expectations for official patch0014.
It is never part of the production builder's fourteen-patch sequence.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'UniXNU-b5q/scripts'))
import b5q_m2v

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--full-translator', action='store_true')
a = p.parse_args()
W = Path(os.environ.get('B5Q_GATE_WORK', R / 'artifacts/b5q-mainline-alignment-local')).resolve()
W.mkdir(parents=True, exist_ok=True)
source = R / 'sources/b5q-mainline-alignment/metal2vulkan-34cffff2d3b02417'
patches = b5q_m2v.runtime_patches(R / 'UniXNU')
b5q_m2v.apply_runtime(source, patches)
overlay = R / 'UniXNU-b5q/patches/components/m2v-mainline-test-fixtures.patch'
names = re.findall(r'^diff --git a/(\S+) b/', overlay.read_text(), re.M)
assert len(names) == 7
assert all('/tests/' in n or n.endswith('README.md') or
           n == 'crates/metal2vulkan-validation/profiles/runtime-floor.json' for n in names)
before = {n: (source / n).read_bytes() for n in names}
env = dict(os.environ, CARGO_INCREMENTAL='0', CARGO_PROFILE_DEV_DEBUG='0', CARGO_PROFILE_TEST_DEBUG='0',
           CARGO_TARGET_DIR=str(W / 'cargo-target'),
           PATH=str(R / 'tools/spirv-tools/usr/bin') + ':' + str(R / 'tools/llvm21/usr/lib/llvm-21/bin') + ':' + os.environ['PATH'],
           LD_LIBRARY_PATH=str(R / 'tools/llvm21/usr/lib/x86_64-linux-gnu'))
checks = []
def test(name, package, *filters):
    command = ['cargo', '+nightly-2026-11-03', 'test', '-p', package, '--lib', '--offline',
               '--manifest-path', str(source / 'Cargo.toml'), *filters]
    log = W / (name + '.log')
    with log.open('w') as output:
        result = subprocess.run(command, env=env, stdout=output, stderr=subprocess.STDOUT)
    checks.append(dict(name=name, passed=result.returncode == 0, exit_code=result.returncode,
                       command=command, log=str(log.relative_to(R)),
                       log_sha256=hashlib.sha256(log.read_bytes()).hexdigest()))
    print(('PASS ' if result.returncode == 0 else 'FAIL ') + name, flush=True)

try:
    subprocess.run(['git', '-C', source, 'apply', '--check', overlay], check=True)
    subprocess.run(['git', '-C', source, 'apply', overlay], check=True)
    test('rust-runtime-final', 'metal2vulkan-runtime')
    if a.full_translator:
        test('rust-translator-final', 'metal2vulkan')
    else:
        test('rust-identity-fixtures-final', 'metal2vulkan', 'tests::engine_identity::')
        test('rust-heap-sampler-fixture-final', 'metal2vulkan', 'tests::engine_handles::an_argument_sampler_array_has_the_heap_sampler_capacity')
finally:
    for name, data in before.items():
        (source / name).write_bytes(data)
    b5q_m2v.apply_runtime(source, patches)
    (W / 'rust-final-tests.json').write_text(json.dumps(dict(
        passed=bool(checks) and all(c['passed'] for c in checks), full_translator=a.full_translator,
        hardware_verified=False, production_tree_restored=True,
        production_patch_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in patches},
        test_overlay_sha256=hashlib.sha256(overlay.read_bytes()).hexdigest(), checks=checks), indent=2) + '\n')
if not checks or not all(c['passed'] for c in checks):
    raise SystemExit(1)
