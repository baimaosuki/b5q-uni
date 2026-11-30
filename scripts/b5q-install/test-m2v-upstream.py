#!/usr/bin/env python3
"""Check the actual upstream/board merge and refuse stale/corrupt runtime reuse."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'UniXNU-b5q/scripts'))
import b5q_display, b5q_m2v

W = Path(os.environ.get('B5Q_GATE_WORK', R / 'artifacts/b5q-m2v-upstream-local'))
W.mkdir(parents=True, exist_ok=True)
checks = []
def passed(name):
    checks.append(dict(name=name, passed=True))
    print('PASS', name, flush=True)
def refused(call):
    try:
        call()
    except ValueError:
        return
    raise AssertionError('unqualified source was accepted')

with tempfile.TemporaryDirectory(prefix='m2v-sync-', dir=W) as td:
    tree = Path(td)
    for name in ['AdrenoMetal', 'GopFramebuffer']:
        target = tree / 'drivers' / name
        shutil.copytree(R / 'UniXNU/drivers' / name, target,
                        ignore=shutil.ignore_patterns('.git', 'build', 'target', 'out'))
        subprocess.run(['git', 'init', '-q', target], check=True)
    (tree / 'scripts').mkdir()
    builder = tree / 'scripts/build-adreno-metal-bridge.py'
    shutil.copyfile(R / 'UniXNU/scripts/build-adreno-metal-bridge.py', builder)
    b5q_display.prepare(tree)
    identity = b5q_display.runtime_source_id(tree)
    b5q_display.prepare(tree)
    assert b5q_display.runtime_source_id(tree) == identity
    names = re.search(r'PATCHES = .*?\[\n(.*?)\]\]', builder.read_text(), re.S)[1]
    assert tuple(re.findall(r"'([^']+)'", names)) == b5q_m2v.RUNTIME_PATCHES
    passed('official14-order-and-idempotent-Samsung-panel-merge')
    patches = b5q_m2v.runtime_patches(tree)
    upstream = R / 'UniXNU/drivers/AdrenoMetal'
    assert subprocess.check_output(['git', '-C', upstream, 'rev-parse', 'HEAD'], text=True).strip() == b5q_m2v.METAL_COMMIT
    for patch in patches:
        expected = subprocess.check_output(['git', '-C', upstream, 'show', b5q_m2v.METAL_COMMIT + ':bridge/patches/' + patch.name])
        assert patch.read_bytes() == expected, patch.name
    assert not (R / 'UniXNU-b5q/patches/tools/b5q-upstream-m2v-sync.patch').exists()
    passed('exact-official14-patch-inputs-without-retired-generic-overlay')
    metal = tree / 'drivers/AdrenoMetal'
    caps = (metal / 'bridge/NativeMetalCapabilities.rs').read_text()
    frontend = (metal / 'NativeBridgeMetalFrontend.mm').read_text()
    assert 'pub const IOSURFACE_ROW_ALIGNMENT: u64 = 16;' in caps
    assert 'iosurfaceTextureAlignmentBytes {return 16;}' in frontend
    assert 'iosurfaceReadOnlyTextureAlignmentBytes {return 16;}' in frontend
    assert '[1001, 3001, 3002].contains(&arg)' in caps and '[2001, 2002, 3003].contains(&arg)' in caps
    assert 'Ok(get(device)?.0.release_kept_memory())' in (metal / 'bridge/NativeMetalObjects.rs').read_text()
    passed('mainline-IOSurface16-XR10-and-trim-preserved')
    runtime = b5q_display.prepare_runtime(tree, R / 'sources/b5q-mainline-alignment/metal2vulkan-34cffff2d3b02417', tree / 'runtime')
    floor = (runtime / 'crates/metal2vulkan-runtime/src/floor.rs').read_text()
    link = (runtime / 'crates/metal2vulkan/src/pipeline/link.rs').read_text()
    cache = (runtime / 'crates/metal2vulkan/src/cache/mod.rs').read_text()
    assert 'TEXTURES: u32 = 16_384' in floor and 'IDENTITY_TEXTURES: u32 = 16_384' in link
    assert 'SAMPLERS: u32 = 2_000' in floor and 'IDENTITY_SAMPLERS: u32 = 2_000' in link
    assert 'LEVEL_ELEMENTS: u32 = 4_096' in floor and 'SEMANTICS_VERSION: u32 = 2303' in cache
    b5q_m2v.apply_runtime(runtime, patches)
    passed('compiler-runtime-compact-descriptor-layout-and-cache-version-match')
    # An unrelated source edit must never be mistaken for a patched cache hit.
    path = runtime / 'crates/metal2vulkan-runtime/src/floor.rs'
    original = path.read_bytes()
    path.write_bytes(original + b'\n// unexpected local source\n')
    refused(lambda: b5q_m2v.apply_runtime(runtime, patches))
    path.write_bytes(original)
    # Recovery after an interrupted build is restricted to an exact prefix.
    subprocess.run(['git', '-C', runtime, 'apply', '--reverse', patches[-1].resolve()], check=True)
    b5q_m2v.apply_runtime(runtime, patches)
    passed('corrupt-cache-refused-and-exact-interrupted-prefix-recovered')
    builder.write_text(builder.read_text().replace("    '0014-runtime-m65-compact-descriptor-pool-and-slabs.patch',", "    'unknown.patch',"))
    refused(lambda: b5q_m2v.configure_builder(builder))
    passed('unknown-production-builder-patch-list-refused')
    # Reproduce the actual CI failure: a pinned older dirty source cannot be
    # reused as the new runtime. Preserve it and select a clean qualified clone.
    legacy = tree / 'legacy-translator'
    subprocess.run(['git', 'clone', '--quiet', '--shared', str(R / 'sources/b5q-mainline-alignment/metal2vulkan-34cffff2d3b02417'), legacy], check=True)
    legacy_file = legacy / 'crates/metal2vulkan-runtime/src/floor.rs'
    legacy_file.write_text(legacy_file.read_text() + '\n// old cached board runtime\n')
    old_bytes = legacy_file.read_bytes()
    selected = b5q_m2v.qualified_source(legacy, patches)
    assert selected != legacy and legacy_file.read_bytes() == old_bytes
    b5q_m2v.apply_runtime(selected, patches)
    assert b5q_m2v.qualified_source(legacy, patches) == selected
    passed('legacy-dirty-runtime-preserved-and-source-qualified-clone-idempotent')
    selected_file = selected / 'crates/metal2vulkan-runtime/src/floor.rs'
    selected_file.write_text(selected_file.read_text() + '\n// unrecorded edit\n')
    refused(lambda: b5q_m2v.qualified_source(legacy, patches))
    assert legacy_file.read_bytes() == old_bytes
    passed('corrupt-source-qualified-cache-refused-without-touching-legacy')

    shader = next((tree / 'drivers/AdrenoMetal').rglob('*.ll'))
    stamp = b5q_display.runtime_source_id(tree)
    raw = shader.read_bytes(); shader.write_bytes(raw + b'\n; identity regression\n')
    assert b5q_display.runtime_source_id(tree) != stamp
    shader.write_bytes(raw)
    assert b5q_display.runtime_source_id(tree) == stamp
    passed('AIR-shader-edit-invalidates-addon-source-identity')
protected = json.loads((R / 'artifacts/b5q-review25-local/baseline.json').read_text())['protected_sha256']
authorized = {'.github/workflows/b5q-p0-p5.yml', 'UniXNU-b5q/board.toml'}
assert len(protected) == 70 and authorized <= set(protected)
series_path='UniXNU-b5q/patches/xnu/series'
series=(R/series_path).read_bytes()
vm_append=b'\n# Native Data mount finishes before launchd enable-swap; retain writable VM path.\nb5q-native-vm-volume.patch\n'
assert series.endswith(vm_append)
# Only the requested VM patch append is authorized; all previous entries
# must still match the protected baseline byte for byte.
assert hashlib.sha256(series[:-len(vm_append)]).hexdigest()==protected[series_path]
assert all(hashlib.sha256((R / path).read_bytes()).hexdigest() == digest
           for path, digest in protected.items() if path not in authorized|{series_path})
assert len(' '.join(tomllib.loads((R / 'UniXNU-b5q/board.toml').read_text())['payload']['kernel_args']).encode()) <= 1023
passed('67-protected-inputs-unchanged-plus-exact-authorized-VM-series-append-and-loader-limit')
(W / 'm2v-upstream-tests.json').write_text(json.dumps(dict(passed=True, checks=checks,
    status='HOST_VERIFIED_PENDING_HARDWARE', hardware_verified=False), indent=2) + '\n')
