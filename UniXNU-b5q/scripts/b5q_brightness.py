"""Signed board copy of corebrightnessd; original sealed system stays untouched."""
import hashlib,json,plistlib,re,struct,subprocess
from pathlib import Path
from b5q_codesign import set_platform, set_trust_category
ORIGINAL_THIN_SHA='2b1fd87571a8e3e7409e39535ae63380940c12ca9a1ce771ad53d37c689a7bef'
LIBRARY=b'/usr/lib/B5qBL.dylib'

def adapt(data):
    if hashlib.sha256(data).hexdigest()!=ORIGINAL_THIN_SHA:
        raise ValueError('Unqualified26C5035r arm64e corebrightnessd')
    raw=bytearray(data);count,total=struct.unpack_from('<II',raw,16)
    if struct.unpack_from('<III',raw,0)!=(0xfeedfacf,0x100000c,0x80000002):
        raise ValueError('corebrightnessd architecture changed')
    at=32;first=len(raw)
    for _ in range(count):
        cmd,size=struct.unpack_from('<II',raw,at)
        if cmd==0x19:
            for i in range(struct.unpack_from('<I',raw,at+64)[0]):
                sec=at+72+i*80;offset=struct.unpack_from('<I',raw,sec+48)[0]
                if offset:first=min(first,offset)
        at+=size
    size=(24+len(LIBRARY)+1+7)&~7
    if at!=32+total or at+size>first or any(raw[at:at+size]):
        raise ValueError('No qualified empty load-command room')
    raw[at:at+size]=(struct.pack('<6I',0xc,size,24,2,0x10000,0x10000)+LIBRARY+b'\0').ljust(size,b'\0')
    struct.pack_into('<II',raw,16,count+1,total+size)
    return bytes(raw)

def build(os_root,out,package):
    out,package=Path(out),Path(package)
    lib=out/'lib/B5qBL.dylib';daemon=out/'libexec/corebrightnessd'
    lib.parent.mkdir(parents=True,exist_ok=True);daemon.parent.mkdir(parents=True,exist_ok=True)
    original=Path(os_root)/'usr/libexec/corebrightnessd'
    subprocess.run(['lipo',original,'-thin','arm64e','-output',daemon],check=True)
    def ents(p):return plistlib.loads(subprocess.check_output(['codesign','--display','--entitlements',':-',str(p)]))
    before=ents(daemon);daemon.write_bytes(adapt(daemon.read_bytes()));daemon.chmod(0o755)
    subprocess.run(['xcrun','clang','-target','arm64e-apple-macos27.0','-fobjc-arc','-O2','-Wall','-Wextra','-Werror',
                    '-dynamiclib','-framework','Foundation','-install_name',LIBRARY.decode(),
                    package/'B5qBacklightMode.m','-o',lib],check=True)
    subprocess.run(['codesign','--force','--sign','-','--pagesize','4096','--identifier','org.unixnu.b5q.backlight',lib],check=True)
    subprocess.run(['codesign','--force','--sign','-','--pagesize','4096','--preserve-metadata=identifier,entitlements,flags',daemon],check=True)
    if ents(daemon)!=before:raise ValueError('CoreBrightness original entitlements changed')
    set_platform(daemon,27)
    files={}
    for p in [lib,daemon]:
        subprocess.run(['codesign','--verify','--strict',p],check=True)
        detail=subprocess.run(['codesign','--display','--verbose=4',p],capture_output=True,text=True,check=True).stderr
        m=re.search(r'^CDHash=([0-9a-f]{40})$',detail,re.M)
        if not m:raise ValueError('Missing brightness owner signature')
        files[str(p.relative_to(out))]=dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size,cdhash=m[1])
    report=dict(original_thin_sha256=ORIGINAL_THIN_SHA,files=files,entitlements_preserved=True,hardware_verified=False,
                scope='corebrightnessd initBLControl3->1 only; no MobileGestalt/AMFI/ADT change')
    (out/'brightness.json').write_text(json.dumps(report,indent=2)+'\n')
    return report

def qualify_trust(source,destination,files):
    """Use the same platform-binary trust contract as the native BT daemon.

    A daemon carrying Apple's preserved private entitlements needs category1;
    merely adding a generic category0 dylib hash does not confer that contract.
    The original code signature/pages are still checked by AMFI normally.
    """
    daemon=files['libexec/corebrightnessd']
    return set_trust_category(source,destination,daemon['cdhash'],1)
