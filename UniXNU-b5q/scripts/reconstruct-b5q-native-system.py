#!/usr/bin/env python3
"""Reconstruct the exact sparse userdata IMG from returned native APFS extents.

Only a new regular workspace file is created. This never opens a device, edits
GPT or flashes a phone. Each extent is read and hashed before atomic publication.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import tomllib


def reconstruct(directory, output, expected_bytes):
    directory, output = Path(directory).resolve(), Path(output).absolute()
    record = json.loads((directory / 'transport.json').read_text())
    if (record.get('format') != 'b5q-native-file-extents-v1' or
            type(record.get('bytes')) is not int or record['bytes'] != expected_bytes):
        raise ValueError('native image format/geometry mismatch')
    if output.exists() or output.is_symlink():
        raise ValueError('output must be a new regular workspace file')
    rows = record['extents']
    end, total, names = 0, 0, set()
    for row in rows:
        name, offset, length, digest = (row[k] for k in ('file', 'offset', 'bytes', 'sha256'))
        if (type(offset) is not int or type(length) is not int or offset < end or
                offset % 4096 or length <= 0 or length % 4096 or length > 512 << 20 or
                offset > expected_bytes or length > expected_bytes - offset):
            raise ValueError('extent is unaligned, overlapping or out of bounds')
        if (not isinstance(name, str) or Path(name).name != name or
                not name.startswith('extent-') or not name.endswith('.bin') or name in names or
                not isinstance(digest, str) or len(digest) != 64 or
                any(c not in '0123456789abcdef' for c in digest)):
            raise ValueError('invalid extent name or digest')
        source = directory / name
        if source.is_symlink() or not source.is_file() or source.stat().st_size != length:
            raise ValueError('missing or invalid extent file')
        names.add(name); end = offset + length; total += length
    if not rows or total != record.get('allocated_bytes'):
        raise ValueError('extent allocation total mismatch')
    # Holes retain their logical zero contents. Allocated zero extents are
    # copied as well; they must not be mistaken for unallocated APFS pages.
    fd, temporary = tempfile.mkstemp(prefix='.native-reconstruct-', dir=output.parent)
    temporary = Path(temporary)
    try:
        with os.fdopen(fd, 'wb', buffering=0) as target:
            target.truncate(expected_bytes)
            for row in rows:
                target.seek(row['offset']); digest = hashlib.sha256(); remaining = row['bytes']
                with (directory / row['file']).open('rb', buffering=0) as source:
                    while remaining:
                        block = source.read(min(8 << 20, remaining))
                        if not block:
                            raise ValueError('short extent')
                        target.write(block); digest.update(block); remaining -= len(block)
                    if source.read(1):
                        raise ValueError('extent grew during reconstruction')
                if digest.hexdigest() != row['sha256']:
                    raise ValueError('extent SHA256 mismatch: ' + row['file'])
            target.flush(); os.fsync(target.fileno())
        # Hard-link publication refuses a target created concurrently.
        os.link(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return record


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--extents', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    board = tomllib.loads((Path(__file__).resolve().parents[1] / 'board.toml').read_text())
    geometry = board['userdata']
    record = reconstruct(a.extents, a.out, (geometry['last_lba'] - geometry['first_lba'] + 1) * 4096)
    print(f"Reconstructed {a.out}: {record['bytes']} logical bytes; {record['allocated_bytes']} allocated bytes")


if __name__ == '__main__':
    main()
