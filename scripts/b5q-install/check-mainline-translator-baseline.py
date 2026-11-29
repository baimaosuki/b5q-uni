#!/usr/bin/env python3
"""Classify the exact reviewed upstream validator baseline; never bless output.

The owner's accepted baseline is twenty CullPrimitiveEXT validator failures
and one stale semantics2300 golden table under the official14-patch compiler.
An additional/different failure, dirty production tree or failed runtime is
still a hard error. This command does not rerun the full translator suite.
"""
from pathlib import Path
import hashlib,json,os,re,sys
R=Path(__file__).resolve().parents[2];W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-mainline-alignment-local')).resolve()
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'));import b5q_m2v
source=R/'sources/b5q-mainline-alignment/metal2vulkan-34cffff2d3b02417'
patches=b5q_m2v.runtime_patches(R/'UniXNU');b5q_m2v.apply_runtime(source,patches)
raw=W/'rust-translator-test.log'
assert hashlib.sha256(raw.read_bytes()).hexdigest()=='4dde32ff9aa92f2936046a425ad62638e06fe517f25b334f28c5e00842a273fa'
text=raw.read_text();parts=re.split(r'^---- (.+) stdout ----\n',text,flags=re.M)
failures=dict(zip(parts[1::2],parts[2::2]));assert len(failures)==27
compact=[name for name in failures if 'tests::engine_identity::'in name or name=='tests::engine_handles::an_argument_sampler_array_has_the_heap_sampler_capacity']
golden='tests::golden_hashes::golden_hashes_match_the_table'
mesh={name:body for name,body in failures.items()if name not in compact and name!=golden}
assert len(compact)==6 and len(mesh)==20
assert all('VUID-CullPrimitiveEXT-CullPrimitiveEXT-07036'in body for body in mesh.values())
assert "under cache::SEMANTICS_VERSION 2303, above the table's 2300"in failures[golden]
rust=json.loads((W/'rust-final-tests.json').read_text())
assert rust['passed'] and rust['production_tree_restored']
assert rust['production_patch_sha256']=={p.name:hashlib.sha256(p.read_bytes()).hexdigest()for p in patches}
assert all(c['passed'] and hashlib.sha256((R/c['log']).read_bytes()).hexdigest()==c['log_sha256']for c in rust['checks'])
assert {c['name']for c in rust['checks']}=={'rust-runtime-final','rust-identity-fixtures-final','rust-heap-sampler-fixture-final'}
runtime=(W/'rust-runtime-final.log').read_text();assert 'test result: ok. 230 passed; 0 failed;'in runtime
assert 'test result: ok. 36 passed; 0 failed;'in(W/'rust-identity-fixtures-final.log').read_text()
assert 'test result: ok. 1 passed; 0 failed;'in(W/'rust-heap-sampler-fixture-final.log').read_text()
report=dict(passed=False,accepted_baseline=True,blocks_arm_build=False,status='UPSTREAM_HOST_VALIDATOR_BASELINE',
 hardware_verified=False,raw_result=dict(passed=2716,failed=27,ignored=18),production_patch_count=14,production_rust_changes=False,
 raw_log=str(raw.relative_to(R)),raw_log_sha256=hashlib.sha256(raw.read_bytes()).hexdigest(),failed_tests=list(failures),
 stale_compact_pool_fixtures=compact,remaining_mesh_validation_tests=list(mesh),
 golden_hashes='Official14-patch compiler semantics2303 versus committed golden semantics2300; no automatic blessing or production workaround.',
 runtime_hard_gate=dict(passed=True,tests=230,receipt_sha256=hashlib.sha256((W/'rust-final-tests.json').read_bytes()).hexdigest()),
 classification='Owner accepted the exact20mesh+1golden upstream host baseline; six stale compact fixtures separately corrected and rerun. Raw failures remain visible.',
 production_patch_sha256=rust['production_patch_sha256'])
(W/'upstream-compiler-findings.json').write_text(json.dumps(report,indent=2)+'\n')
print('PASS baseline classification: UPSTREAM_HOST_VALIDATOR_BASELINE20mesh+1golden; runtime230/230 hard gate PASS; no new failures accepted')
