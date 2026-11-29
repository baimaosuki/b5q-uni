#!/usr/bin/env python3
"""Qualify native ASR restore/group semantics on disposable workspace images.

These markers are not macOS and this experiment never certifies a boot image.
Only disk nodes returned by the two hdiutil attaches may be passed to ASR.
"""
from pathlib import Path
import argparse
import hashlib
import json
import plistlib
import re
import subprocess
import sys


def run(out):
    root = Path(__file__).resolve().parents[1]
    out = out.resolve()
    if sys.platform != 'darwin' or not out.is_relative_to(root) or out == root or out.exists():
        raise ValueError('Requires a new directory in this macOS checkout')
    out.mkdir(parents=True)
    attachments, commands = [], []
    result = dict(passed=False, boot_image_validated=False, phone_accessed=False,
                  GPT_written=False, scope='Native restore semantics only; no macOS/root-auth evidence')

    def call(name, argv, plist=False, required=True):
        process = subprocess.run(argv, capture_output=True, timeout=180)
        (out / (name + '.stdout')).write_bytes(process.stdout)
        (out / (name + '.stderr')).write_bytes(process.stderr)
        commands.append(dict(name=name, argv=argv, exit_code=process.returncode,
                             stdout_sha256=hashlib.sha256(process.stdout).hexdigest(),
                             stderr_sha256=hashlib.sha256(process.stderr).hexdigest()))
        if process.returncode and required:
            result['first_error'] = name
            raise RuntimeError(name + ' failed; exact native output retained')
        return plistlib.loads(process.stdout) if plist and not process.returncode else process

    def create(name, volume):
        mount = out / name
        mount.mkdir()
        image = out / (name + '.sparseimage')
        call(name + '-create', ['hdiutil', 'create', '-size', '8g', '-type', 'SPARSE',
                               '-layout', 'GPTSPUD', '-fs', 'APFS', '-volname', volume, str(image)])
        info = call(name + '-attach', ['hdiutil', 'attach', '-nobrowse', '-owners', 'on',
                                       '-mountpoint', str(mount), '-plist', str(image)], plist=True)
        disk = next(x['dev-entry'] for x in info['system-entities']
                    if re.fullmatch(r'/dev/disk\d+', x.get('dev-entry', '')))
        attachments.append(disk)
        volume_info = call(name + '-info', ['diskutil', 'info', '-plist', str(mount)], plist=True)
        device, container = volume_info['DeviceIdentifier'], volume_info['APFSContainerReference']
        if not re.fullmatch(r'disk\d+s\d+', device) or not re.fullmatch(r'disk\d+', container):
            raise ValueError('Unexpected fresh image device')
        return mount, device, container

    try:
        for name, args in [('asr-help', ['asr', 'help']), ('asr-restore-help', ['asr', 'restore', '--help']),
                           ('apfs-addvolume-help', ['diskutil', 'apfs', 'addVolume']),
                           ('apfs-snapshot-help', ['diskutil', 'apfs', 'snapshot']),
                           ('bless-help', ['bless', '--help'])]:
            call(name, args, required=False)
        def grouped(name):
            _, scratch_dev, container = create(name + '-store', 'B5QScratch')
            data, system = out / (name + '-data'), out / (name + '-system')
            data.mkdir(); system.mkdir()
            call(name + '-data-create', ['sudo', '-n', 'diskutil', 'apfs', 'addVolume',
                                        container, 'APFS', 'B5Q' + name + 'Data', '-role', 'D',
                                        '-mountpoint', str(data)])
            data_info = call(name + '-data-info', ['diskutil', 'info', '-plist', str(data)], plist=True)
            data_dev = data_info['DeviceIdentifier']
            if data_info['APFSContainerReference'] != container or not re.fullmatch(r'disk\d+s\d+', data_dev):
                raise ValueError('Fresh Data lies outside the attached image')
            call(name + '-scratch-remove', ['sudo', '-n', 'diskutil', 'apfs', 'deleteVolume', scratch_dev])
            call(name + '-system-create', ['sudo', '-n', 'diskutil', 'apfs', 'addVolume', container,
                                          'APFS', 'B5Q' + name + 'System', '-role', 'S', '-groupWith', data_dev,
                                          '-mountpoint', str(system)])
            info = call(name + '-system-info', ['diskutil', 'info', '-plist', str(system)], plist=True)
            return system, info['DeviceIdentifier'], data_dev, container
        source, source_dev, _, _ = grouped('source')
        (source / 'b5q-restore-marker').write_bytes(b'native-restore-marker; not macOS\n')
        source_hash = hashlib.sha256((source / 'b5q-restore-marker').read_bytes()).hexdigest()
        call('source-snapshot', ['sudo', '-n', 'diskutil', 'apfs', 'snapshot', source_dev,
                                 '-name', 'b5q-native-restore-source'])
        system, system_dev, data_dev, container = grouped('target')
        before = call('system-before', ['diskutil', 'info', '-plist', str(system)], plist=True)
        data_before = call('data-before', ['diskutil', 'info', '-plist', data_dev], plist=True)
        system_dev = before['DeviceIdentifier']
        if before.get('APFSVolumeGroupID') != data_before.get('APFSVolumeGroupID'):
            raise ValueError('Native pair lacks equal group identities')
        call('system-unmount', ['diskutil', 'unmount', system_dev])
        restore = call('asr-restore', ['sudo', '-n', 'asr', 'restore', '--source', '/dev/' + source_dev,
                                      '--target', '/dev/' + system_dev, '--erase', '--noprompt'], required=False)
        result['asr_restore_exit_code'] = restore.returncode
        call('after-topology', ['diskutil', 'apfs', 'list', '-plist', container], plist=True)
        call('after-groups', ['diskutil', 'apfs', 'listVolumeGroups', '-plist', container], plist=True)
        if restore.returncode:
            result['first_error'] = 'asr-restore'
            result['next_required_evidence'] = 'Native ASR source/target requirements; preserve exact first error before using actual signed OS inputs'
            raise RuntimeError('Native ASR restore rejected this source; exact first error retained')
        after = call('system-after', ['diskutil', 'info', '-plist', system_dev], plist=True)
        data_after = call('data-after', ['diskutil', 'info', '-plist', data_dev], plist=True)
        result.update(native_group_preserved=after.get('APFSVolumeGroupID') == before.get('APFSVolumeGroupID') == data_after.get('APFSVolumeGroupID'),
                      source_marker_sha256=source_hash, source_and_target_volume_UUID_equal=after.get('VolumeUUID') == before.get('VolumeUUID'))
        result['passed'] = result['native_group_preserved']
        return result
    finally:
        for index, disk in enumerate(reversed(attachments)):
            call('detach-' + str(index), ['hdiutil', 'detach', disk], required=False)
        (out / 'commands.json').write_text(json.dumps(commands, indent=2) + '\n')
        (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    outcome = run(args.out)
    if not outcome['passed']:
        raise SystemExit('Native restore did not preserve the required group')
    print('PASS native restore/group contract; macOS source, root authentication and boot remain unverified')
