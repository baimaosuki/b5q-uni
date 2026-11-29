#!/usr/bin/env python3
"""Round-trip actual sparse artifact transport, including corrupt-input refusal."""
from pathlib import Path
import copy
import importlib.util
import json
import os
import tempfile

R = Path(__file__).resolve().parents[2]
def load(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

builder = load('native_builder', R / 'UniXNU-b5q/scripts/build-b5q-native-system.py')
reader = load('native_reader', R / 'UniXNU-b5q/scripts/reconstruct-b5q-native-system.py')
container = load('native_container', R / 'UniXNU/scripts/macos_container.py')
W = Path(os.environ.get('B5Q_GATE_WORK', R / 'artifacts/b5q-mainline-alignment-local')).resolve()
W.mkdir(parents=True, exist_ok=True)
checks = []
with tempfile.TemporaryDirectory(prefix='native-transport-', dir=W) as td:
    t = Path(td); source = t / 'source.img'; size = 8 << 20
    with source.open('wb') as f:
        f.truncate(size)
        f.write(b'X' * 4096)
        f.seek(1 << 20); f.write(bytes(4096))  # allocated-zero content must survive
        f.seek(size - 4096); f.write(b'Y' * 4096)
    extents = t / 'extents'; extents.mkdir()
    record = builder.export(source, extents, container.data_ranges)
    output = t / 'rebuilt.img'
    reader.reconstruct(extents, output, size)
    assert source.read_bytes() == output.read_bytes()
    assert output.stat().st_blocks * 512 < size // 2
    checks.append('sparse-full-byte-round-trip-and-allocated-zero-extents')
    def refused(changed):
        (extents / 'transport.json').write_text(json.dumps(changed))
        target = t / 'refused.img'
        try:
            reader.reconstruct(extents, target, size)
        except (ValueError, FileExistsError):
            assert not target.exists()
            assert not list(t.glob('.native-reconstruct-*'))
            return
        raise AssertionError('corrupt artifact was accepted')
    for field, value in [('bytes', size + 4096), ('allocated_bytes', 0)]:
        bad = copy.deepcopy(record); bad[field] = value; refused(bad)
    for field, value in [('offset', -4096), ('offset', size), ('offset', 1), ('bytes', 0),
                         ('file', '../source.img'), ('sha256', '0' * 64)]:
        bad = copy.deepcopy(record); bad['extents'][0][field] = value; refused(bad)
    bad = copy.deepcopy(record); bad['extents'].append(bad['extents'][0]); refused(bad)
    checks.append('geometry-range-overlap-path-and-SHA-corruption-refused-without-partial-output')
    (extents / 'transport.json').write_text(json.dumps(record))
    try:
        reader.reconstruct(extents, output, size)
    except ValueError:
        pass
    else:
        raise AssertionError('existing IMG was overwritten')
    checks.append('existing-output-never-overwritten')
(W / 'native-packaging-tests.json').write_text(json.dumps(dict(passed=True, hardware_verified=False,
    native_macos_build_performed=False, checks=checks), indent=2) + '\n')
for name in checks:
    print('PASS', name)
