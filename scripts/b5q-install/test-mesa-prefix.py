#!/usr/bin/env python3
"""Verify selected mainline Mesa sequence and the exact source identity guard."""
from pathlib import Path
import hashlib,importlib.util,json,os,re,shutil,subprocess,sys,tempfile
R=Path(__file__).resolve().parents[2];W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-mainline-alignment-local')).resolve();W.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'));import b5q_display as display
checks=[]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(*args,cwd=R,env=None):
 r=subprocess.run(list(map(str,args)),cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
 if r.returncode:print(r.stdout.decode(errors='replace'),file=sys.stderr);r.check_returncode()
 return r.stdout
def passed(name):checks.append(dict(name=name,passed=True));print('PASS',name,flush=True)
def refused(call):
 try:call()
 except(ValueError,SystemExit):return
 raise AssertionError('unqualified source accepted')
def function(text,marker):
 a=text.index(marker);b=text.index('{',a)+1;depth=1
 while depth:depth+=(text[b]=='{')-(text[b]=='}');b+=1
 return text[a:b]
pins=json.loads((R/'UniXNU/scripts/data/adreno-compiler-inputs.json').read_text())
board=[R/'UniXNU-b5q/patches/tools'/name for name in display.MESA_PATCHES]
board_names={'patches/mesa/'+p.name for p in board};base=[n for n in pins['patches']if n not in board_names]
paths=set();created=set()
for n in pins['patches']:
 for old,new in re.findall(r'^--- (\S+)\n\+\+\+ (\S+)',(R/'UniXNU'/n).read_text(),re.M):
  if old=='/dev/null':created.add(new.removeprefix('b/'))
  elif old.removeprefix('a/')not in created:paths.add(old.removeprefix('a/'))
old=R/'sources/b5q-m2v-sync/mesa-memory';new=R/'sources/b5q-mainline-alignment/mesa-pristine'
old_records=json.loads((old/'source-inputs.json').read_text());new_records=json.loads((new/'source-inputs.json').read_text())
with tempfile.TemporaryDirectory(prefix='mainline-mesa-',dir=W)as td:
 tree=Path(td);mesa=tree/'mesa';mesa.mkdir();(tree/'.cache').mkdir()
 for n in paths:
  source=new/n if n in new_records else old/'pristine'/n;record=new_records[n]if n in new_records else old_records[n]
  assert sha(source)==record['sha256'],n
  p=mesa/n;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,p)
 run('git','init','-q',mesa);run('git','-C',mesa,'add','-A');run('git','-C',mesa,'-c','user.name=fixture','-c','user.email=fixture@invalid','commit','-qm','Pinned Mesa source file fixture')
 revision=run('git','-C',mesa,'rev-parse','HEAD').decode().strip()
 for n in base:
  target=tree/n;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(R/'UniXNU'/n,target);run('git','-C',mesa,'apply',target)
 for p in board:shutil.copyfile(p,tree/'patches/mesa'/p.name)
 base_contents={p.relative_to(mesa):p.read_bytes()for p in mesa.rglob('*')if p.is_file()and'.git'not in p.parts}
 all_patches=[tree/n for n in base]+board;index=(mesa/'.git/index').read_bytes()
 for count in range(len(board)+1):
  # Reset only this disposable file fixture; never a build/source cache.
  for p in mesa.rglob('*'):
   if p.is_file()and'.git'not in p.parts and p.relative_to(mesa)not in base_contents:p.unlink()
  for name,data in base_contents.items():(mesa/name).write_bytes(data)
  for p in board[:count]:run('git','-C',mesa,'apply',p)
  display.apply_mesa(mesa,all_patches,revision)
  assert(mesa/'.git/index').read_bytes()==index
 passed('all-mainline-plus-board-prefixes-exact-and-real-index-unchanged')
 display.apply_mesa(mesa,all_patches,revision);passed('complete-current-prefix-idempotent')
 selected=mesa/'src/freedreno/vulkan/tu_cmd_buffer.cc';after=selected.read_text()
 selected.write_text(after+'\n// unrecorded edit\n');refused(lambda:display.apply_mesa(mesa,all_patches,revision));selected.write_text(after)
 refused(lambda:display.apply_mesa(mesa,all_patches,'0'*40));passed('source-corruption-and-wrong-base-pin-refused')
 spec=importlib.util.spec_from_file_location('mesa_guard',R/'UniXNU/scripts/mesa_patch_identity.py');guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)
 actual=dict(pins,patches=base+['patches/mesa/'+p.name for p in board])
 guard.validate_recorded_patches(tree,mesa,actual);passed('actual-production-validator-accepts-all38-recorded-patches')
 diagnostic=board[1];recorded=tree/'patches/mesa'/diagnostic.name
 legacy=re.sub(rb'^diff --git a/src/freedreno/vulkan/b5q_darwin_memory_log.h b/src/freedreno/vulkan/b5q_darwin_memory_log.h\nnew file mode 100644\n',b'',diagnostic.read_bytes(),flags=re.M)
 recorded.write_bytes(legacy)
 try:guard.validate_recorded_patches(tree,mesa,actual)
 except SystemExit as e:assert'Unrecorded Mesa source changes: src/freedreno/vulkan/b5q_darwin_memory_log.h'in str(e)
 else:raise AssertionError('original CI registration defect was accepted')
 recorded.write_bytes(diagnostic.read_bytes());passed('original-CI-missing-diff-header-reproduced-and-rejected')
 extra=mesa/'unexpected.h';extra.write_text('// unexpected\n');refused(lambda:guard.validate_recorded_patches(tree,mesa,actual));extra.unlink();passed('unrecorded-new-source-still-rejected')
 run('git','-C',mesa,'apply','--reverse',diagnostic)
 generated=tree/'diagnostic.patch';run(sys.executable,R/'UniXNU-b5q/scripts/make-review26-turnip-patch.py','--source',mesa,'--out',generated)
 assert generated.read_bytes()==diagnostic.read_bytes();run('git','-C',mesa,'apply',diagnostic);passed('diagnostic-generator-exactly-reproduces-new-mainline-context')
 patch=tree/'patches/mesa/turnip-opt-b1-dynamic-feedback-rp-reset.patch'
 run('git','-C',mesa,'apply','--reverse',patch);before=selected.read_text();run('git','-C',mesa,'apply',patch)
 assert selected.read_text()==after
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
constexpr unsigned VK_IMAGE_CREATE_SUBSAMPLED_BIT_EXT=1,TU_GMEM_OBS_DYNAMIC_FEEDBACK=2;
struct Image { struct { unsigned create_flags=0; } vk; bool no_linear_height4_pad=false; };
struct tu_image_view { Image *image; };
struct Pass { bool warn_fdm_force_disabled=false,has_fdm=false; };
struct Frame { unsigned attachment_count=0; };
struct tu_cmd_buffer {
 struct { struct { uint64_t dirty=0; unsigned feedback_loops=0; } dynamic_graphics_state; } vk;
 struct { Pass *pass;Frame *framebuffer;tu_image_view **attachments;
  unsigned dirty=0;bool fdm_enabled=false,fdm_subsampled=false;
  struct { bool disable_gmem=false;const char *gmem_disable_reason=nullptr;unsigned gmem_disable_mask=0; } rp;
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
(W/'mesa-prefix-tests.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,full_mesa_build=False,checks=checks,mesa_pin=pins['mesa'],patch_sha256={n:sha(R/'UniXNU'/n)for n in pins['patches']}),indent=2)+'\n')
