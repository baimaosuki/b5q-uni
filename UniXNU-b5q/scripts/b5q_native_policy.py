"""Serialize the board's existing policy for installation before native boot."""
import importlib.util
from pathlib import Path
import plistlib


def stage(directory):
    spec = importlib.util.spec_from_file_location('native_board_policy', Path(__file__).with_name('update-b5q-launchd-seed.py'))
    policy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(policy)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for name, values in policy.policies().items():
        body = policy.merge(b'', values)
        if not 0 < len(body) <= 16384 or not body.startswith(b'bplist00') or plistlib.loads(body) != values:
            raise ValueError('invalid native launchd policy: ' + name)
        (directory / name).write_bytes(body)
    return directory
