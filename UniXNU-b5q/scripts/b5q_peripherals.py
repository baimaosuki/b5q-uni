"""Shared board-object recipe for full builds and cached-core relinks.

Only board objects are compiled. HID/XHCI original addresses are reviewed
inputs, checked locally against actual objects and again after download.
"""
import json
import hashlib
import shutil
import subprocess
from pathlib import Path

SOURCES = ['B5qUsbBoard.cpp', 'UsbProbe.cpp', 'CpuFreqProbe.cpp', 'ThermalProbe.cpp',
           'ThermalLevel.cpp', 'BoardClock.cpp', 'ButtonProbe.cpp',
           'DisplayTimingProbe.cpp', 'NativeHidInput.cpp', 'HidInputProbe.cpp',
           'B5qTouch.cpp', 'GeniI2c.c', 'Sm8550Gcc.c', 'QcomRpmh.c', 'B5qBootPolicy.c', 'B5qProcTop.c', 'B5qLaunchdPolicy.c']


def prepare_headers(sdk, include, hid, package=None):
    import importlib.util
    policy_script=Path(__file__).with_name('update-b5q-launchd-seed.py')
    spec=importlib.util.spec_from_file_location('b5q_policy',policy_script);policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
    if package is not None:policy.POLICY=Path(package)/'b5q-launchd-lite.json'
    include.mkdir(parents=True,exist_ok=True)
    rows=[]
    for i,(name,labels) in enumerate(policy.policies().items()):
        body=policy.merge(b'',labels)
        rows.append('static const unsigned char b5q_policy_'+str(i)+'[]={'+','.join(str(v)for v in body)+'};')
    # Policy values remain generated from the single board JSON. Dynamic
    # opt-in lite labels are generic OS policy, frozen from the selected
    # upstream BootWatchdogPolicy (no sheng clocks/GPIO/storage values).
    current=policy.policies()['disabled.plist']
    rows.append('struct B5qPolicyDefault {const char *name;bool disabled;};')
    rows.append('static const struct B5qPolicyDefault b5q_policy_defaults[]={'+','.join(
        '{'+json.dumps(name)+','+('true' if disabled else 'false')+'}'
        for name,disabled in current.items())+'};')
    rows.append('static const char b5q_lite_jobs[]='+json.dumps(
        (Path(__file__).with_name('b5q-upstream-lite-jobs.txt')).read_text().strip())+';')
    (include/'B5qLaunchdPolicyData.h').write_text('\n'.join(rows)+'\n')
    header = sdk / 'System/Library/Frameworks/Kernel.framework/Headers'
    (include / 'libkern/c++').mkdir(parents=True, exist_ok=True)
    text = (header / 'libkern/c++/OSMetaClass.h').read_text()
    text = text.replace('#if TARGET_OS_IPHONE && !TARGET_OS_SIMULATOR', '#if !XNU_TARGET_OS_OSX')
    text = text.replace('#if TARGET_OS_OSX && defined(__arm64__)', '#if XNU_TARGET_OS_OSX && defined(__arm64__)')
    (include / 'libkern/c++/OSMetaClass.h').write_text(text)
    for source, relative in [(hid / 'IOHIDFamily', 'IOKit/hid'),
                             (hid / 'IOHIDSystem/IOKit/hidsystem', 'IOKit/hidsystem')]:
        target = include / relative
        target.mkdir(parents=True, exist_ok=True)
        for path in source.glob('*.h'):
            shutil.copyfile(path, target / path.name)
    parser = include / 'IOKit/hidsystem/IOHIDDescriptorParser.h'
    parser.write_text(parser.read_text().replace('#if __has_include(<MacTypes.h>)',
                      '#if __has_include(<MacTypes.h>) && !defined(KERNEL)'))
    return header


def flags(sdk, include, header, package, tree, xnu, have_idle=False):
    result = ['-target', 'arm64e-apple-ios27.0', '-isysroot', str(sdk), '-O2',
              '-fptrauth-calls', '-fptrauth-returns', '-fptrauth-intrinsics',
              '-fptrauth-function-pointer-type-discrimination',
              '-std=gnu++17', '-fno-c++-static-destructors', '-fno-exceptions',
              '-fno-rtti', '-fno-common', '-fapple-kext', '-ffreestanding',
              '-mgeneral-regs-only', '-nostdinc++', '-D__PTRAUTH_INTRINSICS__=1',
              '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
              '-Wno-incompatible-sysroot', '-Wno-deprecated-declarations',
              '-Wno-unknown-warning-option', '-Wno-unused-private-field',
              '-Wno-c++11-narrowing', '-Wno-deprecated-enum-enum-conversion',
              '-DB5Q_HAVE_CPU_IDLE_MACH=' + str(int(have_idle))]
    result += ['-D' + key + '=1' for key in ['KERNEL', 'KERNEL_PRIVATE', 'DRIVER_PRIVATE',
               'XNU_KERNEL_PRIVATE', 'XNU_TARGET_OS_OSX', 'PRIVATE', 'MACH_KERNEL_PRIVATE',
               '__arm64__', '__LP64__', '__DARWIN_UNIX03']]
    for path in [include, package, header, xnu / 'pexpert', tree / 'drivers/Adreno740',
                 tree / 'kits/AdrenoFirmware', package / 'B5qUfs', package / 'Sm8550Inputs',
                 tree / 'kits/Sm8550Platform', tree / 'kits/ArmSmmu4K',
                 tree / 'kits/AdrenoPM4', xnu / 'libkern', xnu / 'EXTERNAL_HEADERS']:
        result += ['-I', str(path)]
    return result


def check_kernel_stack(target, llvm):
    """Reject stack probes and bound the emitted iris_media_open frame."""
    import re
    target=Path(target);llvm=Path(llvm)
    undefined=subprocess.check_output([str(llvm/'llvm-nm'),'-u',str(target)],text=True)
    if re.search(r'___chkstk_darwin(?:_probe)?\b',undefined):
        raise ValueError(str(target)+': kernel stack probe reference')
    if target.name!='IrisMedia.o':return dict(stack_probes=False)
    code=subprocess.check_output([str(llvm/'llvm-objdump'),'-d','--no-show-raw-insn',str(target)],text=True)
    found=re.search(r'^([0-9a-f]+) <__Z15iris_media_openjPj>:\n(.*?)(?=^\s*$|^[0-9a-f]+ <|\Z)',code,re.M|re.S)
    if not found:raise ValueError('iris_media_open is missing from '+str(target))
    # Sum immediate downward SP adjustments in the entry prologue before the
    # first call. Reject register/dynamic allocation rather than guessing it.
    frame=0;seen=False
    for line in found[2].splitlines():
        instruction=re.sub(r'^\s*[0-9a-f]+:\s*','',line).split(';',1)[0].strip()
        if re.match(r'bl(?:r|raa|rab)?\b',instruction):break
        if re.match(r'sub\s+sp,',instruction):
            m=re.fullmatch(r'sub\s+sp,\s*sp,\s*#(0x[0-9a-f]+|[0-9]+)(?:,\s*lsl\s*#(0x[0-9a-f]+|[0-9]+))?',instruction)
            if not m:raise ValueError('Unbounded iris_media_open stack adjustment: '+instruction)
            frame+=int(m[1],0)<<(int(m[2],0)if m[2]else 0);seen=True
        for m in re.finditer(r'\[sp,\s*#-(0x[0-9a-f]+|[0-9]+)\]!',instruction):
            frame+=int(m[1],0);seen=True
    if not seen or frame>=1024:raise ValueError('iris_media_open frame must be <1024 bytes, got '+str(frame))
    return dict(stack_probes=False,iris_media_open_frame_bytes=frame)


def compile_object(cxx, cflags, source, target, llvm):
    options = list(cflags)
    stack_guard=source.name=='IrisMedia.cpp' or source.name.startswith('B5qDp')
    if stack_guard:options+=['-Wframe-larger-than=1023','-Werror=frame-larger-than']
    if source.name == 'B5qProcTop.c':
        # Use the pinned source MAC/startup ABI, never an SDK approximation.
        xnu = next(Path(options[i + 1]).parent for i, v in enumerate(options[:-1])
                   if v == '-I' and Path(options[i + 1]).name == 'pexpert')
        options += ['-I', str(xnu), '-I', str(xnu / 'osfmk')]
    if source.suffix == '.c':
        options = [v for v in options if v not in ['-std=gnu++17', '-fno-c++-static-destructors',
                   '-fno-exceptions', '-fno-rtti', '-fapple-kext', '-nostdinc++']]
        options += ['-x', 'c', '-std=gnu11', '-mkernel', '-fptrauth-function-pointer-type-discrimination']
    if source.name == 'NativeHidInput.cpp':
        options += ['-DNATIVE_HID_SOURCE_API=1']
    command = [str(cxx), *options, '-c', str(source), '-o', str(target)]
    target.with_suffix('.command.json').write_text(json.dumps(command, indent=2) + '\n')
    subprocess.run(command, check=True)
    if stack_guard:check_kernel_stack(target,llvm)
    if source.name in ['NativeHidInput.cpp', 'ThermalLevel.cpp', 'QcomDwc3.cpp','B5qUfs.cpp','NativeRamBlock.cpp','B5qDpDisplay.cpp']:
        late = target.with_suffix('.late.o')
        subprocess.run([str(llvm / 'llvm-objcopy'), '--remove-section=__DATA,__mod_init_func',
                       '--globalize-symbol=__GLOBAL__sub_I_' + source.name, str(target), str(late)], check=True)
        return late
    return target


def build_added(package, out, cxx, cflags, llvm, scripts, selected=None):
    from b5q_hid import assembly
    out.mkdir(parents=True, exist_ok=True)
    sources = SOURCES if selected is None else [n for n in SOURCES if n in selected]
    objects = [compile_object(cxx, cflags, package / name, out / (Path(name).stem + '.o'), llvm)
               for name in sources]
    if selected is not None and 'NativeHidInput.cpp' not in selected:
        return objects
    bound = json.loads((scripts / 'hid-bindings-26C5035r.json').read_text())['bindings']
    text, addresses = assembly({n: int(v, 16) for n, v in bound.items()})
    for name, body in [('hid-bindings', text), ('hid-addresses', addresses)]:
        source = out / (name + '.S')
        source.write_text(body)
        target = source.with_suffix('.o')
        subprocess.run([str(cxx), '-target', 'arm64e-apple-ios27.0', '-c', str(source), '-o', str(target)], check=True)
        objects.append(target)
    return objects


def full_build(tree, package, out, scripts):
    """The same SDK-based module recipe from the normal Format 2 builder."""
    cxx = subprocess.check_output(['xcrun', '--find', 'clang++'], text=True).strip()
    sdk = Path(subprocess.check_output(['xcrun', '--sdk', 'macosx', '--show-sdk-path'], text=True).strip())
    llvm = Path(subprocess.check_output(['brew', '--prefix', 'llvm'], text=True).strip()) / 'bin'
    include = out / 'board-include'
    hid = tree / 'refer/IOHIDFamily'
    header = prepare_headers(sdk, include, hid, package)
    # Read definitions in the bootstrap pass's objects, never a prior image.
    from xnu_symbols import OBJ, defined_names
    filelist = tree / OBJ / 'link.filelist'
    paths = [Path(line) for line in filelist.read_text().splitlines() if line]
    processors = [path for path in paths if path.name in ('processor.o', 'processor.cpo') and path.is_file()]
    have_idle = '_sheng_cpu_idle_mach' in defined_names(processors, global_only=True)
    if not have_idle:
        raise SystemExit('Current XNU processor object does not define _sheng_cpu_idle_mach; check bootstrap compilation and patch series')
    cflags = flags(sdk, include, header, package, tree, tree / '.cache/xnu-work', have_idle)
    objects = build_added(package, out / 'board-input', cxx, cflags, llvm, scripts)
    from b5q_wireless import build as build_wireless
    objects += build_wireless(tree,package,out/'wireless')
    from b5q_media import build as build_media
    objects += build_media(tree,package,out/'media',Path(cxx),cflags,llvm)
    # P5 shares the exact original-family ABI generated by the GOP builder.
    # Feature/menu selection controls execution; no secondary controller or
    # EL1 SMMU implementation is introduced here.
    dp_options=[*cflags,'-I',str(tree/'build/native-legacy-display'),
        '-I',str(tree/'drivers/GopFramebuffer'),'-Wno-misleading-indentation',
        '-Wno-missing-field-initializers','-Wno-sign-compare']
    dp_out=out/'displayport';dp_out.mkdir(parents=True,exist_ok=True)
    dp_objects=[compile_object(Path(cxx),dp_options,package/name,dp_out/(Path(name).stem+'.o'),llvm)
        for name in ['B5qDpLink.cpp','B5qDpIrq.cpp','B5qDpDisplay.cpp']]
    (dp_out/'dp-build.json').write_text(json.dumps(dict(hardware_verified=False,
        sources={str(package/name):hashlib.sha256((package/name).read_bytes()).hexdigest()
            for name in ['B5qDpLink.cpp','B5qDpIrq.cpp','B5qDpDisplay.cpp']},
        objects={str(p):hashlib.sha256(p.read_bytes()).hexdigest()for p in dp_objects}),indent=2)+'\n')
    objects+=dp_objects
    (out / 'native-recount-build.json').write_text(json.dumps({
        'B5Q_HAVE_CPU_IDLE_MACH': int(have_idle),
        'current_XNU_processor_objects': {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in processors},
        'objects': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in objects},
    }, indent=2) + '\n')
    return objects


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description='Inspect actual Iris/DP kernel stack safety')
    parser.add_argument('--stack-root',type=Path,required=True)
    parser.add_argument('--llvm',type=Path,required=True)
    args=parser.parse_args()
    objects=[p for p in args.stack_root.rglob('*.o')if p.name=='IrisMedia.o' or p.name.startswith('B5qDp')]
    if not any(p.name=='IrisMedia.o'for p in objects) or not any(p.name.startswith('B5qDp')for p in objects):
        raise SystemExit('Required actual IrisMedia/DP objects missing')
    for path in objects:print('PASS kernel-stack',path.name,check_kernel_stack(path,args.llvm))
