"""Qualified upstream Metal runtime patch order, shared by builds and host gates."""
import os
import re
import subprocess
import tempfile
from pathlib import Path

UNIXNU_COMMIT = '0251c95b021d5bc023f388b63a5d9549106a6e99'
METAL_COMMIT = 'a4f768f65f08cd7c1b1e33588a1d600774641049'
TRANSLATOR_COMMIT = '87a869f7fc4b73265d4812c40d8cccb6a83c7b17'
UPSTREAM_PATCHES = (
    '0001-runtime-phase1-observation.patch',
    '0002-runtime-obs5-correlation-and-fusion.patch',
    '0003-runtime-opt-b1-dynamic-feedback-loop.patch',
    '0004-runtime-obs3-manifest-and-inv-im.patch',
    '0005-runtime-opt-fe-state-dedup.patch',
    '0006-runtime-opt-pf-pass-fusion.patch',
    '0007-runtime-opt-fb-inpass.patch',
    '0008-runtime-m4-6-safety-cpuprof-ic3.patch',
    '0009-runtime-m4-7-cpu-ic3-dontcare.patch',
    '0010-runtime-m4-8-impw-seed-skip-and-over-gpu-gen.patch',
    '0011-runtime-m4-8-obs3-fast-reject.patch',
    '0012-runtime-m6-wired-memory-reclaim.patch',
    '0013-runtime-m49-over-seed-audit-fixes.patch',
    '0014-runtime-m65-compact-descriptor-pool-and-slabs.patch',
)
BOARD_PATCH = 'b5q-process-memory-policy.patch'
RUNTIME_PATCHES = (*UPSTREAM_PATCHES, BOARD_PATCH)


def configure_builder(builder):
    """Keep the official builder; change only its qualified runtime patch list."""
    builder = Path(builder)
    text = builder.read_text()
    pattern = r"(PATCHES = \[ROOT / 'drivers/AdrenoMetal/bridge/patches' / name for name in \[\n)(.*?)(\]\])"
    matches = list(re.finditer(pattern, text, re.S))
    if len(matches) != 1:
        raise ValueError('Metal bridge PATCHES ABI changed')
    match = matches[0]
    current = tuple(re.findall(r"'([^']+)'", match[2]))
    if current not in ((), (BOARD_PATCH,), UPSTREAM_PATCHES, RUNTIME_PATCHES):
        raise ValueError('Unqualified Metal runtime patch list')
    body = ''.join("    '" + name + "',\n" for name in RUNTIME_PATCHES)
    updated = text[:match.start(2)] + body + text[match.end(2):]
    if updated != text:
        builder.write_text(updated)


def runtime_patches(tree):
    directory = Path(tree) / 'drivers/AdrenoMetal/bridge/patches'
    return [directory / name for name in RUNTIME_PATCHES]


def apply_runtime(destination, patches):
    """Verify exact complete Git trees, including partial interrupted prefixes."""
    destination = Path(destination)
    revision = subprocess.check_output(['git', '-C', str(destination), 'rev-parse', 'HEAD'], text=True).strip()
    if revision != TRANSLATOR_COMMIT:
        raise ValueError('Cached translator revision differs from qualified source pin')
    with tempfile.TemporaryDirectory(prefix='b5q-m2v-index-', dir=destination.parent) as td:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(td) / 'index'))
        def git(*args, output=False):
            command = ['git', '-C', str(destination), *map(str, args)]
            if output:
                return subprocess.check_output(command, env=env, text=True).strip()
            subprocess.run(command, env=env, check=True, capture_output=True)
        git('read-tree', 'HEAD')
        states = [git('write-tree', output=True)]
        for patch in patches:
            git('apply', '--cached', patch.resolve())
            states.append(git('write-tree', output=True))
        git('read-tree', 'HEAD')
        git('add', '-A')
        current = git('write-tree', output=True)
        if current not in states:
            raise ValueError('Translator source differs from exact qualified patch prefixes')
        for patch in patches[states.index(current):]:
            git('apply', patch.resolve())
        git('add', '-A')
        if git('write-tree', output=True) != states[-1]:
            raise ValueError('Translator result differs from exact qualified source')
