#!/usr/bin/env python3
"""Read-only original 26C5035r Objective-C method evidence; never patches images."""
import argparse, hashlib, json, struct
from pathlib import Path
import b5q_cache_audit as c

opt = c.region + struct.unpack_from('<Q', c.main, 464)[0]
selectors = c.region + struct.unpack('<Q', c.read(opt + 48, 8))[0]
method_types = {}

def symbols(groups):
    """Read original cache nlists, including local function names."""
    rows=[]
    for image,va in c.images.items():
        if not any('/'+g+'.framework/'in image or image.endswith('/'+g) for g in groups):continue
        b=c.read(va+32,struct.unpack('<I',c.read(va+20,4))[0]);at=0;table=link=None
        for _ in range(struct.unpack('<I',c.read(va+16,4))[0]):
            cmd,size=struct.unpack_from('<II',b,at)
            if cmd==0x19 and b[at+8:at+24].split(b'\0')[0]==b'__LINKEDIT':link=struct.unpack_from('<3Q',b,at+24)
            if cmd==2:table=struct.unpack_from('<4I',b,at+8)
            at+=size
        if not table or not link:continue
        delta=link[0]-link[2];so,count,stroff,_=table;tab=c.read(delta+so,count*16)
        for n in range(count):
            idx,typ,section,desc,address=struct.unpack_from('<IBBHQ',tab,n*16)
            if idx and address:rows.append(dict(image=image,address=address,name=c.string(delta+stroff+idx),type=typ,section=section))
    return rows

def selector_stub(address):
    """Decode direct-selector Objective-C shared-cache stubs."""
    try:
        ins=list(c.cs.disasm(c.read(address,12),address))
        if len(ins)>=2 and ins[0].mnemonic=='adrp'and ins[0].op_str.startswith('x1,')and ins[1].mnemonic=='add':
            return c.string(ins[0].operands[1].imm+ins[1].operands[2].imm)
    except ValueError:pass
    return None

def annotate(address,size,names):
    out=[]
    for ins in c.cs.disasm(c.read(address,size),address):
        line=f'{ins.address:#x}: {ins.mnemonic} {ins.op_str}'
        if ins.mnemonic in ('bl','b'):
            target=ins.operands[0].imm;name=names.get(target)or selector_stub(target)
            if not name:
                # Authenticated dyld import stub -> pointer -> native symbol.
                try:
                    stub=list(c.cs.disasm(c.read(target,16),target))
                    if stub[0].mnemonic=='adrp'and stub[1].mnemonic=='add':
                        slot=stub[0].operands[1].imm+stub[1].operands[2].imm
                        name=names.get(c.ptr(slot))
                except (ValueError,IndexError):pass
            if name:line+=' ; '+name
        out.append(line)
    return out

def string_references(groups,terms):
    """Find original C/CF string references from nearby ADRP+ADD/LDR pairs."""
    rows=[]
    for image,va in c.images.items():
        if not any('/'+g+'.framework/'in image for g in groups):continue
        sections=c.sections(va);targets={}
        for _,sec,start,size in sections:
            if sec not in ('__cstring','__objc_methname'):continue
            data=c.read(start,size)
            for term in terms:
                at=0
                while (at:=data.find(term.encode()+b'\0',at))>=0:
                    targets.setdefault(start+at,[]).append(term);at+=1
        for _,sec,start,size in sections:
            if sec!='__cfstring':continue
            for at in range(start,start+size,32):
                address=c.ptr(at+16)
                if address in targets:targets.setdefault(at,[]).extend(targets[address])
        if not targets:continue
        for _,sec,start,size in sections:
            if sec!='__text':continue
            data=c.read(start,size)
            for off in range(0,len(data)-24,4):
                word=struct.unpack_from('<I',data,off)[0]
                if word&0x9f000000!=0x90000000:continue
                imm=((word>>29)&3)|((word>>5)&0x7ffff)<<2
                if imm&(1<<20):imm-=1<<21
                page=((start+off)&~4095)+(imm<<12);reg=word&31
                for d in range(4,24,4):
                    nxt=struct.unpack_from('<I',data,off+d)[0];target=None
                    if (nxt>>5)&31!=reg:continue
                    if nxt&0xff000000==0x91000000:target=page+((nxt>>10)&4095)*(4096 if nxt&(1<<22)else 1)
                    elif nxt&0xffc00000==0xf9400000:
                        try:target=c.ptr(page+((nxt>>10)&4095)*8)
                        except ValueError:pass
                    if target in targets:rows.append(dict(image=image,pc=hex(start+off+d),target=hex(target),terms=targets[target]))
    return rows

def selector_calls(groups, wanted):
    """Locate native direct-selector calls, retaining their real argument setup."""
    rows=[]
    for image,va in c.images.items():
        if not any('/'+g+'.framework/'in image for g in groups):continue
        for _,section,start,size in c.sections(va):
            if section!='__text':continue
            data=c.read(start,size)
            for off in range(0,len(data)-4,4):
                word=struct.unpack_from('<I',data,off)[0]
                if word&0xfc000000!=0x94000000:continue
                imm=word&0x3ffffff
                if imm&(1<<25):imm-=1<<26
                target=start+off+imm*4
                selector=selector_stub(target)
                if selector in wanted:
                    begin=max(start,start+off-32);length=min(size-(begin-start),96)
                    blob=c.read(begin,length)
                    rows.append(dict(image=image,pc=hex(start+off),selector=selector,
                                     sha256=hashlib.sha256(blob).hexdigest(),
                                     instructions=annotate(begin,length,{})))
    return rows

def methods(ml):
    if not ml:
        return []
    if ml & 1:
        h = ml & ~1
        _, n = struct.unpack('<II', c.read(h, 8))
        e = h + n * 8
        ml = e + (struct.unpack('<q', c.read(e, 8))[0] >> 16)
    flags, count = struct.unpack('<II', c.read(ml, 8))
    stride = flags & 0xfffc
    if count > 4096 or stride not in (12, 24):
        return []
    out = []
    for i in range(count):
        e = ml + 8 + i * stride
        if flags & 0x80000000:
            no, ty, im = struct.unpack('<Iii', c.read(e, 12))
            name = c.string(selectors + no) if flags & 0x40000000 else c.string(c.ptr(e + struct.unpack('<i', c.read(e, 4))[0]))
            imp = e + 8 + im
            # objc4 small direct methods store selector/type offsets relative
            # to the shared selector base (0x40000000 / 0x20000000 flags).
            types = c.string(selectors + (ty & 0xffffffff)) if flags & 0x20000000 else c.string(e + 4 + ty)
        else:
            name, imp = c.string(c.ptr(e)), c.ptr(e + 16)
            types = c.string(c.ptr(e + 8))
        method_types[imp] = types
        out.append((name, imp))
    return out

def classes(image):
    for _, sec, addr, size in c.sections(c.images[image]):
        if sec != '__objc_classlist':
            continue
        for e in range(addr, addr + size, 8):
            instance = c.ptr(e)
            for meta, cls in ((False, instance), (True, c.ptr(instance))):
                ro = c.ptr(cls + 32) & 0x7ffffffffff8
                name = c.string(c.ptr(ro + 24))
                for sel, imp in methods(c.ptr(ro + 32)):
                    yield name, meta, sel, imp
    # Apple often implements volume helpers in ObjC categories rather than
    # the base class's method list. Include them in read-only ABI discovery.
    for _,sec,addr,size in c.sections(c.images[image]):
        if sec not in ('__objc_catlist','__objc_nlcatlist'):continue
        for e in range(addr,addr+size,8):
            category=c.ptr(e);cls=c.ptr(category+8)
            ro=(c.ptr(cls+32)&0x7ffffffffff8) if cls else 0
            name=(c.string(c.ptr(ro+24))if ro else 'external-class')+'('+c.string(c.ptr(category))+')'
            for meta,offset in ((False,16),(True,24)):
                for sel,imp in methods(c.ptr(category+offset)):
                    yield name,meta,sel,imp

def collect(groups, size=512):
    rows = []
    for image in c.images:
        if not any('/' + group + '.framework/' in image for group in groups):
            continue
        for cls, meta, selector, imp in classes(image):
            if cls not in ('NSScreen','BrightnessSystemInternal','VMBLControl',
                           'IFDTarget','IFDCustomizationController','IFDTargetController',
                           'IFDiskObject','IFDiskManager','PKDistributionController','PKInstallAnalyzer') and not any(
                    word in selector.lower() for word in ('rootvolume','rootdisk','systemvolume','datavolume','bootvolume','volumegroup','volumecheck','isvirtual','hasextendedcolordisplay','_updatemetalview','iswidegamut')):
                continue
            data = c.read(imp, size)
            rows.append(dict(image=image, cls=cls, meta=meta, selector=selector,
                             imp=hex(imp), types=method_types[imp], bytes_sha256=hashlib.sha256(data).hexdigest(),
                             instructions=[f'{p:#x}: {m} {o}' for p, _, m, o in c.cs.disasm_lite(data, imp)]))
    return rows

def focused_slices():
    """Whole relevant original branch ranges, including later rejection gates.

    These are evidence, not a substitute implementation of Installer or APFS.
    An emulated first gate passing cannot mark full target acceptance PASS.
    """
    ranges=[
        ('Installer-target-controller',0x29607e348,0x650),
        ('Installer-isRootVolume',0x296035c94,0x100),
        ('Installer-isROSVSystemVolume',0x296035f2c,0x130),
        ('Installer-rootVolumeIsReadOnly',0x296036ddc,0x130),
        ('AppKit-screen-profile-construction',0x18b3b587c,0x220),
        ('AppKit-NSScreen-colorSpace',0x18b3b16c0,0x50),
        ('AppKit-NSScreen-canRepresentDisplayGamut',0x18b3b3080,0x78),
        ('AppKit-color-space-adaptation',0x18a3dba6c,0x1c0),
        ('Tungsten-hasExtendedColorDisplay',0x227e48af0,0x8c),
        ('Tungsten-updateMetalView-format-selection',0x227e4b5c0,0x3c),
        ('CoreBrightness-virtual-device-selection',0x1be7b7ca0,0x34),
        ('CoreBrightness-initBLControl',0x1be7b7da4,0x340),
    ]
    result=[]
    for name,va,size in ranges:
        data=c.read(va,size)
        result.append(dict(name=name,address=hex(va),bytes=size,
                           sha256=hashlib.sha256(data).hexdigest(),
                           instructions=[f'{p:#x}: {m} {o}' for p,_,m,o in c.cs.disasm_lite(data,va)]))
    return dict(original_cache=True,read_only=True,hardware_verified=False,
                full_Installer_target_acceptance='NOT_PROVEN',ranges=result)

def extended_slices():
    """Native consumers of display metadata and the remaining volume gates."""
    ranges=[
        ('IOKit-display-attributes-merge',0x184ed6c60,0x4c),
        ('IOKit-display-attribute-copy-callback',0x184ed5b90,0x14),
        ('ColorSync-read-DisplayCSProfile',0x184d73050,0x2c),
        ('SkyLight-copy-display-colour-space',0x1828545a0,0xa0),
        ('AppKit-working-colour-space',0x18a3dba6c,0x1b4),
        ('AppKit-screen-can-represent-gamut',0x18b3b3080,0x78),
        ('CoreGraphics-is-wide-gamut',0x181f274d4,0x84),
        ('Installer-rootonly-and-readonly-gates',0x29607e348,0x220),
        ('Installer-system-role-gate',0x296035f2c,0x68),
        ('Installer-filesystem-locked-gate',0x2960359c0,0xb0),
        ('DiskManagement-writable-volume',0x1b59c76d0,0x2a0),
        ('DiskManagement-system-role-query',0x1b5a1b894,0x1b0),
        ('DiskManagement-real-APFS-role-query',0x1b59d79b0,0x240),
        ('PackageKit-system-data-path-and-firmlinks',0x1b54f61b0,0x150),
        ('IASFilesystemUtils-real-System-role',0x1c9a05e8c,0x4c),
        ('IASFilesystemUtils-real-group-peer',0x1c9a05a7c,0x26c),
        ('IASFilesystemUtils-firmlink-map',0x1c9a05f28,0x7a0),
        ('MemoryResourceException-create-from-task',0x2134c48c0,0x180),
        ('MemoryResourceException-memgraph-wrapper',0x2134c6568,0x108),
        ('MemoryResourceException-VMU-scan',0x2134c1724,0x3b0),
    ]
    n={r['address']:r['name']for r in symbols([
        'IOKit','ColorSync','SkyLight','AppKit','CoreGraphics','Install',
        'PackageKit','DiskManagement','IASUtilitiesCore','APFS','CoreFoundation','libMemoryResourceException.dylib','Symbolication'])}
    rows=[]
    for name,va,size in ranges:
        blob=c.read(va,size)
        rows.append(dict(name=name,address=hex(va),bytes=size,
                         sha256=hashlib.sha256(blob).hexdigest(),instructions=annotate(va,size,n)))
    keys={}
    for name,va in [('IODisplayAttributes',0x1e242bd58),('DisplayCSProfile',0x1e2426308)]:
        value=c.string(c.ptr(va+16))
        if value!=name:raise ValueError('original CFString identity mismatch: '+name)
        keys[name]=dict(address=hex(va),value=value)
    calls=selector_calls(['IconRendering','CoreUI','RenderBox'],
                         ['supportsFamily:','supportsFeatureSet:','supportsExtendedXR10Formats'])
    return dict(original_cache=True,read_only=True,hardware_verified=False,
                full_Installer_target_acceptance='NOT_PROVEN',ranges=rows,keys=keys,icon_capability_calls=calls)

def bond_abi(image_path):
    """Read the SHA-qualified daemon's actual ObjC type encodings/IMPs."""
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'sources/UniXNU-sheng/drivers/QcaBluetooth/tools'))
    import native_macos27 as native
    im=native.NativeImage(image_path)
    def ptr(va):
        raw=struct.unpack_from('<Q',im.data,im.offset(va))[0]
        if va in im.fixups:
            if raw&(1<<62):raise ValueError('unexpected bound ObjC metadata')
            return im.base+(raw&((1<<32)-1) if raw&(1<<63) else raw&((1<<43)-1))
        return raw
    def string(va):
        at=im.offset(va);return im.data[at:im.data.index(0,at)].decode()
    rows=[]
    for section in im.sections:
        if section['name']!='__objc_classlist':continue
        for at in range(section['address'],section['address']+section['size'],8):
            cls=ptr(ptr(at));ro=ptr(cls+32)&~7
            if string(ptr(ro+24))!='CBNVRAMManager':continue
            ml=ptr(ro+32);flags,count=struct.unpack_from('<II',im.data,im.offset(ml));stride=flags&0xfffc
            if count>128 or stride not in (12,24):raise ValueError('unsupported bond method list')
            for i in range(count):
                e=ml+8+i*stride
                if flags&0x80000000:
                    no,ty,imp=struct.unpack_from('<iii',im.data,im.offset(e))
                    name,types,pc=string(ptr(e+no)),string(e+4+ty),e+8+imp
                else:name,types,pc=string(ptr(e)),string(ptr(e+8)),ptr(e+16)
                rows.append(dict(selector=name,types=types,imp=hex(pc)))
    if not rows:raise ValueError('native CBNVRAMManager missing')
    return dict(original_sha256=native.ORIGINAL_SHA256,methods=rows)

if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--groups', default='CoreBrightness,AppKit,CoreDisplay,Install,DistributionKit,PackageKit,DiskManagement,StorageKit')
    p.add_argument('--focused',action='store_true')
    p.add_argument('--extended',action='store_true')
    p.add_argument('--bond-abi',type=Path)
    a = p.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if a.bond_abi:result=bond_abi(a.bond_abi)
    elif a.focused:result=focused_slices()
    elif a.extended:result=extended_slices()
    else:result=dict(original_cache=True,read_only=True,methods=collect(a.groups.split(',')))
    a.out.write_text(json.dumps(result,indent=2)+'\n')
    print('Saved original binary evidence to',a.out)
