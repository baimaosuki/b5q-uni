#!/usr/bin/env python3
"""Revalidate saved TWRP captures and generate offline reports; no device I/O."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile
import tomllib

R=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'))
from b5q_apfs_layout import layout, metadata_delta

def sha(path):
    with path.open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()

source=R/'scripts/b5q-install/gpt-input.json'
capture=R/'artifacts/b5q-unified-apfs-twrp-gpt'
receipt=json.loads((capture/'capture.json').read_text())
assert receipt['read_only'] and receipt['GPT_write_count']==receipt['partition_write_count']==0
assert receipt['identity_header_checksums_and_GPT_binding_verified']
assert all(sha(capture/name)==row['sha256']for name,row in receipt['files'].items())
original=json.loads(source.read_text())
args=[original]+[(capture/(name+'.bin')).read_bytes()for name in
                 ['primary-header','primary-table','backup-header','backup-table']]+[receipt['disk_capacity_blocks']]
delta=metadata_delta(*args)
assert delta['other_entries_byte_identical'] and delta['changed_entries']==[36,37]
plan=layout(original)
assert (plan['target']['first_lba'],plan['target']['last_lba'],plan['target']['bytes'])==(3406336,59654134,230390984704)
reserve=plan['reserved_tail']
assert (reserve['first_lba'],reserve['last_lba'],reserve['blocks'],reserve['bytes'])==(59654135,62275574,2621440,10737418240)
assert reserve['GPT_entry']is None and reserve['state']=='unallocated'
assert not reserve['formatted'] and not reserve['in_use'] and not reserve['inside_APFS_physical_store']
assert delta['disk_geometry']['last_usable_lba']==62275574
assert delta['disk_geometry']['backup_table_first_lba']==62275575
assert delta['disk_geometry']['backup_header_lba']==62275583
assert delta['disk_geometry']['usable_range_unchanged'] and delta['disk_geometry']['metadata_locations_unchanged']
test=R/'artifacts/b5q-unified-apfs-plan-tests/unified-apfs-layout-tests.json'
checks=json.loads(test.read_text())
assert checks['passed'] and len(checks['checks'])==30 and all(v['passed']for v in checks['checks'])
assert all(sha(R/name)==value for name,value in checks['source_sha256'].items())
native=R/'artifacts/b5q-review26-local/apfs-native-46233416527/result.json'
native_result=json.loads(native.read_text())
assert native_result['native_fixture_passed'] and native_result['system_readonly'] and native_result['data_write']
paths=['UniXNU-b5q/scripts/b5q_apfs_layout.py',
       'scripts/b5q-install/plan-unified-apfs.py',
       'scripts/b5q-install/capture-unified-gpt.py',
       'scripts/b5q-install/inspect-apfs-volumes.cpp',
       'scripts/b5q-install/audit-unified-apfs.py',
       'tests/b5q-ufs/test-unified-apfs-layout.py',
       'scripts/b5q-install/pre-ci-v33d.py']
baseline=json.loads((R/'artifacts/b5q-review25-local/baseline.json').read_text())['protected_sha256']
assert len(baseline)==70 and all(sha(R/name)==value for name,value in baseline.items())
args_bytes=len(' '.join(tomllib.loads((R/'UniXNU-b5q/board.toml').read_text())['payload']['kernel_args']).encode())
assert args_bytes==1023
inspector=R/'artifacts/b5q-review26-local/inspect-apfs-volumes'
images={}
for name in ['OS','SystemOS','App']:
    image=R/'artifacts/b5q-full-27.3-26C5035r/raw'/(name+'.raw.dmg')
    process=subprocess.run([inspector,image],capture_output=True,text=True,check=True)
    images[name]=dict(readonly_superblock_inspection=process.stdout.strip(),bytes=image.stat().st_size)
report=dict(status='PREPARATION_VERIFIED_DEPLOYMENT_BLOCKED',deployable=False,
            fresh_install_authorized=True,old_macOS_Data_may_be_cleared=True,
            proposed_layout=plan,
            actual_TWRP_capture=dict(path=str(capture.relative_to(R)),receipt_sha256=sha(capture/'capture.json'),
                                     source_listing_sha256=sha(source),actual_GPT_matches_saved_listing=True,
                                     reused_preexisting_capture=True,freshly_captured=False,
                                     phone_accessed_at_original_capture=True,
                                     sector_bytes=4096,LUN=0,disk_capacity_blocks=receipt['disk_capacity_blocks'],
                                     files=receipt['files']),
            actual_GPT_delta=dict(proposal_only=True,changed_entries=delta['changed_entries'],other_entries_byte_identical=True,
                                  disk_geometry=delta['disk_geometry'],
                                  PMBR_changed=False,partition_content_changed=False,
                                  before_after_hashes=[{k:r[k]for k in ['first_lba','blocks','before_sha256','after_sha256']}for r in delta['regions']]),
            native_APFS_fixture=dict(run_id=46233416527,passed=True,receipt_sha256=sha(native),
                                    actual_System_Data_group=True,System_readonly=True,Data_write=True,
                                    proves_boot=False,proves_installer=False),
            source_images=images,
            tests=dict(passed=True,count=len(checks['checks']),receipt=str(test.relative_to(R)),sha256=sha(test)),
            source_sha256={name:sha(R/name)for name in paths},
            protected70_unchanged=True,kernel_args_bytes=args_bytes,
            blockers=['No matching unified native System/Data boot image or root-authentication implementation exists.',
                      'Current production kernel requires old macosroot/Data/log boundaries; removing old partition makes it reject storage.',
                      'Original IPSW OS is System role but unsealed with no snapshots/group; sealed SystemOS and App are independent role0 Cryptexes. Empty native group fixture does not produce a genuine sealed boot System.',
                      'Actual device repartition/reinitialization must wait for validated compatible image and recovery.'],
            phone_accessed=False,phone_access_scope='Offline revalidation of preexisting capture only; no ADB or device access in this run',
            GPT_written=False,partition_contents_written=False,ESP_created=False,phone_rebooted=False,
            new_commit=False,new_CI_triggered=False)
# Refresh both published layout views through the production CLI. The CLI keeps
# its new-directory-only contract; unrelated reports and private captures stay put.
with tempfile.TemporaryDirectory(prefix='unified-apfs-reports-',dir=R/'artifacts')as td:
    generated=Path(td)/'plan'
    subprocess.run([sys.executable,R/'scripts/b5q-install/plan-unified-apfs.py','--out',generated],
                   cwd=R,check=True,capture_output=True,text=True)
    content=(generated/'layout.json').read_text()
    result=json.loads(content)
    assert result['target']==plan['target'] and result['reserved_tail']==reserve
    for relative in ['layout.json','fresh-install/layout.json']:
        target=R/'UniXNU-b5q/reports/unified-apfs-layout'/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(content)
report['generated_layout_reports']=['UniXNU-b5q/reports/unified-apfs-layout/'+name for name in
                                    ['layout.json','fresh-install/layout.json']]
report['generated_layout_report_sha256']={name:sha(R/name)for name in report['generated_layout_reports']}
target=R/'UniXNU-b5q/reports/unified-apfs-preparation.json'
target.write_text(json.dumps(report,indent=2)+'\n')
print('PASS offline saved-GPT preparation audit;',len(checks['checks']),'host checks; 10GiB tail reserved; DEPLOYMENT_BLOCKED, device access/write count 0')
