#!/usr/bin/env python3
"""First-minute read-only macOS evidence over the verified SSH authentication.

Reads process identity, Cryptex aliases, NECP counters and original helper logs.
Never changes privacy logging, app permissions, services or kernel policy.
"""
import argparse
import concurrent.futures
from datetime import datetime, timezone
import getpass
import os
from pathlib import Path
import re
import shlex
import struct
import uuid
import subprocess
import time

import pexpect


def clean(text):
    text = re.sub(r'(?im)^.*(?:boot-args|bootargs|IOPlatformUUID|IOPlatformSerialNumber|serial-number).*(?:\n|$)',
                  '[identity/boot arguments omitted]\n', text)
    return re.sub(r'(https?://[^\s"<>?]+)\?[^\s"<>]*', r'\1?[query redacted]', text)


def image_uuids(data):
    """Read LC_UUID from a bounded executable header; no process-layout guesses."""
    if len(data)<32:return []
    offsets=[0]
    magic=struct.unpack_from('>I',data)[0]
    if magic in (0xcafebabe,0xcafebabf):
        count=struct.unpack_from('>I',data,4)[0]
        if count>16:return []
        stride=32 if magic==0xcafebabf else 20
        offsets=[]
        for i in range(count):
            at=8+i*stride
            if at+stride>len(data):return []
            offsets.append(struct.unpack_from('>Q' if stride==32 else '>I',data,at+8)[0])
    values=[]
    for offset in offsets:
        if offset+32>len(data) or struct.unpack_from('<I',data,offset)[0]!=0xfeedfacf:continue
        commands,size=struct.unpack_from('<II',data,offset+16)
        end=offset+32+size;at=offset+32
        if commands>4096 or end>len(data):continue
        for _ in range(commands):
            if at+8>end:break
            command,length=struct.unpack_from('<II',data,at)
            if length<8 or length%4 or at+length>end:break
            if command==0x1b and length==24:
                values.append(str(uuid.UUID(bytes=data[at+8:at+24])))
            at+=length
    return values


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', default='baimao@192.168.6.130')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--socket', type=Path, help='Reuse an already authenticated SSH socket')
    p.add_argument('--seconds', type=int, default=60)
    a = p.parse_args()
    if not 1 <= a.seconds <= 60:
        p.error('--seconds must be within 1..60')
    a.out.mkdir(parents=True, exist_ok=True)
    password = os.environ.get('B5Q_SSH_PASSWORD') or getpass.getpass('SSH/sudo password: ')
    sock = a.socket or a.out/'ssh-control'
    if not a.socket:
        args = ['-M', '-S', str(sock), '-o', 'ControlPersist=600',
                '-o', 'StrictHostKeyChecking=yes', '-o', 'PubkeyAuthentication=no',
                '-o', 'PreferredAuthentications=password,keyboard-interactive',
                '-o', 'NumberOfPasswordPrompts=1', '-o', 'ConnectTimeout=5',
                a.host, 'printf B5Q_CONNECTED']
        child = pexpect.spawn('ssh', args, encoding='utf-8', echo=False, timeout=15)
        result = child.expect([r'(?i)password:', 'B5Q_CONNECTED', pexpect.EOF])
        if result == 0:
            child.sendline(password)
            child.expect('B5Q_CONNECTED')
        elif result != 1:
            raise RuntimeError('SSH did not authenticate')
        child.expect(pexpect.EOF)
        child.close()
        if child.exitstatus != 0:
            raise RuntimeError('SSH authentication failed')
    ssh = ['ssh', '-S', str(sock), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', a.host]

    def capture(name, command, seconds=8):
        wrapper = 'alarm '+str(seconds)+';exec @ARGV;'
        remote = 'sudo -S -p "" /usr/bin/perl -e '+shlex.quote(wrapper)+' /bin/sh -c '+shlex.quote(command)
        try:
            result = subprocess.run(ssh+[remote], input=password+'\n', text=True,
                                    capture_output=True, timeout=seconds+3)
            text, status = result.stdout+'\n[stderr]\n'+result.stderr, result.returncode
        except subprocess.TimeoutExpired as e:
            def decode(value):
                return value.decode(errors='replace') if isinstance(value, bytes) else value or ''
            text, status = decode(e.stdout)+'\n[TIMEOUT]\n'+decode(e.stderr), 124
        # Redact credential lines, not accidental matching digits in counters.
        text = '\n'.join('[credential omitted]' if line.strip() == password else line
                         for line in clean(text).splitlines())
        (a.out/name).write_text(text+'\nexit='+str(status)+'\n')
        return status

    started = time.monotonic()
    predicate = ('process == "nehelper" OR (process CONTAINS "WebKit" AND '
                 '(eventMessage CONTAINS[c] "local network" OR messageType == error OR messageType == fault)) '
                 'OR eventMessage CONTAINS "B5qIdentity:"')
    image_paths=[
        '/System/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari',
        '/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari',
        '/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.Networking.xpc/Contents/MacOS/com.apple.WebKit.Networking',
    ]
    def capture_image_uuids():
        lines=[]
        for path in image_paths:
            try:
                r=subprocess.run(ssh+['dd if='+shlex.quote(path)+' bs=65536 count=1 2>/dev/null'],
                                 capture_output=True,timeout=6)
                values=image_uuids(r.stdout)
                lines.append(path+' LC_UUID='+(','.join(values) if values else 'unavailable/bounded header')+' exit='+str(r.returncode))
            except subprocess.TimeoutExpired:
                lines.append(path+' timed out')
        (a.out/'executable-lc-uuid.txt').write_text('\n'.join(lines)+'\n')
    aliases = ('date -u; uptime; mount | grep -E "Cryptexes|System/Volumes/Data"; '
               'stat -f "%d %i %N" '
               '/System/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari '
               '/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari; '
               'for path in /System/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari '
               '/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.Networking.xpc/Contents/MacOS/com.apple.WebKit.Networking; '
               'do codesign -dvvv "$path"; done')
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        stream = pool.submit(capture, 'nehelper-first-minute.txt',
                             'log stream --style compact --level debug --predicate '+shlex.quote(predicate), a.seconds)
        uuid_job = pool.submit(capture_image_uuids)
        aliases_job = pool.submit(capture, 'cryptex-alias-signatures.txt', aliases)
        for tick in range(0, a.seconds, 15):
            delay = started+tick-time.monotonic()
            if delay > 0:
                time.sleep(delay)
            capture('identity-necp-'+str(tick)+'.txt',
                    'date -u; uptime; ps -A -o pid=,ppid=,%cpu=,comm= | grep -E "Safari|WebKit.Networking|nehelper"; '
                    'sysctl kern.maxvnodes kern.numvnodes vm.swapusage kern.memorystatus_vm_pressure_level; vm_stat; sysctl net.necp; '
                    '/sbin/dmesg | grep "B5qIdentity:"')
        aliases_job.result();uuid_job.result()
        stream.result()
    capture('nehelper-policy-history.txt',
            'log show --last 2m --style compact --info --debug --predicate '+shlex.quote(predicate), 8)
    text = '\n'.join(path.read_text() for path in a.out.glob('*.txt'))
    (a.out/'README.md').write_text(
        '# First-minute identity / local-network evidence\n\nUTC '+datetime.now(timezone.utc).isoformat()+
        '\n\nRuntime UUID and CS flags come from B5qIdentity, never file signature flags. '
        'Codesign output is a separate on-disk signature check.\n\n'
        'NECP sysctls report policy counts, not policy TLVs. Helper UUID cache values may remain '
        'private; if only "3 UUID" appears, values were not recovered and must not be invented. '
        'No policy or privacy setting was changed. Full kernel policy dump needs a platform-signed '
        'NECP session caller; this collector does not bypass that check.\n\n'
        'Kernel identity present: '+str('B5qIdentity:' in text)+'\n')
    if not a.socket:
        subprocess.run(ssh[:-1]+['-O','exit',a.host],capture_output=True,timeout=5)
    print('Saved first-minute evidence:', a.out)


if __name__ == '__main__':
    main()
