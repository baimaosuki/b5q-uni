"""Pinned NativeMetal V2 component builder, called by b5q_display.py only."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import sys

NATIVE_METAL_COMMIT='b17c4b77bed15a6de105e2e8712ad1bd095e19e8'
MESA_COMMIT='85fda3b36405bcaea8bffc64aa4f2651dc90770d'
MESA_LIBS=(
 'src/freedreno/ir3/libfreedreno_ir3.a','src/freedreno/isa/libir3encode.a','src/freedreno/isa/libir3decode.a',
 'src/freedreno/common/libfreedreno_common.a','src/compiler/nir/libnir.a','src/compiler/isaspec/libisaspec.a',
 'src/compiler/libcompiler.a','src/util/libmesa_util.a','src/c11/impl/libmesa_util_c11.a',
 'src/util/libmesa_util_simd.a','src/util/blake3/libblake3.a')
PM4=('ib_writer','emitter','sysmem_3d','gmem_a740','ubwc_a740','descriptors_a740')
AIR=('mtlb_parser','bitcode_reader','air_metadata','air_to_nir','ir3_pipeline','air_to_nir_cabi','air_cache')

def run(*cmd,**kw):
    subprocess.run(list(map(str,cmd)),check=True,**kw)

def read(*cmd):
    return subprocess.check_output(list(map(str,cmd)),text=True).strip()

def mesa_environment(venv):
    # Meson's executable generators use /usr/bin/env python3 at build time,
    # independently of the interpreter that ran Meson during configuration.
    return dict(os.environ,PATH=str(Path(venv)/'bin')+os.pathsep+os.environ['PATH'])

def dependencies(raw):
    magic,cpu,subtype=struct.unpack_from('<III',raw)
    if (magic,cpu,subtype&0xffffff)!=(0xfeedfacf,0x100000c,2):raise ValueError('V2 must be thin arm64e Mach-O')
    at=32;names=[]
    for _ in range(struct.unpack_from('<I',raw,16)[0]):
        kind,size=struct.unpack_from('<II',raw,at)
        if size<8 or at+size>len(raw):raise ValueError('Invalid Mach-O command')
        if kind in (12,0x80000018,0x8000001f):
            offset=struct.unpack_from('<I',raw,at+8)[0]
            if offset<24 or offset>=size:raise ValueError('Invalid dylib command')
            names.append(raw[at+offset:at+size].split(b'\0')[0].decode())
        at+=size
    if any(any(n in name.lower() for n in ('vulkan','turnip','libllvm','metal2vulkan','/m2v')) for name in names):
        raise ValueError('V2 depends on a forbidden V1/Vulkan/LLVM library')
    return names

def scanout_metallib(bitcode):
    """Same MTLB records as V2's AIR wrapper; both existing scanout kernels."""
    records=[]
    for name in (b'scanout_convert',b'scanout_opaque'):
        def tag(t,data):return t+struct.pack('<H',len(data))+data
        r=b''.join((tag(b'NAME',name+b'\0'),tag(b'TYPE',b'\x02'),
            tag(b'HASH',hashlib.sha256(bitcode).digest()),tag(b'MDSZ',struct.pack('<Q',len(bitcode))),
            tag(b'OFFT',bytes(24)),tag(b'VERS',struct.pack('<4H',2,6,3,1)),b'ENDT'))
        records.append(struct.pack('<I',4+len(r))+r)
    functions=b''.join(records);bc_at=92+len(functions)
    return (b'MTLB'+struct.pack('<3HBB2H',0x8001,2,7,0,0x81,15,0)+
        struct.pack('<9Q',bc_at+len(bitcode),88,len(functions),0,0,0,0,bc_at,len(bitcode))+
        struct.pack('<I',len(records))+functions+bitcode)

def prepare_source(tree,device,source=None):
    from b5q_display import apply_mesa,load
    tree,device=Path(tree),Path(device)
    clean=Path(source) if source else tree/'.cache/NativeMetal'
    if source:
        if read('git','-C',clean,'rev-parse','HEAD')!=NATIVE_METAL_COMMIT:raise ValueError('NativeMetal pin differs')
        if read('git','-C',clean,'status','--porcelain'):raise ValueError('NativeMetal input cache is dirty')
    else:load(tree/'scripts/build-boot-runtime.py').checkout(clean,dict(repository='https://github.com/UniXNU/NativeMetal.git',commit=NATIVE_METAL_COMMIT))
    patch=device/'patches/tools/b5q-native-metal-v2.patch'
    key=hashlib.sha256(patch.read_bytes()).hexdigest()[:16]
    prepared=tree/'.cache'/('NativeMetal-b5q-'+key)
    if not prepared.exists():
        run('git','clone','--quiet','--shared',clean,prepared)
        run('git','-C',prepared,'checkout','--quiet','--detach',NATIVE_METAL_COMMIT)
    apply_mesa(prepared,[patch],NATIVE_METAL_COMMIT)
    if json.loads((prepared/'manifests/mesa_pin.json').read_text())['mesa_commit']!=MESA_COMMIT:raise ValueError('V2 Mesa pin differs')
    return prepared

def prepare_scanout_headers(tree,device,build):
    # These are the same board-patched generic presenter and wire ABI used by
    # V1. Apply its async fence patch in isolation, with no V1 frontend/runtime.
    presenter=build/'AdrenoMetal';presenter.mkdir(parents=True,exist_ok=True)
    for name in ('GpuScanoutClient.h','GpuScanoutPresenter.h'):
        shutil.copyfile(tree/'drivers/AdrenoMetal'/name,presenter/name)
    run('git','init','--quiet',build)
    run('git','-C',build,'apply','--include=AdrenoMetal/GpuScanoutClient.h','--include=AdrenoMetal/GpuScanoutPresenter.h',
        '--directory=AdrenoMetal',device/'patches/tools/b5q-async-scanout.patch')
    # V2 uses native queue retirement; these optional V1-wide diagnostic
    # callbacks have no implementation in the standalone V2 executable.
    p=presenter/'GpuScanoutClient.h';text=p.read_text()
    text,n=re.subn(r'^extern "C" void NB(?:WaitInFlight|TraceSwap)\([^\n]*;\n','',text,flags=re.M)
    if n!=2:raise ValueError('Scanout diagnostic declarations changed')
    for hook in ('        if (NBWaitInFlight) NBWaitInFlight(offeredUs);\n',
                 '                const uint64_t copiedUs=clock_gettime_nsec_np(CLOCK_UPTIME_RAW)/1000;\n',
                 '                if(NBTraceSwap)NBTraceSwap(pendingOffered_,copiedUs,clock_gettime_nsec_np(CLOCK_UPTIME_RAW)/1000,\n                    (uint32_t)pendingSwap_.sequence,(uint32_t)result);\n'):
        if text.count(hook)!=1:raise ValueError('Async scanout adaptation no longer matches')
        text=text.replace(hook,'')
    p.write_text(text)
    p=presenter/'GpuScanoutPresenter.h';text=p.read_text()
    text=text.replace(' __attribute__((weak_import))','').replace('        if (!nmb_scanout_convert_air || !native_bridge_metal_library_with_air) return false;\n','')
    p.write_text(text)
    return presenter


def stage_scanout(tree,device,build):
    prepare_scanout_headers(tree,device,build)
    gop=build/'GopFramebuffer';gop.mkdir(exist_ok=True)
    for name in ('NativeGOPWire.h','NativeHalfCodes.h'):shutil.copyfile(tree/'drivers/GopFramebuffer'/name,gop/name)
    assembler=shutil.which('llvm-as') or '/opt/homebrew/opt/llvm/bin/llvm-as'
    bc=build/'scanout.bc';run(assembler,tree/'drivers/AdrenoMetal/shaders/scanout_convert.ll','-o',bc)
    mtlb=scanout_metallib(bc.read_bytes());(build/'scanout.metallib').write_bytes(mtlb)
    (build/'B5qScanoutAir.h').write_text('static const unsigned char b5qScanoutAir[]={'+','.join(map(str,mtlb))+'};\n')

def build(tree,out,source=None):
    from b5q_display import load,sha,runtime_source_id,apply_mesa
    from b5q_codesign import inspect_code_directories
    tree,out=Path(tree).resolve(),Path(out).resolve();device=Path(__file__).resolve().parents[1]
    if sys.platform!='darwin':raise ValueError('V2 full linkage requires the macOS arm64e runner')
    if out.exists():raise ValueError('Use a new overlay output directory')
    native=prepare_source(tree,device,source)
    upstream=load(tree/'scripts/build-boot-runtime.py')
    pins=json.loads((tree/'scripts/data/adreno-compiler-inputs.json').read_text())
    if pins['mesa']['commit']!=MESA_COMMIT:raise ValueError('UniXNU Mesa pin differs')
    mesa=tree/'.cache/mesa-work';upstream.checkout(mesa,pins['mesa'])
    apply_mesa(mesa,[tree/p for p in pins['patches']],MESA_COMMIT)
    venv=tree/'.cache/mesa-venv'
    if not (venv/'bin/python').is_file():
        run(sys.executable,'-m','venv',venv)
        run(venv/'bin/python','-m','pip','install','-r',tree/'scripts/requirements-adreno-compiler.txt')
    # Configure the existing Darwin IR3 compiler, build only the eleven static
    # targets. The Vulkan ICD is neither compiled nor linked into this plugin.
    run(sys.executable,tree/'scripts/build-turnip-darwin.py','--target','macos27','--configure-only')
    mesa_build=tree/'build/mesa-tu-macos27'
    run('ninja','-C',mesa_build,'-j6',*MESA_LIBS,env=mesa_environment(venv))
    out.mkdir(parents=True);build_dir=out/'objects';build_dir.mkdir()
    stage_scanout(tree,device,build_dir)
    sdk=read('xcrun','--sdk','macosx','--show-sdk-path')
    base=['xcrun','clang++','-target','arm64e-apple-macos27.0','-isysroot',sdk,'-O2','-g',
        '-fstack-protector-strong','-Wall','-Wextra','-Werror','-Wno-missing-field-initializers','-std=c++20']
    includes=['-I'+str(native/p) for p in ('schema/include','cpp/pm4-a740/include','cpp/pm4-a740/third_party/mesa-registers/generated','objc/NativeAdrenoMetalV2','cpp/air-to-nir/include')]
    includes+=['-I'+str(build_dir),'-I'+str(device/'package')]
    def compile_one(item):
        src,extra=item;obj=build_dir/(src.stem+'.o')
        run(*base,*includes,*extra,'-c',src,'-o',obj);return obj
    jobs=[(native/'cpp/pm4-a740/src'/(n+'.cpp'),[])for n in PM4]
    flags=['-DHAVE_FUNC_ATTRIBUTE_PACKED=1','-DNM_AIR_HAS_MESA=1','-DNDEBUG',
        '-DUTIL_ARCH_LITTLE_ENDIAN=1','-DUTIL_ARCH_BIG_ENDIAN=0','-DHAVE_PTHREAD=1',
        '-DHAVE_TIMESPEC_GET=1','-DHAVE_STRUCT_TIMESPEC=1','-I'+str(native/'cpp/air-to-nir/src')]
    for root,subdirs in ((mesa,('include','src','src/compiler','src/compiler/nir','src/freedreno','src/freedreno/common','src/freedreno/ir3')),
            (mesa_build,('src','src/compiler','src/compiler/nir','src/freedreno/ir3','src/freedreno/isa'))):
        for sub in subdirs:flags+=['-isystem',str(root/sub)]
    jobs += [(native/'cpp/air-to-nir/src'/(n+'.cpp'),flags)for n in AIR]
    jobs += [(native/'objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm',['-fobjc-arc','-fblocks','-Wno-deprecated-declarations'])]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4)as pool:objects=list(pool.map(compile_one,jobs))
    boundary=build_dir/'RustPacBoundary.o'
    run('xcrun','clang',*base[2:-1],'-std=c11','-c',native/'objc/NativeAdrenoMetalV2/RustPacBoundary.c','-o',boundary)
    cargo_target=tree/'build/native-metal-v2-cargo'
    env=dict(os.environ,RUSTC_BOOTSTRAP='1',CARGO_TARGET_DIR=str(cargo_target),
        CARGO_ENCODED_RUSTFLAGS='-C\x1fllvm-args=-enable-machine-outliner=never',MACOSX_DEPLOYMENT_TARGET='27.0')
    env.pop('RUSTFLAGS',None)
    run('cargo','+1.98.0','-Z','build-std=std,panic_unwind','build','--locked','--release',
        '--target','arm64e-apple-darwin','--manifest-path',native/'Cargo.toml','-p','native-metal-v2-ffi',env=env)
    rust=cargo_target/'arm64e-apple-darwin/release/libnative_metal_v2_ffi.a'
    renamed=build_dir/'libnative_metal_v2_pac.a'
    renames={'_pthread_create':'_nmb_pac_pthread_create','__tlv_atexit':'_nmb_pac_tlv_atexit',
        '_atexit':'_nmb_pac_atexit','___cxa_atexit':'_nmb_pac_cxa_atexit',
        '__dyld_register_func_for_add_image':'_nmb_pac_dyld_register_func_for_add_image',
        '__Unwind_Backtrace':'_nmb_pac_Unwind_Backtrace','_dlsym':'_nmb_pac_dlsym'}
    objcopy=shutil.which('llvm-objcopy') or '/opt/homebrew/opt/llvm/bin/llvm-objcopy'
    run(objcopy,*['--redefine-sym='+k+'='+v for k,v in renames.items()],rust,renamed)
    bundle=out/'NativeAdrenoMetal.bundle';code=bundle/'Contents/MacOS';code.mkdir(parents=True)
    plist=dict(CFBundleExecutable='NativeAdrenoMetal',CFBundleIdentifier='org.blu-sharky.NativeAdrenoMetal',
        CFBundlePackageType='BNDL',CFBundleVersion='2',CFBundleShortVersionString='2.0',LSMinimumSystemVersion='27.0',NSPrincipalClass='NativeAdrenoMetalDevice')
    (bundle/'Contents/Info.plist').write_bytes(plistlib.dumps(plist))
    exe=code/'NativeAdrenoMetal';linkmap=out/'NativeAdrenoMetal.map'
    run(*base,'-bundle',*objects,boundary,renamed,*[mesa_build/p for p in MESA_LIBS],'-lz',
        '-Wl,-map,'+str(linkmap),'-Wl,-dead_strip','-lobjc','-framework','Foundation','-framework','Metal',
        '-framework','IOSurface','-framework','IOKit','-framework','OSLog','-F'+sdk+'/System/Library/PrivateFrameworks',
        '-Wl,-weak_framework,IOGPU','-o',exe)
    run(sys.executable,tree/'scripts/rust-pac-rewrite.py',exe,linkmap,renamed.name)
    run(sys.executable,tree/'scripts/rust-pac-rewrite.py','--audit-only',exe,linkmap,renamed.name)
    run('strip','-x',exe)
    exe_bytes=exe.read_bytes()
    if b'native-metal: SDR layer format' not in exe_bytes or b'supportsExtendedXR10Formats' not in exe_bytes:
        raise ValueError('Linked V2 frontend lacks SDR XR10 guard')
    resources=bundle/'Contents/Resources';resources.mkdir()
    (resources/'gpu-build.json').write_text(json.dumps(dict(target='macos27',driver_arch='NativeAdrenoMetalV2',
        native_metal_commit=NATIVE_METAL_COMMIT,mesa_commit=MESA_COMMIT),indent=2)+'\n')
    run('codesign','--force','--sign','-','--pagesize','4096','--identifier',plist['CFBundleIdentifier'],bundle)
    run('codesign','--verify','--strict',bundle)
    dirs=inspect_code_directories(exe.read_bytes())
    if not dirs or any(not d['page_hashes_valid'] or exe.read_bytes()[d['offset']+39]!=12 for d in dirs):raise ValueError('V2 CodeDirectory failed')
    deps=dependencies(exe.read_bytes());run('otool','-L',exe)
    files={str(p.relative_to(out)):dict(sha256=sha(p),bytes=p.stat().st_size)for p in sorted(bundle.rglob('*'))if p.is_file()}
    (out/'NativeAdrenoMetal.publish').write_text('NativeAdrenoMetalV2\n')
    (out/'overlay.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,driver_arch='NativeAdrenoMetalV2',
        native_metal_commit=NATIVE_METAL_COMMIT,mesa_commit=MESA_COMMIT,files=files,cdhashes=sorted({d['cdhash']for d in dirs}),
        library_cdhashes=[],CodeDirectories=dirs,dependencies=deps,
        baseline_metal_source_sha256=runtime_source_id(tree),target='/System/Library/Extensions/NativeAdrenoMetal.bundle',storage_target='/System/Volumes/Data/Library/GPUBundles/NativeAdrenoMetal.bundle'),indent=2)+'\n')
    print('PASS NativeMetal V2 arm64e single executable, static IR3, PAC and signed page hashes')
