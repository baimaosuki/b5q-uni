#!/usr/bin/env python3
"""Execute production GOP/UFS helpers and retained Bluetooth persistence."""
from pathlib import Path
import json
import os
import subprocess
import tempfile

R = Path(__file__).resolve().parents[2]
W = Path(os.environ.get('B5Q_GATE_WORK', R / 'artifacts/b5q-mainline-alignment-local')).resolve()
W.mkdir(parents=True, exist_ok=True)
checks = []
with tempfile.TemporaryDirectory(prefix='shared-mainline-', dir=W) as td:
    t = Path(td)
    def host(name, source, *flags, cc='c++'):
        exe = t / name
        subprocess.run([cc, *(['-std=c11'] if cc == 'cc' else ['-std=c++17']), '-O1', '-g',
                        '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined',
                        '-fno-sanitize-recover=all', '-no-pie', *map(str, flags), str(source), '-o', str(exe)], check=True)
        subprocess.run([exe], check=True)
        checks.append(dict(name=name, passed=True))
        print('PASS', name, flush=True)
    gop = R / 'UniXNU/drivers/GopFramebuffer'
    for name in ['snapshot_pin', 'latch_2stage', 'scan_return', 'direct_pipeline_fsm', 'frame_lag_and_timed_present']:
        host('gop-' + name, gop / 'Test' / ('test_' + name + '.cpp'), '-pthread')
    ufs = R / 'UniXNU/drivers/ShengUfs'
    for name in ['CompletionWait', 'TransferPoll']:
        host('ufs-' + name, ufs / 'tests' / (name + '.cpp'))
    bridge = (ufs / 'tests/RootCommandsBridge.cpp').read_text()
    # The host port alone is adapted: compile the board's actual imported
    # headers (including its recorded residual fix), not a duplicate command.
    for name in ['RootDiagnostics.h', 'TransferPoll.h', 'RootTransportLayout.h', 'RootCommands.h']:
        bridge = bridge.replace('"../' + name + '"', '"' + str(R / 'UniXNU-b5q/package/B5qUfs/upstream' / name) + '"')
    bridge = bridge.replace('"../RootQueue.h"', '"' + str(ufs / 'RootQueue.h') + '"')
    (t / 'RootCommandsBridge.cpp').write_text(bridge)
    fixture = t / 'RootCommands.cpp'; fixture.write_bytes((ufs / 'tests/RootCommands.cpp').read_bytes())
    host('ufs-actual-imported-commands', fixture, '-DkIOReturnUnsupported=0xe00002c7u',
         '-Wno-unused-function', '-Wno-unused-variable')
    package = R / 'UniXNU-b5q/package'
    for name, wraps in [('review24-bt-root-keys', ['write', 'renameat']),
                        ('review26-bt-bonds', ['write', 'renameat', 'calloc', 'free'])]:
        host(name, R / 'tests/b5q-ufs' / (name + '.c'), '-pthread', '-DB5Q_BT_KEYS_TEST',
             '-DB5Q_BT_KEY_DIRECTORY="' + str(t / (name + '-keys')) + '"',
             '-I', package, package / 'B5qBtRootKeys.c',
             *['-Wl,--wrap=' + n for n in wraps], cc='cc')
(W / 'shared-mainline-tests.json').write_text(json.dumps(dict(passed=True, hardware_verified=False,
    checks=checks), indent=2) + '\n')

# Exercise the exact Metal format compatibility helper, with support enabled
# and disabled, preserving every unrelated format.
import difflib
patch=(R/'UniXNU-b5q/patches/tools/b5q-sdr-metal-formats.patch').read_text()
body='\n'.join(l[1:]for l in patch.splitlines()if l.startswith('+')and not l.startswith('+++'))
a=body.index('static NSUInteger b5qSdrFormat(');b=body.index('static void b5qPixelFormatSetter(',a)
code='#include <cassert>\n#include <cstdio>\nusing NSUInteger=unsigned long;\n'+body[a:b]+r'''
int main(){for(unsigned f=0;f<1024;f++){
 bool xr=f==550||f==552||f==553||f==554||f==555;
 assert(b5qSdrFormat(f,false)==(xr?80:f));assert(b5qSdrFormat(f,true)==f);
 }puts("PASS production SDR Metal fallback:XR10 only, capability gate, every unrelated format preserved");}
'''
with tempfile.TemporaryDirectory(prefix='metal-sdr-formats-')as td:
 t=Path(td);(t/'test.cpp').write_text(code)
 subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror',str(t/'test.cpp'),'-o',str(t/'test')],check=True)
 subprocess.run([t/'test'],check=True)
