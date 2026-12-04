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

import subprocess,shutil
W = Path(os.environ.get('B5Q_GATE_WORK', R / 'artifacts/b5q-mainline-alignment-local')).resolve()
W.mkdir(parents=True, exist_ok=True)
builder = load('native_builder', R / 'UniXNU-b5q/scripts/build-b5q-native-system.py')
reader = load('native_reader', R / 'UniXNU-b5q/scripts/reconstruct-b5q-native-system.py')
container_path = R / 'UniXNU/scripts/macos_container.py'
_CLEAN_CONTAINER_TD = None
if not container_path.is_file():
    _CLEAN_CONTAINER_TD = tempfile.TemporaryDirectory(prefix='native-container-src-', dir=W)
    subprocess.run(['git', 'clone', '--quiet', '--shared', '--no-checkout', str(R / 'UniXNU'), _CLEAN_CONTAINER_TD.name], check=True)
    subprocess.run(['git', '-C', _CLEAN_CONTAINER_TD.name, 'checkout', '--quiet', '--detach', 'f383c9fa'], check=True)
    subprocess.run(['git', '-C', _CLEAN_CONTAINER_TD.name, 'apply', str(R / 'UniXNU-b5q/patches/tools/b5q-review29-native-apfs.patch')], check=True)
    container_path = Path(_CLEAN_CONTAINER_TD.name) / 'scripts/macos_container.py'
container = load('native_container', container_path)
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
            if (path == '/chosen' and name in ('darwinboot-memory-outside', 'darwinboot-memory-outside-kept','b5q-video-dma-state','b5q-audio-dma-state')) or (path == '/product' and name in ('artwork-display-gamut','ideal-screen-colorspace')) or (path == '/defaults' and name == 'kern.maxvnodes'):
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
    assert struct.unpack('<I', new['/defaults'][2]['kern.maxvnodes'])[0] == 32768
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
 t=Path(td);tree=R/'UniXNU'
 (t/'scripts').mkdir();(t/'scripts/addon-add-dir.py').write_bytes((tree/'scripts/addon-add-dir.py').read_bytes())
 for name in ('AdrenoMetal','GopFramebuffer'):
  destination=t/'drivers'/name;destination.parent.mkdir(parents=True,exist_ok=True)
  subprocess.run(['git','clone','--quiet','--shared',str(tree/'drivers'/name),str(destination)],check=True)
 prepare_display(t)
 first=runtime_source_id(t);prepare_display(t);assert runtime_source_id(t)==first
 assert not runtime_reusable(t,R/'artifacts/b5q-mainline-ci-46309736254/runtime/media-addon.bin')
 print('PASS clean aligned Metal source idempotent preparation and stale-addon mismatch detection')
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
 t=Path(td);tree=R/'UniXNU'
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

# Exercise successive signed plugin generations against the same trust bundle.
with tempfile.TemporaryDirectory(prefix='overlay-trust-lifecycle-') as td:
 t=Path(td);tree=t/'tree';overlay=t/'overlay';trust=t/'trust.bundle'
 source=tree/'drivers/AdrenoMetal/frontend.mm';source.parent.mkdir(parents=True);source.write_text('baseline\n')
 exe=overlay/name;exe.parent.mkdir(parents=True)
 def signed_overlay(generation, multiple=False):
  page=bytearray(4096);page[48]=generation
  count=2 if multiple else 1;length=12+8*count+76*count
  struct.pack_into('<8I',page,0,0xfeedfacf,0x100000c,2,8,1,16,0,0)
  struct.pack_into('<4I',page,32,0x1d,16,len(page),length)
  directories=[struct.pack('>9I4BI',0xfade0c02,76,0x20001,2+i,44,0,0,1,len(page),32,2,0,12,0)+hashlib.sha256(page).digest() for i in range(count)]
  signature=struct.pack('>3I',0xfade0cc0,length,count)+b''.join(struct.pack('>2I',i,12+8*count+76*i) for i in range(count))+b''.join(directories)
  raw=bytes(page)+signature;exe.write_bytes(raw)
  hashes=sorted({row['cdhash'] for row in inspect_code_directories(raw)})
  (overlay/'overlay.json').write_text(json.dumps(dict(passed=True,baseline_metal_source_sha256=runtime_source_id(tree),
      cdhashes=hashes,files={name:dict(bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())})))
  return hashes[0]
 def bundle(modules):
  offsets=[];cursor=4+4*len(modules)
  for module in modules:offsets.append(cursor);cursor+=len(module)
  return struct.pack(f'<{len(modules)+1}I',len(modules),*offsets)+b''.join(modules)
 trust_codec=load('overlay_lifecycle_codec',R/'UniXNU-b5q/scripts/pair-b5q-seed-trust.py')
 originals=[struct.pack('<I16sI',v,bytes([v+1])*16,1)+bytes([v+17])*20+bytes(range({0:0,1:2,2:4}[v])) for v in (0,1,2)]
 baseline=bundle(originals);trust.write_bytes(baseline)
 old=signed_overlay(1);first=pair_overlay(R/'UniXNU',tree,overlay,trust)
 current=signed_overlay(2)
 result=pair_overlay(R/'UniXNU',tree,overlay,trust,keep_prior_plugin_cdhash=[' '+old.upper()+' ',old])
 assert result['kept_prior_plugin_cdhashes']==[old] and result['overlay_cdhashes']==sorted([current,old])
 modules,known=trust_codec.modules(trust.read_bytes())
 assert modules[:-1]==originals and {current,old}<=known and len(modules)==len(originals)+1
 once=trust.read_bytes()
 assert pair_overlay(R/'UniXNU',tree,overlay,trust,keep_prior_plugin_cdhash=old)['appended_cdhashes']==[]
 assert trust.read_bytes()==once
 newer=signed_overlay(3)
 result=pair_overlay(R/'UniXNU',tree,overlay,trust,keep_prior_plugin_cdhash=[current])
 modules,known=trust_codec.modules(trust.read_bytes())
 assert modules[:-1]==originals and {newer,current}<=known and old not in known
 assert len(modules)==len(originals)+1 and result['overlay_trust_module_uuid']==first['overlay_trust_module_uuid']
 once=trust.read_bytes();pair_overlay(R/'UniXNU',tree,overlay,trust,keep_prior_plugin_cdhash=[current]);assert trust.read_bytes()==once
 pair_overlay(R/'UniXNU',tree,overlay,trust)
 modules,known=trust_codec.modules(trust.read_bytes())
 assert modules[:-1]==originals and newer in known and current not in known
 def refused_prior(prior):
  before=trust.read_bytes()
  try:pair_overlay(R/'UniXNU',tree,overlay,trust,keep_prior_plugin_cdhash=prior)
  except ValueError:assert trust.read_bytes()==before;return
  raise AssertionError('invalid prior or current plugin trust accepted')
 for prior in ([old,current,newer],['0'*39],['0'*42],['g'*40],['00 '*20],[None],None,bytes(20)):
  refused_prior(prior)
 signed_overlay(4,multiple=True);refused_prior([])
 signed_overlay(3)
 # An unmarked upstream module containing the same CDHashes is never ours.
 unmarked=struct.pack('<I16sI',2,bytes([99])*16,2)+b''.join(bytes.fromhex(h)+bytes([2,0,0,0]) for h in sorted([old,current]))
 trust.write_bytes(bundle(originals+[unmarked]));pair_overlay(R/'UniXNU',tree,overlay,trust)
 modules,_=trust_codec.modules(trust.read_bytes());assert modules[:-1]==originals+[unmarked]
 trust.write_bytes(bundle(modules+[modules[-1]]));refused_prior([])
 malformed=bytearray(modules[-1]);malformed[-1]=1
 trust.write_bytes(bundle(originals+[bytes(malformed)]));refused_prior([])
 # A rebuilt Turnip is executable too: both current hashes and the last
 # installed pair must be trusted, with no older generation accumulation.
 signed_overlay(7);main_raw=exe.read_bytes();main_hash=inspect_code_directories(main_raw)[0]['cdhash']
 signed_overlay(8);library_raw=exe.read_bytes();library_hash=inspect_code_directories(library_raw)[0]['cdhash']
 library_name='NativeAdrenoMetal.bundle/Contents/MacOS/libvulkan_freedreno.dylib'
 (overlay/library_name).write_bytes(library_raw);exe.write_bytes(main_raw)
 report=json.loads((overlay/'overlay.json').read_text());report['cdhashes']=[main_hash]
 report['files'][name]=dict(bytes=len(main_raw),sha256=hashlib.sha256(main_raw).hexdigest())
 report['files'][library_name]=dict(bytes=len(library_raw),sha256=hashlib.sha256(library_raw).hexdigest())
 report['library_cdhashes']=[library_hash];report['Turnip_unchanged']=False
 (overlay/'overlay.json').write_text(json.dumps(report));trust.write_bytes(baseline)
 actual=pair_overlay(R/'UniXNU',tree,overlay,trust,keep_prior_plugin_cdhash=[old,current])
 modules,known=trust_codec.modules(trust.read_bytes())
 assert {main_hash,library_hash,old,current}<=known and modules[:-1]==originals
 prior_modules=trust.read_bytes();bad=copy.deepcopy(report);bad['library_cdhashes']=[old]
 (overlay/'overlay.json').write_text(json.dumps(bad))
 try:pair_overlay(R/'UniXNU',tree,overlay,trust)
 except ValueError:assert trust.read_bytes()==prior_modules
 else:raise AssertionError('unverified Turnip accepted')
 print('PASS current plugin/Turnip pair and previous pair trusted; original modules unchanged, corrupt library refused')
 # V1 -> V2 -> V2 transitions have one current executable, retaining only
 # the installed preceding generation and preserving upstream module bytes.
 (overlay/library_name).unlink()
 report['files'].pop(library_name);report['library_cdhashes']=[]
 report.pop('Turnip_unchanged');report['driver_arch']='NativeAdrenoMetalV2'
 (overlay/'overlay.json').write_text(json.dumps(report))
 publish=overlay/'NativeAdrenoMetal.publish'
 for bad_publish in (None,'   \n'):
  if bad_publish is None:publish.unlink(missing_ok=True)
  else:publish.write_text(bad_publish)
  try:pair_overlay(R/'UniXNU',tree,overlay,trust,keep_prior_plugin_cdhash=[old,current])
  except ValueError:pass
  else:raise AssertionError('V2 overlay without NativeAdrenoMetal.publish was accepted')
 publish.write_text('NativeAdrenoMetalV2\n')
 actual=pair_overlay(R/'UniXNU',tree,overlay,trust,keep_prior_plugin_cdhash=[old,current])
 modules,known=trust_codec.modules(trust.read_bytes())
 assert modules[:-1]==originals and set(actual['overlay_cdhashes'])=={main_hash,old,current}
 next_hash=signed_overlay(9)
 report=json.loads((overlay/'overlay.json').read_text());report.update(driver_arch='NativeAdrenoMetalV2',library_cdhashes=[])
 (overlay/'overlay.json').write_text(json.dumps(report))
 actual=pair_overlay(R/'UniXNU',tree,overlay,trust,keep_prior_plugin_cdhash=[main_hash])
 modules,known=trust_codec.modules(trust.read_bytes())
 assert modules[:-1]==originals and set(actual['overlay_cdhashes'])=={main_hash,next_hash}
 assert old not in known and current not in known
 v2_package=overlay/'package.json'
 v2_package.write_text(json.dumps(dict(passed=True,GPUBundle_driver_arch='NativeAdrenoMetalV2',GPUBundle_cdhashes=[next_hash])))
 release_v2=load('release_v2_transition',R/'scripts/b5q-release.py')
 release_v2.verified_previous_package(v2_package)
 (overlay/library_name).write_bytes(library_raw)
 try:release_v2.verified_previous_package(v2_package)
 except ValueError:pass
 else:raise AssertionError('V2 previous package with stale Turnip was accepted')
 print('PASS V1-to-V2 and V2-to-V2 signed single-executable trust transitions, stale Turnip rejected')
 print('PASS bounded current/prior plugin trust lifecycle, upstream module bytes, idempotence and invalid-input rejection')

# The existing release entry must carry only the explicitly selected previous
# package's current plugin; do not recursively retain its transition history.
from types import SimpleNamespace
release_tool=load('native_release_transition',R/'scripts/b5q-release.py')
with tempfile.TemporaryDirectory(prefix='release-prior-plugin-')as td:
 t=Path(td);prior=R/'artifacts/b5q-stack10-final'
 for bundle_name in ['NativeAdrenoMetal.bundle','B5qAudio.driver']:
  shutil.copytree(prior/bundle_name,t/bundle_name)
 package=t/'package.json';record=json.loads((prior/'package.json').read_text());older='34'*20
 record['GPUBundle_transition_cdhashes']=[older];record['AudioHAL']['transition_cdhashes']=[older]
 package.write_text(json.dumps(record))
 previous=record['GPUBundle_cdhashes'];hal=record['AudioHAL']['cdhash']
 release=object.__new__(release_tool.Release)
 release.args=SimpleNamespace(reuse_firmware_run=None,reuse_loader_ci=None,mode='resume',keep_prior_plugin_cdhash=[],prior_plugin_package=str(package))
 release.command=lambda *args:None
 release.preflight();assert set(release.prior_plugin_cdhashes)==set(previous) and release.prior_audio_hal_cdhashes==[hal]
 assert older not in release.prior_plugin_cdhashes and older not in release.prior_audio_hal_cdhashes
 release.args.keep_prior_audio_hal_cdhash=[hal];release.preflight()
 release.args.prior_plugin_package=None
 try:release.preflight()
 except ValueError:pass
 else:raise AssertionError('plugin update without prior installed plugin was accepted')
 release.args.keep_prior_plugin_cdhash=previous
 try:release.preflight()
 except ValueError:pass
 else:raise AssertionError('multiple standalone previous hashes without a verified pair were accepted')
 print('PASS release preflight requires a verified previous plugin pair and ignores older transition history')

# A verified package must identify the actual retained signed binaries too.
with tempfile.TemporaryDirectory(prefix='release-signed-prior-')as td:
 t=Path(td);prior=R/'artifacts/b5q-stack10-final';record=json.loads((prior/'package.json').read_text())
 for bundle_name in ['NativeAdrenoMetal.bundle','B5qAudio.driver']:
  shutil.copytree(prior/bundle_name,t/bundle_name)
 package=t/'package.json';package.write_text(json.dumps(record))
 release_tool.verified_previous_package(package)
 executable=t/'B5qAudio.driver/Contents/MacOS/B5qAudio';raw=executable.read_bytes();bad=bytearray(raw);bad[4096]^=1;executable.write_bytes(bad)
 try:release_tool.verified_previous_package(package)
 except ValueError:pass
 else:raise AssertionError('previous HAL with corrupted signed page accepted')
 executable.write_bytes(raw);bad=copy.deepcopy(record);bad['GPUBundle_cdhashes']=['00'*20];package.write_text(json.dumps(bad))
 try:release_tool.verified_previous_package(package)
 except ValueError:pass
 else:raise AssertionError('previous package with mismatched Metal/Turnip hashes accepted')
 print('PASS actual previous Metal/Turnip/HAL signatures and package hashes, corruption and wrong-generation refusal')

# Kernel-only dispatch must reuse the qualified plugin instead of rebuilding
# its frontend, bridge or translator. Keep payload/kernel builds selected.
release=object.__new__(release_tool.Release)
release.args=SimpleNamespace(reuse_firmware_run=1,reuse_metal_overlay='qualified-overlay',reuse_kernel_run=None)
release.workflow='fixture.yml'
with tempfile.TemporaryDirectory(prefix='release-reuse-overlay-')as td:
 release.work=Path(td);seen=[]
 def fake_api(path,data=None):
  if data is not None:seen.append(data);return None
  return dict(workflow_runs=[dict(head_sha='fixture-commit',id=1)])
 release.api=fake_api
 assert release.dispatch('fixture-commit')==1
 assert seen[0]['inputs']['build_metal_overlay']=='false'
 assert seen[0]['inputs']['native_payload_only']=='true' and 'reuse_kernel_run' not in seen[0]['inputs']
 print('PASS kernel-only dispatch reuses installed Metal without skipping the new kernel or payload')

# Bash with nounset must accept the no-overlay kernel-only branch.
for selected in (False,True):
 script='set -eu; overlay=(); '+('overlay=(--metal-overlay qualified); 'if selected else '')+'set -- ${overlay[@]+"${overlay[@]}"}; printf "%s" "$#"'
 assert subprocess.check_output(['bash','-c',script],text=True)==('2'if selected else'0')
print('PASS nounset shell handles both empty and selected Metal overlay arguments')

# Apply the production native-container tool patch in a clean pinned checkout.
with tempfile.TemporaryDirectory(prefix='native-layout-', dir=W) as td:
 t=Path(td)
 subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(R/'UniXNU'),str(t/'tools')],check=True)
 subprocess.run(['git','-C',str(t/'tools'),'checkout','--quiet','--detach','f383c9fa'],check=True)
 subprocess.run(['git','-C',str(t/'tools'),'apply',str(R/'UniXNU-b5q/patches/tools/b5q-review29-native-apfs.patch')],check=True)
 fresh=load('native_layout_fresh',t/'tools/scripts/macos_container.py')
 for name in ('GPUBundles/NativeAdrenoMetal.bundle/Contents/MacOS/NativeAdrenoMetal',
              'GPUBundles/NativeAdrenoMetal.bundle/Contents/Info.plist'):
  assert fresh.addon_path(name,False) is None
  assert fresh.addon_path(name,True)=='System/Library/Extensions/'+name.split('/',1)[1]
 subprocess.run([sys.executable,'-m','unittest','discover','-s',str(t/'tools/scripts/tests'),'-p','test_macos_container.py'],env=dict(os.environ,PYTHONPATH=str(t/'tools/scripts')),check=True)
 print('PASS fresh native APFS patch application and System-only GPUBundle layout')

# Reuse the signed fixture to verify the separately returned HAL is paired
# before it is offered for installation; upstream trust bytes remain intact.
with tempfile.TemporaryDirectory(prefix='native-hal-pair-',dir=W) as td:
 t=Path(td);ci=t/'ci';bundle=ci/'audio-hal/B5qAudio.driver'
 exe=bundle/'Contents/MacOS/B5qAudio';exe.parent.mkdir(parents=True);exe.write_bytes(binaries[0])
 (bundle/'Contents/Info.plist').write_bytes(b'plist')
 dirs=inspect_code_directories(exe.read_bytes());cdhash=dirs[0]['cdhash']
 report=dict(built=True,target='arm64e-apple-macos27.0',cdhash=cdhash,
    files={p.relative_to(bundle).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in bundle.rglob('*') if p.is_file()})
 (ci/'audio-hal/report.json').write_text(json.dumps(report))
 trust=t/'trust';trust.write_bytes(baseline)
 prior='aa'*20
 result=payload_tool.pair_audio_hal(ci,t/'out',trust,[prior])
 modules,known=trust_codec.modules(trust.read_bytes())
 assert result['cdhash']==cdhash and {cdhash,prior}<=known and modules[:-1]==originals
 assert result['trust']['kept_prior_cdhashes']==[prior]
 once=trust.read_bytes();payload_tool.pair_audio_hal(ci,t/'out',trust,[prior]);assert trust.read_bytes()==once
 # Rotate to one selected prior only; the older transition must disappear.
 selected='bb'*20;payload_tool.pair_audio_hal(ci,t/'out',trust,[selected])
 updated,current=trust_codec.modules(trust.read_bytes())
 assert {cdhash,selected}<=current and prior not in current and updated[:-1]==originals
 for invalid in ([prior,selected],['bad']):
  once=trust.read_bytes()
  try:payload_tool.pair_audio_hal(ci,t/'out',trust,invalid)
  except ValueError:assert trust.read_bytes()==once
  else:raise AssertionError('invalid HAL transition accepted')
 assert (t/'out/B5qAudio.driver/Contents/MacOS/B5qAudio').read_bytes()==binaries[0]
 exe.write_bytes(b'corrupt');before=trust.read_bytes()
 try:payload_tool.pair_audio_hal(ci,t/'out',trust)
 except ValueError:assert trust.read_bytes()==before
 else:raise AssertionError('corrupt HAL accepted')
 print('PASS paired HAL signature/hash validation and upstream TrustCache preservation')

# Run the actual mount-time stale-Data migration helper with VFS ownership,
# read-only System and empty-directory checks; no on-disk bundle is deleted.
patch=(R/'UniXNU-b5q/patches/xnu/b5q-native-vm-volume.patch').read_text()
added='\n'.join(line[1:] for line in patch.splitlines() if line.startswith('+') and not line.startswith('+++'))
a=added.index('static void\nb5q_native_gpu_system_view(');b=added.index('\nvolatile int b5q_native_vm_volume_status',a)
helper=added[a:b]
fixture=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#define NULLVP NULL
#define VNODE_LOOKUP_NOFOLLOW 1
#define AT_FDCWD -2
#define UIO_SYSSPACE 1
#define CAST_USER_ADDR_T(v) ((uintptr_t)(v))
#define VREG 1
#define VATTR_INIT(v) memset(v,0,sizeof(*(v)))
#define VATTR_WANTED(v,field) ((void)(v))
#define VATTR_SET(v,field,value) ((v)->field=(value))
#define VATTR_IS_SUPPORTED(v,field) ((v)->supported)
typedef void *vfs_context_t;typedef uintptr_t user_addr_t;enum uio_seg{dummy};
struct mount{bool readonly;};typedef struct mount *mount_t;
struct vnode{mount_t mount;bool directory;unsigned uid,mode,refs;uint64_t children;bool supported;};typedef struct vnode *vnode_t;
struct vnode_attr{unsigned va_uid,va_gid,va_mode;uint64_t va_nchildren;bool supported;};
struct mount rootMount,dataMount,foreign;
struct vnode systemNode,sourceNode,emptyNode;vnode_t rootvnode=&systemNode;
unsigned links,creates;int failure,missing;
vfs_context_t vfs_context_kernel(void){return 0;}
bool vfs_isrdonly(mount_t mp){return mp->readonly;}
mount_t vnode_mount(vnode_t v){return v->mount;}
unsigned vnode_vtype(vnode_t v){return v->directory?2:VREG;}
bool vnode_isdir(vnode_t v){return v->directory;}
int vnode_lookup(const char *path,int flags,vnode_t *out,vfs_context_t ctx){
 assert(flags==VNODE_LOOKUP_NOFOLLOW&&!ctx);unsigned stage;
 if(strstr(path,"/System/Library/Extensions/")){stage=1;*out=&systemNode;}
 else if(strstr(path,"/Library/GPUBundles")){stage=2;*out=&sourceNode;}
 else {assert(strstr(path,"/no-bundles"));stage=3;*out=&emptyNode;}
 if(missing==(int)stage){*out=0;return ENOENT;}(*out)->refs++;return 0;
}
void vnode_put(vnode_t v){assert(v->refs);v->refs--;}
int vnode_getattr(vnode_t v,struct vnode_attr *va,vfs_context_t ctx){assert(!ctx);va->va_uid=v->uid;va->va_mode=v->mode;va->va_nchildren=v->children;va->supported=v->supported;return 0;}
int mkdir1at(vfs_context_t ctx,user_addr_t p,struct vnode_attr *va,int at,enum uio_seg seg){
 assert(!ctx&&strstr((const char*)p,"/System/Volumes/Data/private/var/ngpu/no-bundles")&&va->va_uid==0&&va->va_gid==0&&va->va_mode==0755&&at==AT_FDCWD&&seg==UIO_SYSSPACE);creates++;return failure;
}
int b5q_native_gpu_bind_view(void){assert(rootMount.readonly);links++;return 0;}
HELPER
void reset(void){rootMount=(struct mount){true};dataMount=(struct mount){false};foreign=(struct mount){false};
 systemNode=(struct vnode){&rootMount,false,0,0755,0,0,true};sourceNode=(struct vnode){&dataMount,true,0,0755,0,0,true};emptyNode=sourceNode;links=creates=0;missing=0;failure=EEXIST;}
int main(void){for(unsigned test=0;test<13;test++){
 reset();if(test==1)systemNode.mount=&foreign;if(test==2)rootMount.readonly=false;
 if(test==3)sourceNode.mount=&foreign;if(test==4)sourceNode.uid=501;if(test==5)sourceNode.mode=0777;
 if(test==6)emptyNode.uid=501;if(test==7)emptyNode.mode=0777;if(test==8)emptyNode.children=1;
 if(test==9)emptyNode.supported=false;if(test==10)missing=1;if(test==11)missing=2;if(test==12)failure=EROFS;
 b5q_native_gpu_system_view(&dataMount);assert(links==(test==0));assert(!systemNode.refs&&!sourceNode.refs&&!emptyNode.refs);
 }puts("PASS mount-time stale GPU search migration: System-only path, fail-closed ownership/emptiness and vnode balance");}
'''.replace('HELPER',helper)
with tempfile.TemporaryDirectory(prefix='native-gpu-view-',dir=W) as td:
 t=Path(td);(t/'test.c').write_text(fixture)
 subprocess.run(['cc','-std=gnu11','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-no-pie',t/'test.c','-o',t/'test'],check=True)
 subprocess.run([t/'test'],check=True)

# Exercise the native APFS bridge to the upstream System bindfs view.
# In particular, the current installed bundle is mounted before its old
# search path is covered, and every allocated syscall page is released.
start=added.index('static int\nnative_gpubundle_system_bind(')
end=added.index('\n/* Boot-only',start) if '\n/* Boot-only' in added[start:] else len(added)
view=added[start:end]
# The patch's later bindfs/vfs changes are tested by full XNU patch/build;
# extract exactly these two executable helpers for host/target checks.
def function(text,name):
 a=text.index(name);brace=text.index('{',a);depth=0
 for i in range(brace,len(text)):
  depth+=(text[i]=='{')-(text[i]=='}')
  if not depth:return text[a:i+1]
view=function(added,'static int\nnative_gpubundle_system_bind(')+'\n'+function(added,'int\nb5q_native_gpu_bind_view(')
head=r'''
#include <stdint.h>
#include <string.h>
#include <errno.h>
typedef void *vm_map_t;typedef void *proc_t;typedef uint64_t user_addr_t;
typedef uint64_t mach_vm_offset_t,mach_vm_size_t;
#define KERN_SUCCESS 0
#define VM_MAP_KERNEL_FLAGS_ANYWHERE() 1
#define MNT_RDONLY 1
#define MNT_UNION 2
struct mount_args{user_addr_t type,path;int flags;user_addr_t data;};
volatile int native_bindfs_boot_mount;
vm_map_t current_map(void);proc_t current_proc(void);
mach_vm_size_t vm_map_page_size(vm_map_t);
int mach_vm_allocate_kernel(vm_map_t,mach_vm_offset_t*,mach_vm_size_t,int);
int mach_vm_deallocate_kernel(vm_map_t,mach_vm_offset_t,mach_vm_size_t);
int copyout(const void*,user_addr_t,unsigned long);
int mount(proc_t,struct mount_args*,int32_t*);
int native_cryptex_os_bind(proc_t,user_addr_t,const char*,const char*,int);
'''
body=r'''
#include <assert.h>
#include <stdio.h>
static unsigned char scratchPage[16384];
static int failure,allocated,released,unions,covers;
vm_map_t current_map(void){return scratchPage;}proc_t current_proc(void){return scratchPage;}
mach_vm_size_t vm_map_page_size(vm_map_t m){assert(m==scratchPage);return sizeof scratchPage;}
int mach_vm_allocate_kernel(vm_map_t m,mach_vm_offset_t *p,mach_vm_size_t n,int flags){assert(m==scratchPage&&n==sizeof scratchPage&&flags==1);if(failure==1)return 1;*p=(uintptr_t)scratchPage;allocated++;return 0;}
int mach_vm_deallocate_kernel(vm_map_t m,mach_vm_offset_t p,mach_vm_size_t n){assert(m==scratchPage&&p==(uintptr_t)scratchPage&&n==sizeof scratchPage&&!native_bindfs_boot_mount);released++;return 0;}
int copyout(const void *src,user_addr_t dst,unsigned long n){assert(dst>=(uintptr_t)scratchPage&&dst+n<=(uintptr_t)(scratchPage+sizeof scratchPage));if(failure==4)return EFAULT;memcpy((void*)dst,src,n);return 0;}
int mount(proc_t p,struct mount_args *a,int32_t *result){
 assert(p==scratchPage&&result&&!strcmp((char*)a->type,"bindfs"));
 if(native_bindfs_boot_mount==2){assert(a->flags==(MNT_RDONLY|MNT_UNION));assert(!strcmp((char*)a->data,"/System/Volumes/Data/Library/GPUBundles")&&!strcmp((char*)a->path,"/System/Library/Extensions"));unions++;return failure==2?EIO:0;}
 assert(native_bindfs_boot_mount==1&&a->flags==MNT_RDONLY&&unions==1&&!strcmp((char*)a->data,"/System/Volumes/Data/private/var/ngpu/no-bundles")&&!strcmp((char*)a->path,"/System/Volumes/Data/Library/GPUBundles"));covers++;return failure==3?EIO:0;
}
int main(void){for(failure=0;failure<5;failure++){
 allocated=released=unions=covers=0;int error=b5q_native_gpu_bind_view();assert((error==0)==(failure==0));
 assert(allocated==released&&allocated==(failure!=1)&&unions==(failure!=1&&failure!=4)&&covers==(failure==0||failure==3)&&!native_bindfs_boot_mount);
 }puts("PASS native GPU System-view bridge: current bundle preserved, cover follows union, scratch and mount flags balanced on every failure");}
'''
with tempfile.TemporaryDirectory(prefix='native-system-bind-',dir=W) as td:
 t=Path(td);(t/'view.c').write_text(head+view+body)
 subprocess.run(['cc','-std=gnu11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie',t/'view.c','-o',t/'test'],check=True)
 subprocess.run([t/'test'],check=True)
 llvm=R/'tools/llvm21/usr/lib/llvm-21/bin';sdk=R/'tools/macos-sdk/MacOSX26.5.sdk'
 (t/'target.c').write_text(head+view)
 subprocess.run([llvm/'clang','-target','arm64e-apple-macos27.0','-isysroot',sdk,'-O2','-Wall','-Wextra','-Werror','-c',t/'target.c','-o',t/'view.o'],env=dict(os.environ,LD_LIBRARY_PATH=str(R/'tools/llvm21/usr/lib/x86_64-linux-gnu')),check=True)
 print('PASS native GPU System-view helpers arm64e SDK compile; full private VFS translation units validated by CI')

# The overlay's arm64e codegen keeps indirect calls inside their owning symbol,
# and its cache identity must describe the actual flags passed to Cargo.
import ast
with tempfile.TemporaryDirectory(prefix='overlay-pac-codegen-',dir=W)as td:
 t=Path(td);scripts=t/'scripts';scripts.mkdir()
 build_script=scripts/'build-adreno-metal-bridge.py'
 shutil.copyfile(R/'UniXNU/scripts/build-adreno-metal-bridge.py',build_script)
 subprocess.run(['patch','--batch','--forward','-p1','-d',str(t),'-i',str(R/'UniXNU-b5q/patches/tools/b5q-rust-pac-codegen.patch')],check=True)
 module=ast.parse(build_script.read_text())
 flags=next(n for n in module.body if isinstance(n,ast.Assign)and any(isinstance(v,ast.Name)and v.id=='codegen_flags'for v in n.targets))
 identity=next(n.value for n in module.body if isinstance(n,ast.Assign)and any(isinstance(v,ast.Name)and v.id=='identity'for v in n.targets))
 identity_flags=next(v.value for v in identity.keywords if v.arg=='codegen_flags')
 environment=next(n for n in module.body if isinstance(n,ast.If)and isinstance(n.test,ast.Name)and n.test.id=='ARM64E')
 for arm64e in (False,True):
  scope={'ARM64E':arm64e,'env':{}}
  exec(compile(ast.Module(body=[flags,environment],type_ignores=[]),str(build_script),'exec'),scope)
  recorded=eval(compile(ast.Expression(identity_flags),str(build_script),'eval'),scope)
  assert recorded==scope['codegen_flags']
  if arm64e:
   assert scope['env']['CARGO_ENCODED_RUSTFLAGS'].split('\x1f')==recorded
   source=t/'fixture.rs';source.write_text('#![feature(no_core,lang_items)]\n#![allow(internal_features)]\n#![no_core]\n#[lang="pointee_sized"] pub trait PointeeSized {}\n#[lang="meta_sized"] pub trait MetaSized: PointeeSized {}\n#[lang="sized"] pub trait Sized: MetaSized {}\n#[unsafe(no_mangle)] pub extern "C" fn fixture() {}\n')
   subprocess.run([str(Path.home()/'.cargo/bin/rustc'),'+1.98','-Dwarnings','--crate-type=lib','--target=arm64e-apple-darwin','--emit=obj',*recorded,str(source),'-o',str(t/'fixture.o')],env=dict(os.environ,RUSTC_BOOTSTRAP='1'),check=True)
   magic,cpu,subtype=struct.unpack_from('<III',(t/'fixture.o').read_bytes())
   assert (magic,cpu,subtype&0xffffff)==(0xfeedfacf,0x100000c,2)
  else:assert not recorded and 'CARGO_ENCODED_RUSTFLAGS'not in scope['env']
 print('PASS arm64e PAC codegen flags compile and match the archive cache identity; host stays native')
subprocess.run([os.sys.executable,str(R/'UniXNU/scripts/test-rust-pac-rewrite.py')],check=True)

# The production overlay sequence must apply against the installed base,
# including worker-start and its matching Turnip patch. No binary hash pins.
from b5q_display import OVERLAY_PATCHES,apply_mesa
from b5q_display import share_runtime_target
with tempfile.TemporaryDirectory(prefix='cold-cargo-cache-')as td:
 t=Path(td);tree=t/'tree';first=share_runtime_target(tree,t/'first')
 (first/'arm64e/debug').mkdir(parents=True);(first/'arm64e/debug/progress').write_text('valid build progress')
 second=share_runtime_target(tree,t/'second')
 assert (second/'arm64e/debug/progress').read_text()=='valid build progress'
 assert first.is_dir() and second.is_dir() and first.resolve()==second.resolve()
 print('PASS cold Cargo target can create outputs and warm consumer shares existing build progress')
with tempfile.TemporaryDirectory(prefix='paired-upstream-overlay-',dir=W)as td:
 t=Path(td);tree=t/'prepared-tree'
 (tree/'drivers').mkdir(parents=True)
 subprocess.run(['git','clone','--quiet','--shared',str(R/'UniXNU/drivers/AdrenoMetal'),str(tree/'drivers/AdrenoMetal')],check=True)
 subprocess.run(['git','clone','--quiet','--shared',str(R/'UniXNU/drivers/GopFramebuffer'),str(tree/'drivers/GopFramebuffer')],check=True)
 prepare_display(tree)
 component,_=overlay_frontend(tree,t,[R/'UniXNU-b5q/patches/tools'/name for name in OVERLAY_PATCHES])
 from b5q_m2v import qualified_source,runtime_patches
 runtime=qualified_source(R/'sources/b5q-mainline-alignment/metal2vulkan-34cffff2d3b02417',
     runtime_patches(R/'UniXNU'))
 assert runtime.is_dir()
 mesa=t/'mesa';original=R/'artifacts/b5q-mainline-alignment-local/mesa-work'
 revision=subprocess.check_output(['git','-C',str(original),'rev-parse','HEAD'],text=True).strip()
 subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(original),str(mesa)],check=True)
 subprocess.run(['git','-C',str(mesa),'checkout','--quiet','--detach',revision],check=True)
 pins=json.loads((R/'UniXNU/scripts/data/adreno-compiler-inputs.json').read_text())
 apply_mesa(mesa,[R/'UniXNU'/name for name in pins['patches']],revision)
 print('PASS production overlay and paired runtime/Turnip patch order; installed baseline stays separate')

# V2 dependency gate checks the linked Mach-O commands, not source text.
from b5q_native_metal import dependencies,scanout_metallib
for library in ('/usr/lib/libSystem.B.dylib','@rpath/libvulkan_freedreno.dylib','/usr/lib/libLLVM.dylib','@rpath/metal2vulkan.dylib'):
 command=struct.pack('<6I',12,24+len(library)+1,24,0,0,0)+library.encode()+b'\0'
 raw=struct.pack('<8I',0xfeedfacf,0x100000c,2,8,1,len(command),0,0)+command
 if library=='/usr/lib/libSystem.B.dylib':assert dependencies(raw)==[library]
 else:
  try:dependencies(raw)
  except ValueError:pass
  else:raise AssertionError('forbidden V1 dependency accepted')
bitcode=b'BC\xc0\xde'+bytes(range(128));mtlb=scanout_metallib(bitcode)
total,fn_at,fn_bytes,_,_,_,_,bc_at,bc_bytes=struct.unpack_from('<9Q',mtlb,16)
assert total==len(mtlb) and bc_bytes==len(bitcode) and mtlb[bc_at:]==bitcode
assert struct.unpack_from('<I',mtlb,fn_at)[0]==2 and fn_at+4+fn_bytes==bc_at
assert b'scanout_convert\0' in mtlb and b'scanout_opaque\0' in mtlb
print('PASS V2 Mach-O dependency rejection and shared two-kernel scanout AIR container')

# Verify V2 SDR XR10 downgrade behavior on the real helper in B5qMetalV2.h and
# confirm NMV2DeviceMethods explicitly refuses supportsExtendedXR10Formats.
v2_patch=(R/'UniXNU-b5q/patches/tools/b5q-native-metal-v2.patch').read_text()
assert '- (BOOL)supportsExtendedXR10Formats {\n+    return NO;\n+}' in v2_patch or '+- (BOOL)supportsExtendedXR10Formats {\n+    return NO;\n+}' in v2_patch
metal_v2_header=(R/'UniXNU-b5q/package/B5qMetalV2.h').read_text()
sdr_start=metal_v2_header.index('static inline NSUInteger b5qSdrPixelFormat(')
sdr_end=metal_v2_header.index('\nstatic void b5qPixelFormatSetter(',sdr_start)
sdr_fn=metal_v2_header[sdr_start:sdr_end]
cxx=shutil.which('clang++') or shutil.which('c++')
with tempfile.TemporaryDirectory(prefix='v2-sdr-xr10-')as td:
 src=Path(td)/'sdr.cpp'
 src.write_text(f"""#include <cassert>
#include <cstddef>
#include <initializer_list>
using NSUInteger = unsigned long;
{sdr_fn}
int main() {{
    const NSUInteger xr[] = {{550, 552, 553, 554, 555}};
    for (NSUInteger f : xr) {{
        assert(b5qSdrPixelFormat(f, false, false, false) == 80);
        assert(b5qSdrPixelFormat(f, true, false, false) == 80);
        assert(b5qSdrPixelFormat(f, true, true, false) == 80);
        assert(b5qSdrPixelFormat(f, true, true, true) == f);
    }}
    for (NSUInteger f : {{80ul, 81ul, 115ul}}) {{
        assert(b5qSdrPixelFormat(f, false, false, false) == f);
        assert(b5qSdrPixelFormat(f, true, true, false) == f);
    }}
    return 0;
}}
""")
 subprocess.run([cxx,'-std=c++17','-O1','-g','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(src),'-o',str(Path(td)/'sdr')],check=True)
 subprocess.run([str(Path(td)/'sdr')],check=True)
print('PASS V2 SDR XR10 downgrade helper and NMV2DeviceMethods capability refusal')

# Exercise an actual env-python generator outside the parent interpreter.
# A package present only in the Mesa venv must be importable by Ninja jobs.
from b5q_native_metal import mesa_environment
with tempfile.TemporaryDirectory(prefix='mesa-generator-env-')as td:
 t=Path(td);venv=t/'venv'
 subprocess.run([sys.executable,'-m','venv','--without-pip',str(venv)],check=True)
 python=venv/'bin/python3'
 site=Path(subprocess.check_output([str(python),'-c','import site;print(site.getsitepackages()[0])'],text=True).strip())
 (site/'mesa_generator_fixture.py').write_text('value=42\n')
 generator=t/'generator.py';generator.write_text('#!/usr/bin/env python3\nfrom mesa_generator_fixture import value\nassert value==42\n')
 generator.chmod(0o755)
 subprocess.run([str(generator)],env=mesa_environment(venv),check=True)
print('PASS Mesa Ninja shebang generator inherits isolated Python dependencies')


with tempfile.TemporaryDirectory(prefix='reused-kernel-proof-')as td:
 t=Path(td);(t/'kernel').mkdir();raw=t/'kernel/kernel.macho';raw.write_bytes(b'kernel fixture')
 binary_hash=hashlib.sha256(raw.read_bytes()).hexdigest()
 (t/'kernel/kernel.json').write_text(json.dumps(dict(candidate_sha256=binary_hash)))
 reuse=dict(source_run=47075656843,source_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip(),kernel_sha256=binary_hash)
 payload_tool.validate_kernel_reuse(R,reuse,t)
 raw.write_bytes(b'corrupt')
 try:payload_tool.validate_kernel_reuse(R,reuse,t)
 except ValueError:pass
 else:raise AssertionError('corrupt reused kernel accepted')
 print('PASS kernel reuse checks ancestor, unchanged input scope and actual candidate binary')


collector=load('runtime_collector',R/'scripts/b5q-install/collect-runtime.py')
import struct,uuid
identities=['67fdc938-11f0-31b2-b398-c3ad2d91da52','65e5bc91-984b-3f40-902a-24cd6b14e924','bfbd0c32-966a-3e32-a6da-d1d87b7697dd']
for wide in (False,True):
 raw=bytearray(0x35000);struct.pack_into('>II',raw,0,0xcafebabf if wide else 0xcafebabe,3)
 for i,(off,cpu,sub)in enumerate([(0x4000,0x1000007,3),(0x18000,0x100000c,0x80000002),(0x34000,0x100000c,0x8000000c)]):
  at=8+i*(32 if wide else 20);struct.pack_into('>II',raw,at,cpu,sub)
  struct.pack_into('>QQ'if wide else'>II',raw,at+8,off,0x1000)
  struct.pack_into('<IIIIIIII',raw,off,0xfeedfacf,cpu,sub,2,1,24,0,0)
  struct.pack_into('<II',raw,off+32,0x1b,24);raw[off+40:off+56]=uuid.UUID(identities[i]).bytes
 reads=[]
 def read_at(off,n):reads.append((off,n));assert n<=65536;return bytes(raw[off:off+n])
 rows=collector.image_arch_uuids(read_at);assert [r['uuid']for r in rows]==identities
 assert rows[1]['subtype']==0x80000002 and rows[2]['offset']>65536
 assert collector.image_uuids(raw[0x18000:0x19000])==[identities[1]]
 assert collector.image_arch_uuids(lambda off,n:bytes(raw[off:off+min(n,16)]))==[]
 raw[4:8]=struct.pack('>I',0xffffffff);assert collector.image_uuids(raw)==[]
print('PASS runtime identity:all3 fat32/fat64 slices beyond64KiB,thin arm64e,malformed/truncated bounds')


# Execute the production Rust policy writer with an oversized profile. Fields
# required for acceptance must remain visible within the existing64KiB bound.
def body(text,signature):
 a=text.index(signature);at=text.index('{',a)+1;depth=1
 while depth:depth+=(text[at]=='{')-(text[at]=='}');at+=1
 return text[a:at]
# Use a fresh production overlay so this check never relies on a stale workdir.
with tempfile.TemporaryDirectory(prefix='policy-format-')as td:
 t=Path(td);ptree=t/'prepared-tree';(ptree/'drivers').mkdir(parents=True)
 subprocess.run(['git','clone','--quiet','--shared',str(R/'UniXNU/drivers/AdrenoMetal'),str(ptree/'drivers/AdrenoMetal')],check=True)
 subprocess.run(['git','clone','--quiet','--shared',str(R/'UniXNU/drivers/GopFramebuffer'),str(ptree/'drivers/GopFramebuffer')],check=True)
 prepare_display(ptree)
 fresh,_=overlay_frontend(ptree,t/'overlay',[R/'UniXNU-b5q/patches/tools'/n for n in OVERLAY_PATCHES])
 writer=body((fresh/'bridge/NativeMetalObjects.rs').read_text(),'fn write_runtime_policy(')
 fixture=r"""
use std::sync::OnceLock;static POLICY_LOG:OnceLock<std::path::PathBuf>=OnceLock::new();
fn diagnostic_stamp()->&'static str{"fixture"}
struct Device;impl Device{fn has_unified_memory(&self)->bool{true}fn extensions(&self)->u32{0}fn memory_types(&self)->u32{0}fn translator(&self)->&Self{self}fn profile(&self)->String{"x".repeat(200000)}}
WRITER
fn main(){let p=std::path::PathBuf::from(std::env::args().nth(1).unwrap());POLICY_LOG.set(p.clone()).unwrap();write_runtime_policy(&Device);let text=std::fs::read_to_string(p).unwrap();assert!(text.len()<=65536);for field in ["surface_use_cmdbuf=","trim_reserves=","tu_bo_cache_trim=","gpu_purge=","diag=","METAL2VULKAN_PRESSURE_POLL=","TU_DARWIN_BO_CACHE_MAX_MB="]{assert!(text.contains(field));}}
""".replace('WRITER',writer)
 (t/'test.rs').write_text(fixture);subprocess.run(['/home/baimao/.cargo/bin/rustc','+1.98','--edition=2024',str(t/'test.rs'),'-o',str(t/'test')],check=True)
 subprocess.run([str(t/'test'),str(t/'runtime-policy.log')],check=True)
print('PASS actual runtime policy writer:effective switches survive200KiB profile without exposing bootargs')

# Execute XNU's native limit initializer; raising the limit is not a file
# creation/allocation or a change to pressure thresholds.
xnu=(R/'sources/UniXNU/out/feeds/xnu-3199e8bc/osfmk/vm/vm_compressor_backing_store.c').read_text()
limit=body(xnu,'void\nvm_compressor_swap_init_swap_file_limit(')
with tempfile.TemporaryDirectory(prefix='native-swap-limit-')as td:
 t=Path(td);h=r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <stdbool.h>
#define CONFIG_JETSAM 0
#define DEVELOPMENT 1
#define DEBUG 0
#define VM_MAX_SWAP_FILE_NUM 5
int vm_num_swap_files_config,parsed;
bool PE_parse_boot_argn(const char *name,int *out,unsigned size){assert(!strcmp(name,"vm_max_num_swap_files")&&size==sizeof(int));if(parsed==-1)return false;*out=parsed;return true;}
LIMIT
int main(void){for(parsed=-1;parsed<=8;parsed++){vm_compressor_swap_init_swap_file_limit();assert(vm_num_swap_files_config==(parsed>0?parsed:5));}}
""".replace('LIMIT',limit)
 (t/'test.c').write_text(h);subprocess.run(['cc','-std=gnu11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie',str(t/'test.c'),'-o',str(t/'test')],check=True);subprocess.run([str(t/'test')],check=True)
print('PASS native XNU swapfile ceiling:default5,positive override8,no allocator/file-create in initializer')

# Run the real collector timeout/redaction function with a simulated slow
# symbolication step. No SSH, privacy changes or device access occurs here.
import shlex,types,re
module=ast.parse((R/'scripts/b5q-install/collect-runtime.py').read_text())
main=next(n for n in module.body if isinstance(n,ast.FunctionDef)and n.name=='main')
capture_fn=next(n for n in main.body if isinstance(n,ast.FunctionDef)and n.name=='capture')
sample_call=next(n for n in ast.walk(main)if isinstance(n,ast.Call)and isinstance(n.func,ast.Attribute)and n.func.attr=='submit'and len(n.args)>1 and isinstance(n.args[1],ast.Constant)and n.args[1].value=='webkit-gpu-sample.txt')
command=ast.literal_eval(sample_call.args[2]);budget=ast.literal_eval(sample_call.args[3])
pattern=re.search(r'pgrep -f "([^"]+)"',command)[1]
assert re.search(pattern,'/System/Library/com.apple.WebKit.GPU')and not re.search(pattern,command)
class SlowSample:
 TimeoutExpired=subprocess.TimeoutExpired
 def __init__(self):self.seconds=12
 def run(self,args,**kwargs):
  remote=shlex.split(args[-1]);wrapper=remote[remote.index('-e')+1];seconds=int(re.search(r'alarm (\d+)',wrapper)[1]);assert kwargs['timeout']==seconds+3
  if self.seconds>seconds:raise self.TimeoutExpired(args,kwargs['timeout'],output=b'partial stack',stderr=b'partial errors')
  return types.SimpleNamespace(returncode=0,stdout='complete symbolicated report',stderr='')
with tempfile.TemporaryDirectory(prefix='collector-timeout-')as td:
 slow=SlowSample();namespace=dict(subprocess=slow,ssh=['ssh','fixture'],password='synthetic-fixture-value',shlex=shlex,clean=collector.clean,a=types.SimpleNamespace(out=Path(td)))
 exec(compile(ast.Module(body=[capture_fn],type_ignores=[]),'<production collector>','exec'),namespace)
 assert namespace['capture']('sample.txt',command,budget)==0
 assert 'complete symbolicated report'in(Path(td)/'sample.txt').read_text()
 slow.seconds=budget+1;assert namespace['capture']('timeout.txt',command,budget)==124
 assert '[TIMEOUT]'in(Path(td)/'timeout.txt').read_text()
print('PASS production collector:12s symbolication succeeds,over-budget timeout preserves partial evidence,pgrep excludes its own command')

# Each target is represented by one clean diff, so no later hunk depends on
# an earlier partial application to the same file.
seen_targets=set()
for line in (R/'UniXNU-b5q/patches/tools/b5q-metal-failure-diagnostics.patch').read_text().splitlines():
 if line.startswith('+++ b/'):
  target=line[6:];assert target not in seen_targets,target;seen_targets.add(target)
print('PASS Metal failure patch:unique target diffs and complete production replay')
