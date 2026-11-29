#!/usr/bin/env python3
"""Exercise real pinned Mesa patches and reject incomplete cached source trees."""
from pathlib import Path
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile

R = Path(__file__).resolve().parents[2]
W = Path(os.environ.get('B5Q_GATE_WORK', R / 'artifacts/b5q-review27-local')).resolve()
W.mkdir(parents=True, exist_ok=True)
spec = importlib.util.spec_from_file_location('display', R / 'UniXNU-b5q/scripts/b5q_display.py')
display = importlib.util.module_from_spec(spec)
spec.loader.exec_module(display)
checks = []
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def run(*args, cwd=R, env=None):
    return subprocess.check_output(list(map(str, args)), cwd=cwd, env=env, stderr=subprocess.STDOUT)
def passed(name):
    checks.append(dict(name=name, passed=True))
    print('PASS', name, flush=True)
def refused(call):
    try:
        call()
    except ValueError:
        return
    raise AssertionError('Malformed Mesa cache accepted')
def function(text, marker):
    start = text.index(marker)
    end = text.index('{', start) + 1
    depth = 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]

pristine = R / 'sources/b5q-m2v-sync/mesa-memory/pristine'
inputs = json.loads((pristine.parent / 'source-inputs.json').read_text())
assert all(sha(pristine / name) == row['sha256'] for name, row in inputs.items())
pins = json.loads((R / 'UniXNU/scripts/data/adreno-compiler-inputs.json').read_text())
patch = R / 'UniXNU-b5q/patches/tools/b5q-m2v-upstream-turnip-opt-b1.patch'
reference = R.parent / '下载/Docs/m2v/m2_opt_b1_review/04_turnip-opt-b1-dynamic-feedback-rp-reset.patch'
added = lambda p: [s for s in p.read_text().splitlines() if s.startswith('+') and not s.startswith('+++')]
assert added(patch) == added(reference)
passed('OPT-B1-exact-upstream-added-lines-and-pinned-Mesa-inputs')
with tempfile.TemporaryDirectory(prefix='mesa-prefix-', dir=W) as td:
    tree = Path(td)
    target = tree / 'scripts/data/adreno-compiler-inputs.json'
    target.parent.mkdir(parents=True)
    mesa = tree / '.cache/mesa-work'
    shutil.copytree(pristine, mesa)
    run('git', 'init', '-q', mesa)
    run('git', '-C', mesa, 'add', '-A')
    run('git', '-C', mesa, '-c', 'user.name=b5q fixture', '-c', 'user.email=fixture@invalid',
        'commit', '-qm', 'actual pinned Mesa file fixture')
    revision = run('git', '-C', mesa, 'rev-parse', 'HEAD').decode().strip()
    # This partial-file fixture has its own commit; production uses the full pin.
    pins['mesa']['commit'] = revision
    target.write_text(json.dumps(pins))
    for name in pins['patches']:
        destination = tree / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(R / 'UniXNU' / name, destination)
        run('git', '-C', mesa, 'apply', destination)
    base = {p.relative_to(mesa): p.read_bytes() for p in mesa.rglob('*') if p.is_file() and '.git' not in p.parts}
    original_index = (mesa / '.git/index').read_bytes()
    # The last patch applies independently of all earlier board KMD fixes.
    # A reverse-check-only heuristic must not mistake this for a full prefix.
    run('git', '-C', mesa, 'apply', patch)
    before = (mesa / 'src/freedreno/vulkan/tu_cmd_buffer.cc').read_bytes()
    refused(lambda: display.prepare(tree))
    assert (mesa / 'src/freedreno/vulkan/tu_cmd_buffer.cc').read_bytes() == before
    assert (mesa / '.git/index').read_bytes() == original_index
    passed('prepare-rejects-last-only-board-patch-without-mutating-cache-or-index')
    run('git', '-C', mesa, 'apply', '--reverse', patch)
    board = [R / 'UniXNU-b5q/patches/tools' / n for n in display.MESA_PATCHES]
    all_patches = [tree / n for n in pins['patches']] + board
    for count in range(len(board) + 1):
        # Restore only this disposable fixture, never a production source cache.
        for name, data in base.items():
            (mesa / name).write_bytes(data)
        generated = mesa / 'src/freedreno/vulkan/b5q_darwin_memory_log.h'
        generated.unlink(missing_ok=True)
        for p in board[:count]:
            run('git', '-C', mesa, 'apply', p)
        display.apply_mesa(mesa, all_patches, revision)
        assert (mesa / '.git/index').read_bytes() == original_index
    passed('all-five-board-prefixes-recovered-with-real-unchanged-Git-index')
    display.apply_mesa(mesa, all_patches, revision)
    passed('complete-real-Mesa-prefix-idempotent')
    source = mesa / 'src/freedreno/vulkan/tu_cmd_buffer.cc'
    after = source.read_text()
    result = run('git', '-C', mesa, 'apply', '--reverse', '--check', '--verbose', patch).decode()
    assert 'offset' not in result and 'fuzz' not in result
    run('git', '-C', mesa, 'apply', '--reverse', patch)
    before = source.read_text()
    result = run('git', '-C', mesa, 'apply', '--check', '--verbose', patch).decode()
    assert 'offset' not in result and 'fuzz' not in result
    run('git', '-C', mesa, 'apply', patch)
    assert source.read_text() == after
    passed('OPT-B1-forward-reverse-zero-context-drift-on-real-Mesa')
    source.write_text(after + '\n// unexpected source edit\n')
    refused(lambda: display.apply_mesa(mesa, all_patches, revision))
    source.write_text(after)
    refused(lambda: display.apply_mesa(mesa, all_patches, '0' * 40))
    passed('unrelated-source-edit-and-wrong-base-pin-refused')
    # Use the exact production validator invoked by build-boot-runtime.py,
    # including its enumeration of added source files from diff --git headers.
    guard_spec = importlib.util.spec_from_file_location('mesa_guard', R / 'UniXNU/scripts/mesa_patch_identity.py')
    guard = importlib.util.module_from_spec(guard_spec)
    guard_spec.loader.exec_module(guard)
    guarded_pins = dict(pins, patches=pins['patches'] + ['patches/mesa/' + p.name for p in board])
    for p in board:
        shutil.copyfile(p, tree / 'patches/mesa' / p.name)
    diagnostic = board[1]
    recorded_diagnostic = tree / 'patches/mesa' / diagnostic.name
    old_diagnostic = run('git', 'show', 'HEAD:' + diagnostic.relative_to(R).as_posix())
    recorded_diagnostic.write_bytes(old_diagnostic)
    try:
        guard.validate_recorded_patches(tree, mesa, guarded_pins)
    except SystemExit as error:
        assert 'Unrecorded Mesa source changes: src/freedreno/vulkan/b5q_darwin_memory_log.h' in str(error)
    else:
        raise AssertionError('The original CI diagnostic-header failure was not reproduced')
    finally:
        recorded_diagnostic.write_bytes(diagnostic.read_bytes())
    passed('actual-production-validator-reproduces-original-CI-missing-Git-header-failure')
    guard.validate_recorded_patches(tree, mesa, guarded_pins)
    passed('actual-production-Mesa-validator-accepts-recorded-added-diagnostic-header')
    unrecorded = mesa / 'unexpected.h'
    unrecorded.write_text('// unrecorded source\n')
    try:
        guard.validate_recorded_patches(tree, mesa, guarded_pins)
    except SystemExit as error:
        assert 'Unrecorded Mesa source changes: unexpected.h' in str(error)
    else:
        raise AssertionError('Production validator accepted an unrecorded file')
    unrecorded.unlink()
    passed('actual-production-Mesa-validator-still-rejects-unrecorded-files')
    # Regenerate from the actual Review25 prefix and compare old/new results,
    # proving the fix changes registration metadata without changing C++.
    generation = tree / 'diagnostic-generation'
    shutil.copytree(pristine, generation)
    run('git', 'init', '-q', generation)
    for p in all_patches[:len(pins['patches']) + 1]:
        run('git', '-C', generation, 'apply', p)
    regenerated = tree / 'regenerated-diagnostics.patch'
    run('python3', R / 'UniXNU-b5q/scripts/make-review26-turnip-patch.py',
        '--source', generation, '--out', regenerated)
    assert regenerated.read_bytes() == diagnostic.read_bytes()
    legacy = tree / 'legacy-diagnostics.patch'
    legacy.write_bytes(old_diagnostic)
    generated_files = ['src/freedreno/vulkan/' + n for n in
                       ('b5q_darwin_memory_log.h', 'tu_device.cc', 'tu_knl_darwin.cc')]
    run('git', '-C', generation, 'apply', legacy)
    old_generated = {n: sha(generation / n) for n in generated_files}
    run('git', '-C', generation, 'apply', '--reverse', legacy)
    run('git', '-C', generation, 'apply', diagnostic)
    new_generated = {n: sha(generation / n) for n in generated_files}
    assert old_generated == new_generated
    passed('diagnostic-generator-reproduces-patch-and-old-new-CXX-byte-identity')
    identity_tree = tree / 'addon-identity'
    marker = identity_tree / 'drivers/AdrenoMetal/bridge/b5q-turnip-diagnostics-input.patch'
    marker.parent.mkdir(parents=True)
    marker.write_bytes(old_diagnostic)
    old_identity = display.runtime_source_id(identity_tree)
    marker.write_bytes(diagnostic.read_bytes())
    new_identity = display.runtime_source_id(identity_tree)
    assert old_identity != new_identity
    passed('diagnostic-patch-header-change-invalidates-production-Metal-source-identity')
    (W / 'diagnostic-release-blocker-tests.json').write_text(json.dumps(dict(
        passed=True, hardware_verified=False, CI_failure_run=46253047437,
        legacy_patch_sha256=hashlib.sha256(old_diagnostic).hexdigest(),
        fixed_patch_sha256=sha(diagnostic), generated_CPP_byte_identical=True,
        before=old_generated, after=new_generated,
        generator_sha256=sha(R / 'UniXNU-b5q/scripts/make-review26-turnip-patch.py'),
        Metal_identity_before=old_identity, Metal_identity_after=new_identity,
        full_mesa_build=False), indent=2) + '\n')
    # Execute the complete production begin function and the real feedback
    # consumer block. Only unrelated hardware/trace calls and types are mocked.
    begin_before = function(before, 'static void\ntu_renderpass_begin(').replace('tu_renderpass_begin', 'begin_before')
    begin_after = function(after, 'static void\ntu_renderpass_begin(').replace('tu_renderpass_begin', 'begin_after')
    consumer = function(after, 'if (BITSET_TEST(cmd->vk.dynamic_graphics_state.dirty,\n                   MESA_VK_DYNAMIC_ATTACHMENT_FEEDBACK_LOOP_ENABLE))')
    host = r'''
#include <cassert>
#include <cstdint>
enum { MESA_VK_DYNAMIC_MS_RASTERIZATION_SAMPLES, MESA_VK_DYNAMIC_IA_PRIMITIVE_RESTART_ENABLE,
       MESA_VK_DYNAMIC_ATTACHMENT_FEEDBACK_LOOP_ENABLE, TU_CMD_DIRTY_FDM=8 };
#define BITSET_SET(v,b) ((v)|=1ull<<(b))
#define BITSET_TEST(v,b) (((v)>>(b))&1ull)
constexpr unsigned VK_IMAGE_CREATE_SUBSAMPLED_BIT_EXT=1;
struct Image { struct { unsigned create_flags=0; } vk; };
struct tu_image_view { Image *image; };
struct Pass { bool warn_fdm_force_disabled=false,has_fdm=false; };
struct Frame { unsigned attachment_count=0; };
struct tu_cmd_buffer {
 struct { struct { uint64_t dirty=0; unsigned feedback_loops=0; } dynamic_graphics_state; } vk;
 struct { Pass *pass;Frame *framebuffer;tu_image_view **attachments;
  unsigned dirty=0;bool fdm_enabled=false,fdm_subsampled=false;
  struct { bool disable_gmem=false;const char *gmem_disable_reason=nullptr; } rp;
 } state;
 void *device=nullptr;unsigned trace=0,cs=0;
};
static void trace_warning_fdm_force_disabled(unsigned*,unsigned*,tu_cmd_buffer*){}
static void perf_debug(void*,const char*){}
'''+begin_before+'\n'+begin_after+'\nstatic void draw(tu_cmd_buffer *cmd){'+consumer+r'''
 cmd->vk.dynamic_graphics_state.dirty=0;
}
int main(){
 Pass pass;Frame fb;tu_cmd_buffer cmd{};cmd.state.pass=&pass;cmd.state.framebuffer=&fb;
 for(unsigned feedback:{0u,1u,2u,3u}){
  cmd.vk.dynamic_graphics_state.feedback_loops=feedback;
  for(unsigned n=0;n<3;n++){
   cmd.state.rp={};begin_after(&cmd);draw(&cmd);
   assert(cmd.state.rp.disable_gmem==bool(feedback));
  }
 }
 cmd.vk.dynamic_graphics_state.feedback_loops=1;
 cmd.vk.dynamic_graphics_state.dirty=0;cmd.state.rp={};begin_before(&cmd);draw(&cmd);
 assert(!cmd.state.rp.disable_gmem); // Reproduces the old second-pass defect.
}
'''
    host = host.replace('#include <cstdint>', '#include <cstdint>\n#include <initializer_list>')
    cpp = tree / 'feedback.cpp'
    cpp.write_text(host)
    run('c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined',
        '-fno-sanitize-recover=all', '-no-pie', cpp, '-o', tree / 'feedback')
    run(tree / 'feedback')
    passed('real-begin-and-draw-feedback-replay-three-consecutive-passes-ASan-UBSan')
    env = dict(os.environ, LD_LIBRARY_PATH=str(R / 'tools/llvm21/usr/lib/x86_64-linux-gnu'))
    run(R / 'tools/llvm21/usr/lib/llvm-21/bin/clang++', '-target', 'arm64e-apple-macos27.0',
        '-isysroot', R / 'tools/macos-sdk/MacOSX26.5.sdk', '-std=c++17', '-Wall', '-Wextra',
        '-Werror', '-Wno-incompatible-sysroot', '-c', cpp, '-o', W / 'Mesa-feedback-arm64e.o', env=env)
    passed('production-feedback-functions-arm64e-zero-warning')

source_paths = [Path(__file__), R / 'UniXNU-b5q/scripts/b5q_display.py',
                R / 'UniXNU-b5q/scripts/make-review26-turnip-patch.py',
                R / 'UniXNU/scripts/mesa_patch_identity.py',
                R / 'UniXNU/scripts/data/adreno-compiler-inputs.json', *board,
                *[R / 'UniXNU' / n for n in pins['patches']]]
(W / 'mesa-prefix-tests.json').write_text(json.dumps(dict(passed=True, hardware_verified=False,
    full_mesa_build=False, checks=checks, reference_sha256=sha(reference),
    source_sha256={str(p.relative_to(R)): sha(p) for p in source_paths}), indent=2)+'\n')
