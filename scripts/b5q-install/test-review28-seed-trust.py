#!/usr/bin/env python3
"""Verify real returned payload pairing, refusal boundaries and idempotence."""
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import shutil
import struct
import subprocess
import sys

R = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--ci', type=Path, required=True)
parser.add_argument('--out', type=Path, required=True)
a = parser.parse_args()
ci, out = a.ci.resolve(), a.out.resolve()
assert not out.exists()
out.mkdir()
for path in ci.iterdir():
    if path.name not in ('payload', 'package.manifest.json', 'transfer-index.json'):
        (out / path.name).symlink_to(path, target_is_directory=path.is_dir())
(out / 'payload').mkdir()
for path in (ci / 'payload').iterdir():
    if path.name != 'payload.img':
        shutil.copyfile(path, out / 'payload' / path.name)
payload = out / 'payload/payload.img'
subprocess.run(['cp', '--reflink=auto', str(ci / 'payload/payload.img'), str(payload)], check=True)
module_path = R / 'UniXNU-b5q/scripts/pair-b5q-seed-trust.py'
spec = importlib.util.spec_from_file_location('seed_trust', module_path)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
for body in (b'', struct.pack('<II', 1, 999), struct.pack('<III16sI', 1, 8, 9, bytes(16), 0)):
    try:
        helper.modules(body)
    except ValueError:
        pass
    else:
        raise AssertionError('Malformed trust bundle admitted')
original_sha = helper.digest(ci / 'payload/payload.img')
report = out / 'seed-trust-pairing.json'
paired = helper.pair(R / 'UniXNU', payload, ci / 'runtime/data-seed.json', report)
assert paired['appended_cdhashes'] and paired['before_payload_sha256'] == original_sha
again = helper.pair(R / 'UniXNU', payload, ci / 'runtime/data-seed.json', out / 'seed-trust-idempotent.json')
assert not again['appended_cdhashes'] and again['before_payload_sha256'] == again['after_payload_sha256']
assert helper.digest(ci / 'payload/payload.img') == original_sha
manifest = json.loads((ci / 'package.manifest.json').read_text())
manifest['outputs']['payload.img'] = dict(bytes=payload.stat().st_size, sha256=helper.digest(payload))
manifest['local_payload_derivation'] = dict(original_CI_manifest_sha256=helper.digest(ci / 'package.manifest.json'),
    original_payload_sha256=original_sha, CI_kernel_recompiled=False, payload_pairing=paired)
(out / 'package.manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
transfer = json.loads((ci / 'transfer-index.json').read_text())
transfer['derived_locally'] = dict(original_transfer_index=str((ci / 'transfer-index.json').relative_to(R)),
    original_transfer_index_sha256=helper.digest(ci / 'transfer-index.json'),
    original_payload_sha256=original_sha, transformation='Append only verified immutable seed absentd CodeDirectories to owner trust',
    paired_payload_sha256=helper.digest(payload), original_CI_artifact_unchanged=True)
transfer['files']['payload/payload.img'] = manifest['outputs']['payload.img']
(out / 'transfer-index.json').write_text(json.dumps(transfer, indent=2) + '\n')
report_data = dict(passed=True, hardware_verified=False, checks=4,
    malformed_trust_refused=True, real_seed_signature_verified=True, pairing_idempotent=True,
    original_CI_artifact_unchanged=True, only_trust_asset_changed=True,
    source_sha256={str(p.relative_to(R)): helper.digest(p) for p in (module_path, Path(__file__))},
    derivative_directory=str(out.relative_to(R)), pairing=paired)
(out / 'seed-trust-tests.json').write_text(json.dumps(report_data, indent=2) + '\n')
print('PASS 4 real seed/trust checks; original CI artifact unchanged; derivative provenance recorded')
