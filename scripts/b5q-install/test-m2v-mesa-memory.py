#!/usr/bin/env python3
"""Run actual selected-mainline Mesa sysctl/heap functions on host and arm64e.

The old board sysctl overlay has been retired. Test both sides of the genuine
mainline fix after replaying the complete current production patch sequence.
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
WORK = Path(os.environ.get('B5Q_GATE_WORK', ROOT / 'artifacts/b5q-mainline-alignment-local')) / 'mesa-memory'
HEAD = 'f383c9fad229bee0e9b2161fd05c6eaf78bc858e'
UPSTREAM_PATCH = 'patches/mesa/mesa-darwin-os-misc-sysctl.patch'
MESA = '85fda3b36405bcaea8bffc64aa4f2651dc90770d'
MESA_TREE = 'b72ff1eb2138026ed6aba524770899faabf7d7c8'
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



def overlay_reclaim_tests(component):
    """Execute the production idle-prune and pressure-poll bodies."""
    source=(component/'NativeBridgeMetalFrontend.mm').read_text()
    prune=function(source,'static void pruneHeldImports(bool all,std::vector<NBBuffer *> &gone) {')
    prune=prune.replace('NBBuffer *','std::shared_ptr<Buffer>')
    start=source.index('dispatch_source_set_event_handler(pollTimer,^{')+len('dispatch_source_set_event_handler(pollTimer,^{')
    end=source.index('\n    });',start)
    poll=source[start:end]
    code=r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <atomic>
#include <memory>
#include <vector>
#include <map>
#include <tuple>
static unsigned alive;
struct Buffer{Buffer(){alive++;}~Buffer(){alive--;}};
struct Surface{int refs;};
long CFGetRetainCount(Surface *p){return p->refs;}
struct HeldImport{std::shared_ptr<Buffer> buffer;Surface *surface;uint64_t lastUsedNs;};
std::map<std::tuple<uint64_t,uint64_t,uint64_t>,HeldImport> gHeldImports;
std::atomic<uint64_t>gHeldImportAgeEvictions{},gHeldImportRetainSkipped{},gPressurePollSamples{},gPressurePollTrims{};
uint64_t clockNs=10000000000ull,idleNs=5000000000ull;
uint64_t heldImportIdleNs(){return idleNs;}
constexpr int CLOCK_UPTIME_RAW=1;
uint64_t clock_gettime_nsec_np(int){return clockNs;}
PRUNE
constexpr unsigned DISPATCH_MEMORYPRESSURE_NORMAL=1,DISPATCH_MEMORYPRESSURE_WARN=2,DISPATCH_MEMORYPRESSURE_CRITICAL=4;
unsigned pressure=1,trimCalls=0,idleTrims=0;int sampleError=0;bool server=true,shortReply=false;
int sysctlbyname(const char *name,void *out,size_t *size,void *in,size_t bytes){
 assert(!strcmp(name,"kern.memorystatus_vm_pressure_level")&&*size==sizeof(uint32_t)&&!in&&!bytes);
 *static_cast<uint32_t *>(out)=pressure;if(shortReply)--*size;return sampleError;}
void native_bridge_metal_relieve_memory(){trimCalls++;}
bool isRenderServer(){return server;}
void trimTurnipBoCache(unsigned age){assert(age==5);idleTrims++;}
void pollMemory(){POLL}
int main(){
 Surface external{3},onlyImport{1};std::vector<std::shared_ptr<Buffer>> gone;
 auto active=std::make_shared<Buffer>(); // a command/texture independently retains its buffer
 gHeldImports[{1,2,3}]={active,&external,clockNs-idleNs};
 gHeldImports[{4,5,6}]={std::make_shared<Buffer>(),&onlyImport,clockNs};
 gHeldImports[{7,8,9}]={std::make_shared<Buffer>(),&external,clockNs};
 pruneHeldImports(false,gone);assert(gHeldImports.size()==1&&gone.size()==2&&gHeldImportAgeEvictions==1&&alive==3);
 gone.clear();assert(alive==2&&active.use_count()==1); // cache eviction never destroys in-flight owners
 idleNs=0;clockNs+=10000000000ull;pruneHeldImports(false,gone);assert(gHeldImports.size()==1&&gone.empty());
 pruneHeldImports(true,gone);assert(gHeldImports.empty());gone.clear();active.reset();assert(!alive);
 // Normal pressure reuses the same live/cache buffer for 10000 polls,
 // regardless of how little unallocated RAM a file-cache-heavy system has.
 active=std::make_shared<Buffer>();auto *identity=active.get();
 for(unsigned i=0;i<10000;i++){pollMemory();assert(active.get()==identity&&alive==1);}
 assert(!trimCalls&&gPressurePollSamples==10000&&!gPressurePollTrims&&!idleTrims);
 pressure=DISPATCH_MEMORYPRESSURE_WARN;pollMemory();
 pressure=DISPATCH_MEMORYPRESSURE_CRITICAL;pollMemory();
 assert(trimCalls==2&&gPressurePollTrims==2&&alive==1);
 pressure=DISPATCH_MEMORYPRESSURE_NORMAL;server=false;pollMemory();assert(idleTrims==1&&trimCalls==2);
 sampleError=1;pollMemory();assert(gPressurePollSamples==10003&&trimCalls==2);
 sampleError=0;shortReply=true;pollMemory();assert(gPressurePollSamples==10003&&trimCalls==2);
 shortReply=false;pressure=0;pollMemory();assert(trimCalls==2&&idleTrims==1);
 active.reset();assert(!alive);
 puts("PASS production reclaim: live owners survive/idle holds age out;10000 NORMAL polls reuse;WARN/CRITICAL reclaim;failed/short/unknown pressure never force flush ASanUBSan");
}
""".replace('PRUNE',prune).replace('POLL',poll)
    with tempfile.TemporaryDirectory(prefix='b5q-metal-pressure-')as td:
        f=Path(td)/'memory.cpp';f.write_text(code);exe=f.with_suffix('')
        subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all',str(f),'-o',str(exe)],check=True)
        subprocess.run([str(exe)],check=True)

    age_callback=function(source,'static void armPurgeAge() {').replace('^{','[=](){')
    code=r"""
#include <cassert>
#include <atomic>
#include <cstdint>
#include <functional>
#include <cstdio>
void *gDevice=(void*)1;bool pending=true;unsigned ageCalls=0,forceCalls=0,turnipCalls=0;
std::function<void()> scheduled;
constexpr int DISPATCH_TIME_NOW=0,QOS_CLASS_UTILITY=0,NSEC_PER_MSEC=1000000;
int64_t dispatch_time(int,int64_t delta){assert(delta==1000000000);return delta;}
int dispatch_get_global_queue(int,int){return 0;}
void dispatch_after(int64_t,int,std::function<void()> work){assert(!scheduled);scheduled=work;}
bool nmb_device_purge_pending(void*){return pending;}
uint64_t nmb_purge_age_ms(){return 2000;}
uint64_t native_bridge_metal_purge(unsigned cause,uint64_t age){assert(cause==1&&age==2000);pending=false;ageCalls++;return 4096;}
size_t nmb_device_release_kept_memory(void*){forceCalls++;return 1;}
uint64_t trimTurnipBoCache(uint64_t){turnipCalls++;return 0;}
AGE_CALLBACK
int main(){armPurgeAge();assert(scheduled);armPurgeAge();auto work=scheduled;scheduled={};work();
 assert(ageCalls==1&&!scheduled&&!forceCalls&&!turnipCalls);
 puts("PASS native age callback reclaims eligible resource only;unrelated reserves remain reusable");}
""".replace('AGE_CALLBACK',age_callback)
    with tempfile.TemporaryDirectory(prefix='b5q-metal-age-')as td:
        f=Path(td)/'age.cpp';f.write_text(code);exe=f.with_suffix('')
        subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(f),'-o',str(exe)],check=True)
        subprocess.run([str(exe)],check=True)


    # Execute the production Rust age parser in fresh processes: OnceLock
    # must not make a boot override sticky across independent callers/tests.
    rust=(component/'bridge/NativeMetalPurge.rs').read_text()
    age=function(rust,'pub fn age() -> Duration {')
    code='use std::time::Duration;\n'+age+'\nfn main(){println!("{}",age().as_millis());}\n'
    with tempfile.TemporaryDirectory(prefix='b5q-purge-age-') as td:
        source=Path(td)/'age.rs';source.write_text(code);exe=Path(td)/'age'
        compiler=shutil.which('rustc')or str(Path.home()/'.cargo/bin/rustc')
        subprocess.run([compiler,str(source),'-o',str(exe)],check=True)
        for value,want in [(None,2000),('0',50),('49',50),('5000',5000),('300001',300000),('bad',2000)]:
            env=dict(os.environ);env.pop('NATIVE_METAL_PURGE_AGE_MS',None)
            if value is not None:env['NATIVE_METAL_PURGE_AGE_MS']=value
            assert int(subprocess.check_output([str(exe)],env=env))==want
    print('PASS production purge-age parser:default 2s/valid override/clamps/invalid fallback')


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    require(run(['git', '-C', UNIXNU, 'rev-parse', 'HEAD']).decode().strip() == HEAD,
            'Selected mainline checkout differs')
    pins_bytes = (UNIXNU / 'scripts/data/adreno-compiler-inputs.json').read_bytes()
    pins = json.loads(pins_bytes)
    require(pins['mesa']['commit'] == MESA and pins['mesa']['tree'] == MESA_TREE, 'Mesa pin changed')
    upstream = run(['git', '-C', UNIXNU, 'show', HEAD + ':' + UPSTREAM_PATCH])
    require((UNIXNU / UPSTREAM_PATCH).read_bytes() == upstream, 'Mainline sysctl patch modified')
    prefix = [UNIXNU / name for name in pins['patches']]
    require(UPSTREAM_PATCH in pins['patches'], 'Mainline sysctl fix is missing')
    require(all(not x.endswith('b5q-m2v-upstream-mesa-sysctl.patch') for x in pins['patches']),
            'Retired board sysctl overlay was reintroduced')
    paths, created = set(), set()
    for patch in prefix:
        for old, new in re.findall(r'^--- (\S+)\n\+\+\+ (\S+)', patch.read_text(), re.M):
            if old == '/dev/null': created.add(new.removeprefix('b/'))
            elif old.removeprefix('a/') not in created: paths.add(old.removeprefix('a/'))
    paths.update([MISC, HEADER])
    old_root = ROOT / 'sources/b5q-m2v-sync/mesa-memory'
    new_root = ROOT / 'sources/b5q-mainline-alignment/mesa-pristine'
    old_inputs = json.loads((old_root / 'source-inputs.json').read_text())
    new_inputs = json.loads((new_root / 'source-inputs.json').read_text())
    with tempfile.TemporaryDirectory(prefix='mainline-memory-', dir=WORK) as tmp:
        tree = Path(tmp) / 'source'; tree.mkdir()
        for name in sorted(paths):
            source = new_root / name if name in new_inputs else old_root / 'pristine' / name
            entry = new_inputs[name] if name in new_inputs else old_inputs[name]
            require(sha(source.read_bytes()) == entry['sha256'], 'Pinned source mismatch: ' + name)
            target = tree / name; target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        run(['git', 'init', '-q', tree])
        for patch in prefix:
            run(['git', 'apply', '--check', patch], tree)
            run(['git', 'apply', patch], tree)
        expected = snapshot(tree)
        run(['git', 'apply', '--reverse', '--check', UNIXNU / UPSTREAM_PATCH], tree)
        run(['git', 'apply', '--reverse', UNIXNU / UPSTREAM_PATCH], tree)
        before = snapshot(tree)
        run(['git', 'apply', UNIXNU / UPSTREAM_PATCH], tree)
        require(snapshot(tree) == expected, 'Mainline sysctl forward/reverse mismatch')
        checks = ['all38-production-patches-applied', 'mainline-sysctl-forward-reverse',
                  'no-retired-board-sysctl-overlay']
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
            path = Path(tmp) / (name + '.cpp'); path.write_text(source)
            run(['c++', '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                 f'-DDETECT_OS_APPLE={apple}', f'-DHAVE_SYSCONF={sysconf}', f'-DEXPECT_FIXED={fixed}',
                 *([] if debug else ['-DNDEBUG']), path, '-o', path.with_suffix('')])
            require(run([path.with_suffix('')]).strip() == b'PASS', name)
            checks.append(name)
        queries, heap, load = memory_code(expected)
        target = Path(tmp) / 'memory-target.cpp'
        target.write_text('#include <assert.h>\n#include <stdint.h>\n#include <stddef.h>\n'
                          '#include <unistd.h>\n#include <sys/sysctl.h>\n#include <mach/vm_param.h>\n' +
                          TYPES + queries + heap + '\nvoid load_heap(tu_physical_device *device) {\n' + load + '\n}\n')
        target_env = dict(os.environ, LD_LIBRARY_PATH=str(ROOT / 'tools/llvm21/usr/lib/x86_64-linux-gnu'))
        for mode in ['debug', 'release']:
            run([ROOT / 'tools/llvm21/usr/lib/llvm-21/bin/clang++', '-target', 'arm64e-apple-macos27.0',
                 '-isysroot', ROOT / 'tools/macos-sdk/MacOSX26.5.sdk', '-std=c++17', '-O2',
                 '-Wall', '-Wextra', '-Werror', '-Wno-incompatible-sysroot',
                 '-DDETECT_OS_APPLE=1', '-DHAVE_SYSCONF=1', *(['-DNDEBUG'] if mode == 'release' else []),
                 '-c', target, '-o', Path(tmp) / (mode + '.o')], env=target_env)
            checks.append('arm64e-sdk-' + mode)
        evidence = dict(passed=True, hardware_verified=False, full_mesa_build=False,
                        unixnu_head=HEAD, mesa_commit=MESA, mesa_tree=MESA_TREE,
                        pins_sha256=sha(pins_bytes), upstream_patch_sha256=sha(upstream),
                        regression_sha256=sha(Path(__file__).read_bytes()), checks=checks,
                        prefix=[dict(path=p.relative_to(ROOT).as_posix(), sha256=sha(p.read_bytes())) for p in prefix],
                        commands=COMMANDS)
        (WORK / 'results.json').write_text(json.dumps(evidence, indent=2) + '\n')
        for check in checks: print('PASS', check, flush=True)

if __name__ == '__main__':
    import sys
    if len(sys.argv)==3 and sys.argv[1]=='--overlay-component':overlay_reclaim_tests(Path(sys.argv[2]))
    else:main()
