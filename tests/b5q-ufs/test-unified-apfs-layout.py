#!/usr/bin/env python3
"""Execute the real offline planner/GPT checks; never opens a device."""
from pathlib import Path
import copy
import hashlib
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib

R=Path(__file__).resolve().parents[2]
W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-unified-apfs-plan-tests'))
W.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
import b5q_apfs_layout as m

source=json.loads((R/'scripts/b5q-install/gpt-input.json').read_text())
checks=[]
def ok(name):checks.append(dict(name=name,passed=True))
def reject(call):
    try:call()
    except ValueError:return
    raise AssertionError('Unsafe input was accepted')

plan=m.layout(source)
assert plan['target']['bytes']==230390984704
assert plan['target']['first_lba']==3406336 and plan['target']['last_lba']==59654134
assert plan['target']['blocks']==56247799
assert plan['old']['intervening_unallocated_bytes']==8*2**30
assert plan['target']['bytes']+plan['reserved_tail']['bytes']==plan['old']['userdata_bytes']+plan['old']['macosroot_bytes']+8*2**30
assert plan['target']['APFS_physical_store_first_lba']==3406336
assert plan['target']['APFS_physical_store_last_lba']==59654134
assert plan['target']['APFS_physical_store_bytes']==plan['target']['bytes']
assert plan['target']['APFS_physical_store_blocks']==plan['target']['blocks']
assert not plan['target']['legacy_1MiB_B5QDATA1_envelope_retained']
assert not plan['deployable'] and not plan['phone_accessed'] and not plan['GPT_written']
assert {'System','Data','Preboot','Recovery','VM','Update'}=={v['role']for v in plan['target']['volumes']}
ok('exact-merged-capacity-gap-native-APFS-offset-and-roles')
reserve=plan['reserved_tail'];merged=plan['merged_extent']
assert (merged['first_lba'],merged['last_lba'],merged['blocks'],merged['bytes'])==(3406336,62275574,58869239,241128402944)
assert (reserve['first_lba'],reserve['last_lba'],reserve['blocks'],reserve['bytes'])==(59654135,62275574,2621440,10737418240)
assert reserve['first_lba']==plan['target']['last_lba']+1 and reserve['last_lba']==merged['last_lba']
assert reserve['last_lba']-reserve['first_lba']+1==reserve['blocks'] and reserve['blocks']*4096==10*2**30
assert reserve['state']=='unallocated' and reserve['GPT_entry']is None
assert not reserve['formatted'] and not reserve['in_use'] and not reserve['inside_APFS_physical_store']
ok('exact-10GiB-unused-unallocated-tail-inside-old-merged-extent')

def resize_source(x,name,last):
    row=next(p for p in x['partitions']if p['name']==name)
    row.update(last_lba=last,size_bytes=(last-row['first_lba']+1)*4096)

for name,change in [
    ('512B-source',lambda x:x.update(lba_bytes=512)),
    ('duplicate-entry',lambda x:x['partitions'].append(copy.deepcopy(x['partitions'][0]))),
    ('wrong-geometry',lambda x:next(p for p in x['partitions']if p['name']=='macosroot').update(first_lba=49692664)),
    ('unexpected-gap-partition',lambda x:x['partitions'].append(dict(name='unexpected',number=38,first_lba=47595511,last_lba=47595511,size_bytes=4096,byte_offset=47595511*4096))),
    ('proposed-userdata-used-as-old-source',lambda x:resize_source(x,'userdata',59654134)),
    ('shortened-old-macosroot-source',lambda x:resize_source(x,'macosroot',59654134)),
    ('unexpected-reserved-tail-partition',lambda x:x['partitions'].append(dict(name='unexpected',number=38,first_lba=59654135,last_lba=62275574,size_bytes=10*2**30,byte_offset=59654135*4096))),
]:
    bad=copy.deepcopy(source);change(bad);reject(lambda:m.layout(bad));ok('reject-'+name)

capacity=62275574+34;count=128;stride=128
table=bytearray(count*stride)
for row in source['partitions']:
    at=(row['number']-1)*stride
    table[at:at+16]=uuid.uuid5(uuid.NAMESPACE_DNS,'SYNTHETIC-TYPE-'+row['name']).bytes_le
    table[at+16:at+32]=uuid.uuid5(uuid.NAMESPACE_DNS,'SYNTHETIC-GUID-'+row['name']).bytes_le
    struct.pack_into('<QQQ',table,at+32,row['first_lba'],row['last_lba'],row['number'])
    encoded=row['name'].encode('utf-16le');table[at+56:at+56+len(encoded)]=encoded

def header(current,alternate,entries,tab):
    h=bytearray(4096);h[:8]=b'EFI PART'
    struct.pack_into('<4I',h,8,0x10000,92,0,0)
    struct.pack_into('<4Q',h,24,current,alternate,265,62275574)
    h[56:72]=uuid.uuid5(uuid.NAMESPACE_DNS,'SYNTHETIC-B5Q-DISK').bytes_le
    struct.pack_into('<QIII',h,72,entries,count,stride,zlib.crc32(tab))
    h[3000:3008]=b'PADDING!'
    struct.pack_into('<I',h,16,zlib.crc32(h[:92]))
    return bytes(h)

ph=header(1,capacity-1,2,table);bh=header(capacity-1,1,capacity-5,table)
args=[source,ph,bytes(table),bh,bytes(table),capacity]
before_hashes=[hashlib.sha256(v).hexdigest()for v in args[1:5]]
delta=m.metadata_delta(*args)
assert before_hashes==[hashlib.sha256(v).hexdigest()for v in args[1:5]]
assert delta['changed_entries']==[36,37] and delta['other_entries_byte_identical']
assert not delta['deployable'] and not delta['partition_content_changed'] and not delta['PMBR_changed']
regions={r['first_lba']:r for r in delta['regions']}
newtable=bytes.fromhex(regions[2]['after_hex'])
newph=bytes.fromhex(regions[1]['after_hex']);newbh=bytes.fromhex(regions[capacity-1]['after_hex'])
m._header(newph,1,capacity-1,capacity);m._header(newbh,capacity-1,1,capacity)
assert newph[3000:3008]==b'PADDING!' and newbh[3000:3008]==b'PADDING!'
assert zlib.crc32(newtable)==struct.unpack_from('<I',newph,88)[0]
for row in source['partitions']:
    at=(row['number']-1)*stride;old=table[at:at+stride];new=newtable[at:at+stride]
    if row['number']==36:
        assert new[:16]==m.APFS_TYPE and new[16:40]==old[16:40] and new[48:]==old[48:]
        assert struct.unpack_from('<Q',new,40)[0]==59654134
    elif row['number']==37:assert new==bytes(stride)
    else:assert new==old
ok('real-GPT-algorithm-only-two-authorized-entries-change-and-both-CRCs')
for old,new in [(ph,newph),(bh,newbh)]:
    assert all(old[i]==new[i] for i in range(4096) if i not in {*range(16,20),*range(88,92)})
    assert struct.unpack_from('<Q',new,48)[0]==62275574
assert delta['disk_geometry']==dict(first_usable_lba=265,last_usable_lba=62275574,
    primary_table_first_lba=2,backup_table_first_lba=capacity-5,backup_header_lba=capacity-1,
    usable_range_unchanged=True,metadata_locations_unchanged=True)
assert bytes.fromhex(regions[capacity-5]['after_hex'])==newtable
for i in range(count):
    entry=newtable[i*stride:(i+1)*stride]
    if any(entry[:16]):
        first,last=struct.unpack_from('<QQ',entry,32)
        assert last<reserve['first_lba'] or first>reserve['last_lba']
ok('reserved-tail-has-no-GPT-entry-and-GPT-usable-range-and-metadata-positions-stay-fixed')
bad=args.copy();bad[5]=59654134+34
reject(lambda:m.metadata_delta(*bad));ok('reject-capacity-fitting-target-but-not-old-source')
def shorten_usable(h):
    h=bytearray(h);struct.pack_into('<Q',h,48,59654134);h[16:20]=bytes(4)
    struct.pack_into('<I',h,16,zlib.crc32(h[:92]));return bytes(h)
bad=args.copy();bad[1]=shorten_usable(ph);bad[3]=shorten_usable(bh)
reject(lambda:m.metadata_delta(*bad));ok('reject-valid-CRC-usable-range-shrunk-to-APFS-target')
reject(lambda:m.metadata_delta(source,newph,newtable,newbh,newtable,capacity))
ok('reject-proposed-merged-GPT-as-original-capture')

# Both metadata beforeimages are recoverable. This does not claim APFS data
# or old root bytes remain recoverable after overwriting partition contents.
for region in delta['regions']:
    before,after=bytes.fromhex(region['before_hex']),bytes.fromhex(region['after_hex'])
    assert hashlib.sha256(before).hexdigest()==region['before_sha256']
    assert hashlib.sha256(after).hexdigest()==region['after_sha256']
assert bytes.fromhex(regions[2]['before_hex'])==table
assert bytes.fromhex(regions[1]['before_hex'])==ph
ok('exact-metadata-beforeimages-and-explicit-content-rollback-limit')

for i in range(1,5):
    bad=args.copy();blob=bytearray(bad[i]);blob[18 if i in (1,3) else 4000]^=0x80;bad[i]=bytes(blob)
    reject(lambda:m.metadata_delta(*bad))
ok('reject-corrupt-primary-and-backup-header-or-table')
bad=args.copy();bad[3]=ph;reject(lambda:m.metadata_delta(*bad));ok('reject-aliasing-GPT-copies')
bad=args.copy();bad[2]=bytes(table[:-1]);reject(lambda:m.metadata_delta(*bad));ok('reject-truncated-GPT-capture')
bad=args.copy();bad[3]=header(capacity-1,1,62275574,table)
reject(lambda:m.metadata_delta(*bad));ok('reject-backup-metadata-overlapping-usable-storage')
bad=args.copy();bad[3]=header(capacity-1,1,capacity-8,table)
reserved=m.metadata_delta(*bad)
assert any(r['first_lba']==capacity-8 for r in reserved['regions'])
ok('preserve-valid-Samsung-reserved-tail-GPT-table-position')

# Recompute CRCs on malicious redundant tables: checks must catch semantic
# faults independently of valid checksums, not merely reject bad CRCs.
for what,mutate in [
    ('target-aliased-GUID',lambda t:t.__setitem__(slice(16+stride,32+stride),t[35*stride+16:35*stride+32])),
    ('wrong-partition-bound',lambda t:struct.pack_into('<Q',t,35*stride+32,3406337)),
    ('unlisted-partition',lambda t:t.__setitem__(slice(37*stride,38*stride),t[:stride])),
]:
    t=bytearray(table);mutate(t)
    bad=[source,header(1,capacity-1,2,t),bytes(t),header(capacity-1,1,capacity-5,t),bytes(t),capacity]
    reject(lambda:m.metadata_delta(*bad));ok('reject-valid-CRC-'+what)
t=bytearray(table);t[stride+16:stride+32]=t[16:32]
unchanged=m.metadata_delta(source,header(1,capacity-1,2,t),bytes(t),header(capacity-1,1,capacity-5,t),bytes(t),capacity)
assert unchanged['preserved_unrelated_duplicate_GUID_entry_numbers']==[[1,2]]
assert bytes.fromhex(unchanged['regions'][0]['after_hex'])[:2*stride]==t[:2*stride]
ok('preserve-original-unrelated-Samsung-GUID-aliases-without-editing-them')

with tempfile.TemporaryDirectory(prefix='unified-apfs-',dir=W)as td:
    p=Path(td);out=p/'plan'
    subprocess.run([sys.executable,R/'scripts/b5q-install/plan-unified-apfs.py','--out',out],cwd=R,check=True,capture_output=True)
    cli_plan=json.loads((out/'layout.json').read_text())
    assert cli_plan['target']==plan['target'] and cli_plan['reserved_tail']==reserve
    assert list(out.iterdir())==[out/'layout.json']
    process=subprocess.run([sys.executable,R/'scripts/b5q-install/plan-unified-apfs.py','--out',out],cwd=R,capture_output=True)
    assert process.returncode and 'NEW directory'in process.stderr.decode()
    for name,value in [('primary-header',ph),('primary-table',bytes(table)),('backup-header',bh),('backup-table',bytes(table))]:
        (p/name).write_bytes(value)
    cmd=[sys.executable,R/'scripts/b5q-install/plan-unified-apfs.py','--out',p/'delta','--capacity-blocks',str(capacity)]
    for name in ['primary-header','primary-table','backup-header','backup-table']:cmd+=['--'+name,p/name]
    subprocess.run(cmd,cwd=R,check=True,capture_output=True)
    generated=json.loads((p/'delta/gpt-metadata-delta.json').read_text())
    assert not generated['deployable'] and generated['other_entries_byte_identical']
    assert generated['layout']['target']==plan['target'] and generated['layout']['reserved_tail']==reserve
    process=subprocess.run([sys.executable,R/'scripts/b5q-install/plan-unified-apfs.py','--primary-header',p/'primary-header','--out',p/'bad'],cwd=R,capture_output=True)
    assert process.returncode and not (p/'bad').exists()
ok('production-CLI-complete-capture-and-no-overwrite-no-partial-output')

spec=importlib.util.spec_from_file_location('capture_unified_gpt',R/'scripts/b5q-install/capture-unified-gpt.py')
capture_module=importlib.util.module_from_spec(spec);spec.loader.exec_module(capture_module)
root=bytearray(4096);root[:8]=b'SHNGROOT';struct.pack_into('<IIQ',root,8,2,6,17603493888)
root[4064:]=hashlib.sha256(root[:4064]).digest()
data=bytearray(4096);data[:8]=b'B5QDATA1'
struct.pack_into('<4I5Q',data,8,1,3,4096,0,3406336,47595510,3406592,44188919,17603493888)
data[64:96]=hashlib.sha256(root).digest();data[96:112]=ph[56:72]
data[112:128]=table[35*stride+16:35*stride+32]
data[128:144]=uuid.UUID('1552cfee-78ff-48d8-8a6c-694b867d61ac').bytes
data[144:160]=uuid.uuid5(uuid.NAMESPACE_DNS,'SYNTHETIC-CONTAINER').bytes
struct.pack_into('<I',data,4092,zlib.crc32(data[:4092]))
metadata={(1,1):ph,(capacity-1,1):bh,(2,4):bytes(table),(capacity-5,4):bytes(table),(0,1):bytes(4096)}
paths={n:'/dev/block/sda'+str(row[0])for n,row in m.EXPECTED.items()}
listing={row['name']:row for row in source['partitions']}
calls=[]
def mock_adb(args,**kwargs):
    calls.append(args)
    assert args[0]=='adb'
    if args[1:]==['devices']:value=b'List of devices attached\nSYNTHETIC recovery\n'
    elif args[1:]==['shell','getprop','ro.product.device']:value=b'b5q\n'
    elif args[1:]==['shell','getprop','ro.twrp.version']:value=b'SYNTHETIC-TWRP\n'
    elif args[1:4]==['shell','readlink','-f']:
        path=args[4]
        if path.startswith('/dev/block/by-name/'):value=paths[path.rsplit('/',1)[1]].encode()
        else:assert path=='/sys/class/block/sda/device';value=b'/sys/0:0:0:0'
    elif args[1:3]==['shell','cat']:
        path=args[3]
        if path.endswith('/queue/logical_block_size'):value=b'4096'
        elif path=='/sys/class/block/sda/size':value=str(capacity*8).encode()
        else:
            block,field=path.split('/')[-2:];name=next(n for n,p in paths.items()if p.endswith('/'+block));row=listing[name]
            assert field in ('size','start')
            value=str(row['first_lba']*8 if field=='start'else row['size_bytes']//512).encode()
    else:
        assert args[1:3]==['exec-out','dd'] and not any(x.startswith('of=')for x in args)
        opts=dict(a.split('=',1)for a in args[3:]);assert opts['bs']=='4096'
        if opts['if']=='/dev/block/sda':value=metadata[(int(opts['skip']),int(opts['count']))]
        elif opts['if']=='/dev/block/sda36':assert opts['count']=='1';value=bytes(data)
        elif opts['if']=='/dev/block/sda37':assert opts['count']=='1';value=bytes(root)
        else:raise AssertionError('Read outside authorized metadata')
    return subprocess.CompletedProcess(args,0,stdout=value,stderr=b'')
payloads,result=capture_module.capture(source,runner=mock_adb)
assert result['identity_header_checksums_and_GPT_binding_verified']
assert result['GPT_write_count']==result['partition_write_count']==0
assert not result['full_Data_backup'] and not result['root_manifest_signature_verified']
assert len(payloads)==7 and all(not any(x.startswith('of=')for x in args)for args in calls)
ok('production-TWRP-capture-mock-only-GPT-and-two-identity-headers-no-writes')
def wrong_phone(args,**kw):
    if args[1:]==['shell','getprop','ro.product.device']:
        return subprocess.CompletedProcess(args,0,stdout=b'wrong-device',stderr=b'')
    return mock_adb(args,**kw)
reject(lambda:capture_module.capture(source,runner=wrong_phone))
ok('capture-rejects-wrong-phone-before-block-reads')
calls.clear()
def planned_sysfs(args,**kw):
    if args[1:]==['shell','cat','/sys/class/block/sda36/size']:
        return subprocess.CompletedProcess(args,0,stdout=str(plan['target']['bytes']//512).encode(),stderr=b'')
    return mock_adb(args,**kw)
reject(lambda:capture_module.capture(source,runner=planned_sysfs))
assert not any(args[1]=='exec-out'for args in calls)
ok('capture-still-requires-old-sysfs-geometry-before-block-reads')
corrupt=data[4092];data[4092]^=1
reject(lambda:capture_module.capture(source,runner=mock_adb));data[4092]=corrupt
ok('capture-rejects-corrupt-actual-Data-envelope')
old_data=bytes(data)
struct.pack_into('<Q',data,32,59654134)
struct.pack_into('<Q',data,48,59654134-3406336+1-256)
struct.pack_into('<I',data,4092,zlib.crc32(data[:4092]))
reject(lambda:capture_module.capture(source,runner=mock_adb));data[:]=old_data
ok('capture-rejects-valid-CRC-Data-envelope-using-new-planned-boundary')

(W/'unified-apfs-layout-tests.json').write_text(json.dumps(dict(
    passed=True,hardware_verified=False,native_migration_implemented=False,
    GPT_written=False,fixtures='SYNTHETIC GPT identities; source geometry from saved user listing',
    source_sha256={name:hashlib.sha256((R/name).read_bytes()).hexdigest()for name in [
        'scripts/b5q-install/gpt-input.json','UniXNU-b5q/scripts/b5q_apfs_layout.py',
        'scripts/b5q-install/plan-unified-apfs.py','scripts/b5q-install/capture-unified-gpt.py',
        'tests/b5q-ufs/test-unified-apfs-layout.py']},
    checks=checks),indent=2)+'\n')
print('PASS',len(checks),'offline unified APFS checks; migration and device GPT remain untouched')
