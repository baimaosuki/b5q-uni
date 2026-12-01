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

# Reuse the deployed ADT without changing System/Data identities or GPU input.
import struct, subprocess, tomllib
payload_tool = load('native_payload_rebuild', R / 'UniXNU-b5q/scripts/rebuild-b5q-native-payload.py')
esp_tool = load('native_adt_reader', R / 'scripts/b5q-install/package-usb-dma-esp.py')
board = tomllib.loads((R / 'UniXNU-b5q/board.toml').read_text())
with tempfile.TemporaryDirectory(prefix='native-handoff-', dir=W) as td:
    adt = Path(td) / 'kernel.adt'
    subprocess.run(['mcopy', '-i', str(R / 'artifacts/b5q-review25-3-5-release/esp.img'),
                    '::/EFI/UniXNU/Payloads/kernel.macho.adt', str(adt)], check=True)
    before = adt.read_bytes()
    updated = payload_tool.fixups(before, board['payload']['text_fixups'], board['payload']['adt'], board['adt'])
    old = esp_tool.adt_nodes(before); new = esp_tool.adt_nodes(updated)
    assert old.keys() == new.keys()
    for path in old:
        a, b = old[path][2], new[path][2]
        assert a.keys() == b.keys()
        for name in a:
            if (path == '/chosen' and name in ('darwinboot-memory-outside', 'darwinboot-memory-outside-kept','b5q-video-dma-state','b5q-audio-dma-state')) or (path == '/product' and name in ('artwork-display-gamut','ideal-screen-colorspace')):
                continue
            assert a[name] == b[name], (path, name)
    chosen = new['/chosen'][2]; config = board['payload']['adt']
    assert len(chosen['darwinboot-memory-outside']) == 16 * config['owned_memory_outside_ranges']
    expected = b''.join(struct.pack('<QQ', *[int(v, 0) for v in row.split(':')])
                        for row in config['owned_memory_outside_reserved'])
    assert chosen['darwinboot-memory-outside-kept'] == expected
    assert payload_tool.fixups(updated, board['payload']['text_fixups'], config,board['adt']) == updated
    assert len(new['/chosen'][2]['b5q-video-dma-state'])==144
    assert new['/product'][2]['artwork-display-gamut']==b'sRGB\0'
    assert new['/product'][2]['ideal-screen-colorspace']==b'sRGB\0'
    try:
        payload_tool.fixups(before, board['payload']['text_fixups'], board['payload'])
    except KeyError:
        pass
    else:
        raise AssertionError('wrong board nesting accepted')
print('PASS deployed native ADT: current outside ranges, UUID/GPU preservation and idempotence')

import hashlib,subprocess,sys
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
from b5q_display import pair_overlay_trust as pair_overlay,validate_overlay
from b5q_display import overlay_frontend,runtime_source_id
from b5q_display import prepare as prepare_display,runtime_reusable
with tempfile.TemporaryDirectory(prefix='overlay-baseline-',dir=W)as td:
 t=Path(td);tree=R/'UniXNU/out/b5q/macos-27.3-26C5035r/b5q_macos/tree'
 (t/'scripts').mkdir();(t/'scripts/addon-add-dir.py').write_bytes((tree/'scripts/addon-add-dir.py').read_bytes())
 for name in ('AdrenoMetal','GopFramebuffer'):
  destination=t/'drivers'/name;destination.parent.mkdir(parents=True,exist_ok=True)
  subprocess.run(['git','clone','--quiet','--shared',str(tree/'drivers'/name),str(destination)],check=True)
 prepare_display(t)
 addon=R/'artifacts/b5q-mainline-ci-46309736254/runtime/media-addon.bin'
 assert runtime_reusable(t,addon)
 first=runtime_source_id(t);prepare_display(t);assert runtime_source_id(t)==first
 print('PASS clean reused Metal source reaches installed addon identity through idempotent production preparation')
with tempfile.TemporaryDirectory(prefix='overlay-git-root-',dir=W)as td:
 t=Path(td);tree=t/'source';component=tree/'drivers/AdrenoMetal';component.mkdir(parents=True)
 (component/'frontend.mm').write_text('before\n')
 patch=t/'frontend.patch';patch.write_text('diff --git a/frontend.mm b/frontend.mm\n--- a/frontend.mm\n+++ b/frontend.mm\n@@ -1 +1 @@\n-before\n+after\n')
 applied,identity=overlay_frontend(tree,t/'isolated',patch)
 assert (applied/'frontend.mm').read_text()=='after\n'
 assert (component/'frontend.mm').read_text()=='before\n' and identity!=runtime_source_id(tree)
 print('PASS frontend patch really applies inside a nested parent checkout without mutating baseline')
 patch2=t/'bridge.patch';patch2.write_text('diff --git a/frontend.mm b/frontend.mm\n--- a/frontend.mm\n+++ b/frontend.mm\n@@ -1 +1 @@\n-after\n+observed\n')
 chain,_=overlay_frontend(tree,t/'chained',[patch,patch2])
 assert (chain/'frontend.mm').read_text()=='observed\n' and (component/'frontend.mm').read_text()=='before\n'
 print('PASS ordered overlay patches compose without modifying the installed baseline')

with tempfile.TemporaryDirectory(prefix='b5q-overlay2535-')as td:
 t=Path(td);tree=R/'UniXNU/out/b5q/macos-27.3-26C5035r/b5q_macos/tree'
 spec=importlib.util.spec_from_file_location('overlay_addon_codec',R/'UniXNU/scripts/addon-add-dir.py')
 codec=importlib.util.module_from_spec(spec);spec.loader.exec_module(codec)
 from b5q_display import runtime_source_id
 from b5q_codesign import inspect_code_directories
 import struct,copy
 addon=R/'artifacts/b5q-review25-3-4-ci-46422736094/runtime/media-addon.bin'
 name='NativeAdrenoMetal.bundle/Contents/MacOS/NativeAdrenoMetal'
 binaries=[body for n,mode,body in codec.read(addon)if n.endswith('/'+name)]
 assert len(binaries)==1
 exe=t/name;exe.parent.mkdir(parents=True);exe.write_bytes(binaries[0])
 dirs=inspect_code_directories(exe.read_bytes())
 report=dict(passed=True,baseline_metal_source_sha256=runtime_source_id(tree),cdhashes=sorted({d['cdhash']for d in dirs}),
             files={name:dict(bytes=exe.stat().st_size,sha256=hashlib.sha256(exe.read_bytes()).hexdigest())})
 meta=t/'overlay.json';meta.write_text(json.dumps(report))
 trust=t/'trust.bundle';module=struct.pack('<I16sI',2,bytes(16),0);trust.write_bytes(struct.pack('<II',1,8)+module)
 actual=pair_overlay(R/'UniXNU',tree,t,trust)
 assert actual['appended_cdhashes']==report['cdhashes'] and actual['original_trust_modules_unchanged']
 once=trust.read_bytes();assert pair_overlay(R/'UniXNU',tree,t,trust)['appended_cdhashes']==[] and trust.read_bytes()==once
 def reject():
  try:validate_overlay(tree,t)
  except ValueError:return
  raise AssertionError('corrupt overlay accepted')
 bad=copy.deepcopy(report);bad['files']['../outside']=bad['files'].pop(name);meta.write_text(json.dumps(bad));reject()
 meta.write_text(json.dumps(report));raw=bytearray(binaries[0]);raw[4096]^=1;exe.write_bytes(raw);reject()
 bad=copy.deepcopy(report);bad['files'][name]['sha256']=hashlib.sha256(raw).hexdigest();meta.write_text(json.dumps(bad));reject()
 print('PASS actual signed arm64e plugin trust append/idempotence, path/hash and signed-page corruption rejection')
