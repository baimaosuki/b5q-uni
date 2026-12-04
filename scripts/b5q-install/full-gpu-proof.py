"""Verify a fully rebuilt GPU archive against actual pinned source inputs."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'UniXNU-b5q/scripts'))
from b5q_adreno_mmio import source_identity


def verify(ci, out):
    def sha(p):
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()

    components = tomllib.loads((R / 'UniXNU/components.toml').read_text())
    selected = [c for c in components['component'] if c['id'] == 'Adreno740']
    if len(selected) != 1:
        raise ValueError('Expected one pinned Adreno740 component')
    expected_adreno = selected[0]['revision']

    archive, = ci.rglob('libAdreno740.a')
    receipt = archive.with_suffix('.json')
    meta = json.loads(receipt.read_text())
    assert meta['archive_sha256'] == sha(archive)
    mappings = {
        'drivers/Adreno740': R / 'UniXNU/drivers/Adreno740',
        'kits/Sm8550Platform': R / 'sources/UniXNU-sm8550-common/kits/Sm8550Platform',
        'kits/AdrenoFirmware': R / 'UniXNU/kits/AdrenoFirmware',
        'kits/AdrenoPM4': R / 'UniXNU/kits/AdrenoPM4',
        'kits/ArmSmmu4K': R / 'UniXNU/kits/ArmSmmu4K',
        'kits/b5q': R / 'UniXNU-b5q/package',
    }
    assert subprocess.check_output(['git', '-C', str(mappings['drivers/Adreno740']), 'rev-parse', 'HEAD'], text=True).strip() == expected_adreno
    with tempfile.TemporaryDirectory(prefix='gpu-identity-', dir=out) as td:
        td = Path(td)
        for name, path in mappings.items():
            dest = td / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.symlink_to(path, target_is_directory=True)
        assert meta['upstream_tree_sha256'] == source_identity(td), 'GPU upstream/header identity differs'
        actual = {}
        for name, digest in meta['source_sha256'].items():
            if name.startswith('build/adreno740/'):
                n = Path(name).name
                s = (mappings['drivers/Adreno740'] / n).read_text()
                if n == 'NativeAdrenoService.cpp':
                    s = s.replace('0x23b14u*4u-0x6a000u', '0x23b14u*4u-SHENG_GMU_CORE_GPU_DELTA').replace('0x23b13u*4u-0x6a000u', '0x23b13u*4u-SHENG_GMU_CORE_GPU_DELTA')
                elif n == 'NativeAdrenoGmuService.cpp':
                    s = s.replace('memory->map(kIOMapAnywhere)', 'memory->map(kIOMapAnywhere|kIOMapInhibitCache)')
                else:
                    assert n == 'NativeAdrenoTimer.cpp'
                    s = '#include "ShengGmuSource.h"\n' + s.replace('TimerGmuLow = 0x14220', 'TimerGmuLow = (0x1f888u*4u)-SHENG_GMU_CORE_GPU_DELTA').replace('TimerGmuHigh = 0x14224', 'TimerGmuHigh = (0x1f889u*4u)-SHENG_GMU_CORE_GPU_DELTA')
                actual[name] = hashlib.sha256(s.encode()).hexdigest()
            else:
                actual[name] = sha(td / name)
            assert actual[name] == digest, ('ReturnedGPUsource differs', name)
    ar = R / 'tools/llvm21/usr/lib/llvm-21/bin/llvm-ar'
    env = dict(os.environ, LD_LIBRARY_PATH=str(R / 'tools/llvm21/usr/lib/x86_64-linux-gnu'))
    names = subprocess.check_output([str(ar), 't', str(archive)], env=env, text=True).splitlines()
    indexes = {'__.SYMDEF', '__.SYMDEF SORTED', '__.SYMDEF_64', '__.SYMDEF_64 SORTED'}
    names = [x for x in names if x not in indexes]
    assert len(names) == len(set(names))
    declared = {Path(x).name for x in meta['objects']}
    extras = set(names) - declared
    assert declared <= set(names) and extras == {'NativeAdrenoAccelerator.late.o', 'original-bindings.o', 'original-addresses.o'}, ('GPU archive object scope', extras)
    members = {n: hashlib.sha256(subprocess.check_output([str(ar), 'p', str(archive), n], env=env)).hexdigest() for n in names}
    obj, = ci.rglob('NativeAdrenoGmuService.o')
    assert sha(obj) == members[obj.name]
    boards = list(ci.rglob('B5qGpu.o'))
    for board in boards:
        assert sha(board) == members['B5qGpu.o']
    proof = dict(
        passed=True,
        build_mode='full-source-rebuild',
        upstream_revision=expected_adreno,
        archive_sha256=sha(archive),
        members=members,
        board_object_sha256=members['B5qGpu.o'],
        gmu_object_sha256=sha(obj),
        no_synthetic_reuse_receipt=True,
    )
    (out / 'full-gpu-build.json').write_text(json.dumps(proof, indent=2) + '\n')
    return proof
