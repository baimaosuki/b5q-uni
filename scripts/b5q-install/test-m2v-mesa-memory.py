#!/usr/bin/env python3
"""Qualify the upstream-only memory delta; write exclusively to mesa scratch.

Run with --generate to reproduce the board patch, otherwise verify it. The
complete current UniXNU Mesa patch list, then Review25/26, is replayed against
the real pinned Mesa files. Host tests execute extracted production functions
with injected OS replies; target checks compile those functions, not full Mesa.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
UNIXNU = ROOT / 'UniXNU'
WORK = ROOT / 'sources/b5q-m2v-sync/mesa-memory'
PATCH = ROOT / 'UniXNU-b5q/patches/tools/b5q-m2v-upstream-mesa-sysctl.patch'
HEAD = 'e7bddb9a7eecdcf81f36da9fa38bd9d4d3f155c2'
UPSTREAM = '0251c95b021d5bc023f388b63a5d9549106a6e99'
UPSTREAM_PATCH = 'patches/mesa/mesa-darwin-os-misc-sysctl.patch'
UPSTREAM_SHA = '881ed8fa5a42ebf87ee1be3283042f6c8236ab73c2b02e1f8d57245d92007e6d'
MESA = '85fda3b36405bcaea8bffc64aa4f2651dc90770d'
MESA_TREE = 'b72ff1eb2138026ed6aba524770899faabf7d7c8'
PINS_SHA = '6b4cc9360cca31d4a3fc7af5488539328c9f749b944fe6adbc756504b6fdea08'
BOARD = {
    'b5q-review25-turnip-import.patch': '55e1c12d2929f488f467d40cbe181c05ac4cfc333b847cf38b06f8b26233fe35',
    'b5q-review26-turnip-diagnostics.patch': 'b0100fe4f520ab2ffcb1ab571c0c3a8aa5e2d85867ff1acbe22b647024db596e',
}
MISC = 'src/util/os_misc.c'
HEADER = 'src/util/os_misc.h'
KMD = 'src/freedreno/vulkan/tu_knl_darwin.cc'
DEVICE = 'src/freedreno/vulkan/tu_device.cc'
COMMANDS = []


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(args, cwd=ROOT, env=None):
    command = [str(x) for x in args]
    COMMANDS.append(dict(argv=command, cwd=str(cwd)))
    command_env = dict(os.environ if env is None else env)
    command_env['TMPDIR'] = str(WORK)
    result = subprocess.run(command, cwd=cwd, env=command_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        failure = WORK / 'first-command-error.json'
        if not failure.exists():
            failure.write_text(json.dumps(dict(command=COMMANDS[-1], exit_code=result.returncode,
                                               output=result.stdout.decode(errors='replace')), indent=2) + '\n')
        raise RuntimeError(f'{command!r} exited {result.returncode}\n{result.stdout.decode(errors="replace")}')
    return result.stdout


def snapshot(tree):
    return {p.relative_to(tree).as_posix(): p.read_bytes()
            for p in tree.rglob('*') if p.is_file() and '.git' not in p.relative_to(tree).parts}


def function(text, marker):
    start = text.index(marker)
    brace = text.index('{', start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end] + '\n'


def memory_code(files):
    misc = files[MISC].decode()
    header = files[HEADER].decode()
    kmd = files[KMD].decode()
    start = kmd.index('   device->heap.size = tu_get_system_heap_size(device);')
    end = kmd.index('\n', kmd.index('   device->heap.flags = ', start))
    queries = (function(misc, 'bool\nos_get_total_physical_memory(') +
               function(misc, 'bool\nos_get_page_size('))
    heap = (function(header, 'static inline uint64_t\nos_gpu_heap_size_calculate(') +
            function(header, 'static inline uint64_t\nos_get_gpu_heap_size(') +
            function(files[DEVICE].decode(), 'uint64_t\ntu_get_system_heap_size('))
    return queries, heap, kmd[start:end]


TYPES = r'''
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define ROUND_DOWN_TO(a, b) ((a) / (b) * (b))
#define OS_GPU_HEAP_SIZE_HEURISTIC (0.0f)
#define VK_MEMORY_HEAP_DEVICE_LOCAL_BIT 1
struct tu_instance { struct { struct { float heap_memory_percent; } misc; } drirc; };
struct tu_physical_device {
   tu_instance *instance;
   uint64_t va_size;
   struct { uint64_t size, used; unsigned flags; } heap;
};
'''
MOCKS = r'''
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "line %d: %s\n", __LINE__, #x); exit(1); } } while (0)
#define _SC_PHYS_PAGES 1
#define _SC_PAGESIZE 2
#define CTL_HW 6
#define HW_MEMSIZE 24
static uint64_t page_bytes = 16384, memory_bytes = 8ULL << 30;
#define PAGE_SIZE page_bytes
static long physical_pages = -1, conf_page_bytes = -1;
static unsigned conf_calls, ctl_calls, fail_calls, zero_calls;
[[maybe_unused]] static long sysconf(int name) {
   ++conf_calls;
   CHECK(name == _SC_PHYS_PAGES || name == _SC_PAGESIZE);
   return name == _SC_PHYS_PAGES ? physical_pages : conf_page_bytes;
}
[[maybe_unused]] static int sysctl(int *mib, unsigned count, void *out,
                                  size_t *length, void *in, size_t in_length) {
   ++ctl_calls;
   CHECK(count == 2 && mib[0] == CTL_HW && mib[1] == HW_MEMSIZE);
   CHECK(out && *length == sizeof(uint64_t) && !in && !in_length);
   if (fail_calls & (1u << (ctl_calls - 1))) return -1;
   uint64_t value = (zero_calls & (1u << (ctl_calls - 1))) ? 0 : memory_bytes;
   memcpy(out, &value, sizeof(value));
   *length = sizeof(value);
   return 0;
}
static void reset() {
   conf_calls = ctl_calls = fail_calls = zero_calls = 0;
   physical_pages = conf_page_bytes = -1;
   page_bytes = 16384; memory_bytes = 8ULL << 30;
}
'''
CASES = r'''
int main() {
   (void)load_heap;
   uint64_t value = 777;
#if DETECT_OS_APPLE && EXPECT_FIXED
   for (long invalid : {-1L, 0L}) {
      reset(); physical_pages = conf_page_bytes = invalid;
      CHECK(os_get_total_physical_memory(&value) && value == (8ULL << 30));
      CHECK(os_get_page_size(&value) && value == 16384);
      CHECK(conf_calls == 0 && ctl_calls == 1);
   }
   reset(); physical_pages = 1; conf_page_bytes = 4096;
   CHECK(os_get_total_physical_memory(&value) && value == (8ULL << 30));
   page_bytes = 4096;
   CHECK(os_get_page_size(&value) && value == 4096 && !conf_calls);
   reset(); fail_calls = 1; value = 777;
   CHECK(!os_get_total_physical_memory(&value) && value == 777);
   CHECK(os_get_page_size(&value) && value == 16384 && !conf_calls);
   reset();
   tu_instance instance = {}; instance.drirc.misc.heap_memory_percent = .25f;
   tu_physical_device device = {&instance, 0, {0, 99, 0}};
   load_heap(&device);
   CHECK(device.heap.size == (2ULL << 30) && ctl_calls == 1);
   CHECK(device.heap.used == 0 && device.heap.flags == VK_MEMORY_HEAP_DEVICE_LOCAL_BIT);
   reset(); device.va_size = 1ULL << 30;
   load_heap(&device);
   CHECK(device.heap.size == device.va_size && ctl_calls == 1);
#ifdef NDEBUG
   device.va_size = 0;
   for (unsigned errors : {1u, 3u}) {
      reset(); fail_calls = errors;
      load_heap(&device);
      CHECK(device.heap.size == ((errors == 1 ? 6ULL : 4ULL) << 30));
      CHECK(ctl_calls == 2 && !conf_calls);
   }
   reset(); zero_calls = 1; load_heap(&device);
   CHECK(device.heap.size == (6ULL << 30) && ctl_calls == 2);
   reset(); zero_calls = 3; load_heap(&device);
   CHECK(device.heap.size == (4ULL << 30) && ctl_calls == 2);
   reset(); fail_calls = 1; zero_calls = 2; load_heap(&device);
   CHECK(device.heap.size == (4ULL << 30) && ctl_calls == 2);
#endif
#else
   // The pre-fix Darwin branch and non-Apple sysconf contract are identical.
   for (long invalid : {-1L, 0L}) {
      reset(); physical_pages = invalid; value = 777;
      CHECK(!os_get_total_physical_memory(&value) && value == 777);
      CHECK(!os_get_page_size(&value) && value == 777 && ctl_calls == 0);
   }
   reset(); physical_pages = 524288; conf_page_bytes = 16384;
   CHECK(os_get_total_physical_memory(&value) && value == (8ULL << 30));
   CHECK(os_get_page_size(&value) && value == 16384 && ctl_calls == 0);
   reset(); physical_pages = 524288; conf_page_bytes = 0; value = 777;
   CHECK(!os_get_total_physical_memory(&value) && value == 777);
#if DETECT_OS_APPLE
   reset(); tu_instance instance = {};
   tu_physical_device device = {&instance, 0, {123, 99, 0}};
   load_heap(&device);
   CHECK(device.heap.size == 0 && ctl_calls == 0); // Reproduce release zeroheap.
#endif
#endif
   puts("PASS");
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--generate', action='store_true')
    args = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    require(run(['git', '-C', UNIXNU, 'rev-parse', 'HEAD']).decode().strip() == HEAD,
            'Requalify the current UniXNU HEAD before changing the prefix')
    pins_bytes = (UNIXNU / 'scripts/data/adreno-compiler-inputs.json').read_bytes()
    require(sha(pins_bytes) == PINS_SHA, 'Production Mesa pins changed')
    pins = json.loads(pins_bytes)
    require(pins['mesa']['commit'] == MESA and pins['mesa']['tree'] == MESA_TREE, 'Mesa pin changed')
    upstream = run(['git', '-C', UNIXNU, 'show', UPSTREAM + ':' + UPSTREAM_PATCH])
    require(sha(upstream) == UPSTREAM_SHA, 'Upstream sysctl delta changed')
    upstream_path = WORK / 'upstream-sysctl.patch'
    upstream_path.write_bytes(upstream)
    prefix = []
    for name in pins['patches']:
        path = UNIXNU / name
        require(path.read_bytes() == run(['git', '-C', UNIXNU, 'show', HEAD + ':' + name]),
                'Unqualified production patch: ' + name)
        prefix.append(path)
    for name, digest in BOARD.items():
        path = ROOT / 'UniXNU-b5q/patches/tools' / name
        require(sha(path.read_bytes()) == digest, 'Board prefix changed: ' + name)
        prefix.append(path)
    old_paths, created = set(), set()
    for path in prefix:
        for old, new in re.findall(r'^--- (\S+)\n\+\+\+ (\S+)', path.read_text(), re.M):
            if old == '/dev/null':
                created.add(new.removeprefix('b/'))
            elif old.removeprefix('a/') not in created:
                old_paths.add(old.removeprefix('a/'))
    old_paths.update([MISC, HEADER])
    pristine = WORK / 'pristine'
    inputs_path = WORK / 'source-inputs.json'
    inputs = json.loads(inputs_path.read_text()) if inputs_path.exists() else {}
    base_url = pins['mesa']['mirror'] + '/+/' + MESA
    if not inputs:
        metadata = urllib.request.urlopen(base_url + '?format=JSON', timeout=30).read()
        commit = json.loads(metadata.decode().removeprefix(")]}'\n"))
        require(commit['commit'] == MESA and commit['tree'] == MESA_TREE, 'Remote Mesa identity differs')

        def fetch(name):
            url = base_url + '/' + name + '?format=TEXT'
            data = base64.b64decode(urllib.request.urlopen(url, timeout=45).read(), validate=True)
            target = pristine / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return name, dict(url=url, sha256=sha(data))

        with ThreadPoolExecutor(max_workers=6) as pool:
            inputs = dict(sorted(pool.map(fetch, sorted(old_paths))))
        inputs_path.write_text(json.dumps(inputs, indent=2) + '\n')
    require(set(inputs) == old_paths, 'Cached source set differs from the qualified prefix')
    for name, entry in inputs.items():
        require(entry['url'] == base_url + '/' + name + '?format=TEXT', 'Cached source origin differs')
        require(sha((pristine / name).read_bytes()) == entry['sha256'], 'Cached source hash differs: ' + name)
    require(inputs[MISC]['sha256'] == '660dc008454ae9774a49acf718a3054871a7ab1d73aae428b94db3fd2b6fe443',
            'Pinned os_misc.c differs from the previously audited actual Mesa')

    with tempfile.TemporaryDirectory(prefix='mesa-memory-check-', dir=WORK) as tmp:
        tree = Path(tmp) / 'source'
        shutil.copytree(pristine, tree)
        run(['git', 'init', '-q', tree])
        for path in prefix:
            run(['git', 'apply', '--check', path], tree)
            run(['git', 'apply', path], tree)
        before = snapshot(tree)
        run(['git', 'apply', '--check', upstream_path], tree)
        run(['git', 'apply', upstream_path], tree)
        expected = snapshot(tree)
        changed = sorted(p for p in before if before[p] != expected[p])
        require(changed == sorted([MISC, KMD]) and set(before) == set(expected), 'Unexpected upstream scope')
        delta = ''
        for name in changed:
            a, b = before[name], expected[name]
            blob = lambda data: hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()[:7]
            delta += f'diff --git a/{name} b/{name}\nindex {blob(a)}..{blob(b)} 100644\n'
            delta += ''.join(difflib.unified_diff(a.decode().splitlines(True), b.decode().splitlines(True),
                                                fromfile='a/' + name, tofile='b/' + name))
        if args.generate:
            PATCH.write_text(delta)
        require(PATCH.read_text() == delta, 'Board patch is not the reproducible upstream-only delta')
        run(['git', 'apply', '--reverse', upstream_path], tree)
        run(['git', 'apply', '--check', PATCH], tree)
        run(['git', 'apply', PATCH], tree)
        require(snapshot(tree) == expected, 'Board patch differs from upstream result')
        second = subprocess.run(['git', 'apply', '--check', str(PATCH)], cwd=tree, capture_output=True)
        require(second.returncode != 0, 'A duplicate application must be rejected')
        run(['git', 'apply', '--reverse', '--check', PATCH], tree)
        run(['git', 'apply', '--reverse', PATCH], tree)
        require(snapshot(tree) == before, 'Delta reverse did not preserve Review25/26')
        # Keep the qualified, unmodified prepared prefix for independent checks.
        for name, data in before.items():
            target = WORK / 'prepared' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        for path in reversed(prefix):
            run(['git', 'apply', '--reverse', path], tree)
        require(snapshot(tree) == snapshot(pristine), 'Full prefix reverse differs from pinned Mesa')

        checks = [f'{len(prefix)}-patch-prefix-forward-and-reverse', 'upstream-byte-equivalence',
                  'board-forward-reverse-and-duplicate-rejection']
        for name, apple, sysconf, fixed, debug in [
            ('before-darwin-release', 1, 1, 0, False),
            ('after-darwin-release', 1, 1, 1, False),
            ('after-darwin-debug', 1, 1, 1, True),
            ('after-darwin-no-sysconf', 1, 0, 1, False),
            ('after-nonapple-sysconf', 0, 1, 1, False),
        ]:
            queries, heap, load = memory_code(expected if fixed else before)
            source = (MOCKS + '\n#include <initializer_list>\n' + TYPES + queries + heap +
                      '\nstatic void load_heap(tu_physical_device *device) {\n' + load + '\n}\n' + CASES)
            path = Path(tmp) / (name + '.cpp')
            path.write_text(source)
            flags = [] if debug else ['-DNDEBUG']
            run(['c++', '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                 f'-DDETECT_OS_APPLE={apple}', f'-DHAVE_SYSCONF={sysconf}', f'-DEXPECT_FIXED={fixed}',
                 *flags, path, '-o', path.with_suffix('')])
            require(run([path.with_suffix('')]).strip() == b'PASS', 'Host regression failed: ' + name)
            checks.append(name)
        queries, heap, load = memory_code(expected)
        target = Path(tmp) / 'memory-target.cpp'
        target.write_text('#include <assert.h>\n#include <stdint.h>\n#include <stddef.h>\n'
                          '#include <unistd.h>\n#include <sys/sysctl.h>\n#include <mach/vm_param.h>\n' +
                          TYPES + queries + heap + '\nvoid load_heap(tu_physical_device *device) {\n' + load + '\n}\n')
        target_env = dict(os.environ)
        target_env['LD_LIBRARY_PATH'] = str(ROOT / 'tools/llvm21/usr/lib/x86_64-linux-gnu') + (
            ':' + target_env['LD_LIBRARY_PATH'] if target_env.get('LD_LIBRARY_PATH') else '')
        for mode in ['debug', 'release']:
            run([ROOT / 'tools/llvm21/usr/lib/llvm-21/bin/clang++', '-target', 'arm64e-apple-macos27.0',
                 '-isysroot', ROOT / 'tools/macos-sdk/MacOSX26.5.sdk', '-std=c++17', '-O2',
                 '-Wall', '-Wextra', '-Werror', '-Wno-incompatible-sysroot',
                 '-DDETECT_OS_APPLE=1', '-DHAVE_SYSCONF=1', *(['-DNDEBUG'] if mode == 'release' else []),
                 '-c', target, '-o', Path(tmp) / (mode + '.o')], env=target_env)
            checks.append('arm64e-sdk-' + mode)
        evidence = dict(
            passed=True, hardware_verified=False, full_mesa_build=False,
            unixnu_head=HEAD, upstream_commit=UPSTREAM, mesa_commit=MESA, mesa_tree=MESA_TREE,
            pins_sha256=PINS_SHA, upstream_patch_sha256=UPSTREAM_SHA, board_patch_sha256=sha(PATCH.read_bytes()),
            regression_sha256=sha(Path(__file__).read_bytes()),
            prefix=[dict(path=p.relative_to(ROOT).as_posix(), sha256=sha(p.read_bytes())) for p in prefix],
            source_inputs=inputs, prepared_sha256={p: sha(data) for p, data in sorted(before.items())},
            modified_files={p: dict(before_sha256=sha(before[p]), after_sha256=sha(expected[p])) for p in changed},
            checks=checks, commands=COMMANDS,
            target_library_path=str(ROOT / 'tools/llvm21/usr/lib/x86_64-linux-gnu'),
            limits=['Mock OS replies do not establish sandbox behavior on the phone.',
                    'Exact upstream fallback: 75% HW_MEMSIZE, otherwise 4GiB; only when heap is zero.',
                    'Darwin page size uses existing PAGE_SIZE, not a new page-size sysctl.',
                    'Upstream debug tu_get_system_heap_size assert remains before the release safety net.'])
        (WORK / 'results.json').write_text(json.dumps(evidence, indent=2) + '\n')
        print(json.dumps({k: evidence[k] for k in ['passed', 'board_patch_sha256', 'modified_files', 'checks']}, indent=2))
        print('Full source evidence:', WORK / 'results.json')


if __name__ == '__main__':
    main()
