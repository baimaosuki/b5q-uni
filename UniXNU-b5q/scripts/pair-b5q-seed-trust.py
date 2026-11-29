#!/usr/bin/env python3
"""Pair the exact immutable recovery seed's signed absentd with owner trust.

No executable, kernel, seed, firmware or signature is rewritten. Existing trust
modules remain byte-identical; append only verified missing CodeDirectory hashes.
"""
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def modules(data):
    if len(data) < 8:
        raise ValueError('Truncated trust bundle')
    count, = struct.unpack_from('<I', data)
    if not 1 <= count <= 1024 or 4 + 4 * count > len(data):
        raise ValueError('Invalid trust module count')
    offsets = list(struct.unpack_from(f'<{count}I', data, 4)) + [len(data)]
    if offsets[0] != 4 + 4 * count or any(a >= b for a, b in zip(offsets, offsets[1:])):
        raise ValueError('Invalid trust module offsets')
    result, known = [], set()
    for lo, hi in zip(offsets, offsets[1:]):
        module = data[lo:hi]
        if len(module) < 24:
            raise ValueError('Truncated trust module')
        version, _, count = struct.unpack_from('<I16sI', module)
        stride = {0: 20, 1: 22, 2: 24}.get(version)
        if stride is None or len(module) != 24 + count * stride:
            raise ValueError('Invalid trust module layout')
        result.append(module)
        known.update(module[24 + i * stride:44 + i * stride].hex() for i in range(count))
    return result, known


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def pair(core, payload, metadata, report):
    device = Path(__file__).resolve().parents[1]
    root = device.parent
    sys.path[:0] = [str(core / 'scripts'), str(device / 'scripts')]
    from unixnu import ramdisk
    from b5q_codesign import inspect_code_directories
    policy = load(device / 'scripts/update-b5q-launchd-seed.py')
    packed = load(core / 'drivers/DarwinBoot/Test/packed_ramdisk.py')
    fs = load(root / 'scripts/b5q-install/package-usb-dma-esp.py')
    before_payload = digest(payload)
    with tempfile.TemporaryDirectory(prefix='seed-trust-', dir=payload.parent) as name:
        work = Path(name)
        raw = work / 'payload.fat'
        if ramdisk.packed(payload):
            raise ValueError('Pair trust before payload compression')
        before = fs.members(payload, work / 'before')
        assets = work / 'before/EFI/UniXNU/Payloads'
        seed, trust = assets / 'scratch-data.img', assets / 'kernel.macho.trustcache'
        meta = json.loads(metadata.read_text())
        _, reusable = policy.checked_seed(seed.read_bytes(), meta, 'current')
        if not reusable:
            raise ValueError('Only the locked existing recovery seed is accepted')
        logical, regions = packed.regions(seed.read_bytes())
        if logical != 4 << 30:
            raise ValueError('Unexpected recovery seed geometry')
        apfs = work / 'seed.apfs'
        with apfs.open('wb') as stream:
            stream.truncate(logical)
            for offset, body in regions:
                stream.seek(offset)
                stream.write(body)
        tools = root / 'tools/apfs-fuse'
        reader = work / 'read-apfs'
        subprocess.run(['c++', '-std=c++17', '-O2', '-I', str(tools),
                        str(root / 'scripts/b5q-install/read-seed-apfs.cpp'),
                        str(tools / 'build/libapfs.a'), '-lz', '-lbz2',
                        str(tools / 'build/liblzfse.a'), str(tools / 'build/libcrypto.a'),
                        '-o', str(reader)], check=True)
        path = 'private/var/ngpu/bin/b5q-absentd'
        output = subprocess.check_output([str(reader), str(apfs), str(work / 'seed-files'), path], text=True)
        row, = output.splitlines()
        actual, uid, gid, mode, size = row.split('\t')
        executable = work / 'seed-files' / path
        if actual != path or int(uid) != 0 or int(gid) != 0 or int(mode, 8) != 0o100755:
            raise ValueError('Recovery executable owner/mode mismatch')
        if digest(executable) != policy.ABSENTD_HASH or meta['board_stand_in']['sha256'] != policy.ABSENTD_HASH:
            raise ValueError('Recovery executable differs from its locked SHA256')
        directories = inspect_code_directories(executable.read_bytes())
        if not directories or not all(item['page_hashes_valid'] for item in directories):
            raise ValueError('Recovery executable signature is invalid')
        old_modules, known = modules(trust.read_bytes())
        missing = sorted({item['cdhash'] for item in directories} - known)
        new_trust = work / 'paired-trust.bundle'
        if missing:
            subprocess.run([sys.executable, str(core / 'scripts/trust-append-module.py'),
                            str(trust), str(new_trust), *missing], check=True)
            new_modules, new_known = modules(new_trust.read_bytes())
            assert new_modules[:-1] == old_modules
            assert new_known == known | set(missing)
            subprocess.run(['cp', '--reflink=auto', str(payload), str(raw)], check=True) if sys.platform != 'darwin' else subprocess.run(['cp', str(payload), str(raw)], check=True)
            subprocess.run(['mcopy', '-o', '-i', str(raw), str(new_trust),
                            '::/EFI/UniXNU/Payloads/kernel.macho.trustcache'], check=True)
            after = fs.members(raw, work / 'after')
            changed = [n for n in before if before[n] != after[n]]
            assert set(before) == set(after) and changed == ['EFI/UniXNU/Payloads/kernel.macho.trustcache']
            subprocess.run(['fsck.fat', '-n', str(raw)], check=True)
            os.replace(raw, payload)
        result = dict(passed=True, hardware_verified=False, appended_cdhashes=missing,
                      executable_sha256=policy.ABSENTD_HASH, executable_CodeDirectories=directories,
                      original_trust_modules_byte_identical=True, seed_sha256=digest(seed),
                      kernel_addon_seed_and_all_other_assets_byte_identical=True,
                      before_payload_sha256=before_payload, after_payload_sha256=digest(payload))
        payload_metadata = payload.with_suffix('.json')
        if payload_metadata.is_file():
            current = json.loads(payload_metadata.read_text())
            current.update(payload_sha256=result['after_payload_sha256'],
                           payload_bytes=payload.stat().st_size,
                           trust_cache_sha256=digest(new_trust if missing else trust),
                           seed_trust_pairing=result)
            payload_metadata.write_text(json.dumps(current, indent=2) + '\n')
        report.write_text(json.dumps(result, indent=2) + '\n')
        print('PASS exact recovery seed executable/signature/trust pairing; appended', len(missing))
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unixnu', type=Path, required=True)
    parser.add_argument('--payload', type=Path, required=True)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    pair(args.unixnu.resolve(), args.payload.resolve(), args.metadata.resolve(), args.report.resolve())
