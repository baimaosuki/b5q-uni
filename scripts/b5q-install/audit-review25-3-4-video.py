#!/usr/bin/env python3
"""Reproduce the pinned Iris memory ledger without changing UEFI or reserve sizes."""
from pathlib import Path
import hashlib,json,os,re,subprocess,tempfile
R=Path(__file__).resolve().parents[2];W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-review25-3-4-local'));W.mkdir(parents=True,exist_ok=True)
I=R/'sources/UniXNU-sheng/drivers/QcomIris';L=R/'artifacts/b5q-p4-work/target/generated-video/linux/drivers/media/platform/qcom/iris'
code='''#include "QcomIrisBuffers.h"
#include <stdio.h>
int main(void){for(unsigned ten=0;ten<2;ten++)for(unsigned minimum=4;minimum<=12;minimum+=4){
 struct qcom_iris_buffer_query q={0};q.codec=QcomIrisCodecHevc;q.src_width=q.dst_width=q.crop_width=3840;q.src_height=q.dst_height=2176;q.crop_height=2160;q.output_min_count=q.fw_min_count=minimum;q.num_vpp_pipe=4;q.max_mbpf=(8192*4352)/256;q.stage=2;q.ten_bit=ten;
 for(unsigned t=1;t<QcomIrisBufTypeMax;t++)printf("%u %u %u %u %u\\n",ten,minimum,t,qcom_iris_buffer_size(&q,t),qcom_iris_buffer_count(&q,t));
}}
'''
with tempfile.TemporaryDirectory(prefix='iris-memory-ledger-')as td:
 t=Path(td);(t/'ledger.c').write_text(code)
 subprocess.run(['cc','-std=gnu11','-O2','-Wall','-Werror','-I'+str(I/'shim'),'-I'+str(I/'include'),'-I'+str(L),str(L/'iris_vpu_buffer.c'),str(I/'src/IrisBuffers.c'),str(t/'ledger.c'),'-o',str(t/'ledger')],check=True)
 raw=subprocess.check_output([str(t/'ledger')],text=True)
(W/'video-ledger-raw.txt').write_text(raw)
rows={}
for line in raw.splitlines():
 ten,minimum,kind,size,count=map(int,line.split());rows.setdefault((ten,minimum),{})[kind]=dict(size=size,count=count,rounded=(size+4095)&~4095)
scenarios=[]
for (ten,minimum),values in rows.items():
 # These are the decoder types actually created by IrisSession, not unused
 # encoder scratch/partial types which happen to have calculator sizes too.
 internal=sum(values[k]['rounded']*values[k]['count']for k in [3,5,6,7,9])
 dpb=values[8]['rounded']*values[8]['count']
 inputs=4*values[1]['rounded'];captures=6*values[2]['rounded'];base=4<<20
 scenarios.append(dict(ten_bit=bool(ten),assumed_firmware_minimum=minimum,base_bytes=base,input_internal_bytes=internal,dpb_internal_bytes=dpb,OUTPUT=dict(count=4,bytes_each=values[1]['rounded'],total=inputs),CAPTURE=dict(count=6,bytes_each=values[2]['rounded'],total=captures),steady_bytes=base+internal+dpb+inputs+captures,pre_DPB_bytes=base+internal+inputs+captures,internal_buffers={k:values[k]for k in [3,5,6,7,8,9]}))
log=R/'logs/b5q-xnu2log-review25-3-4/XNU2LOG.txt';text=log.read_text();actual=re.search(r'pool op=OUTPUT-before session=3 session_wxh=3840x2160 requested=(\d+) align=4096 used=(\d+)',text);assert actual
input_each,used_before=map(int,actual.groups());observed_internal=used_before-(4<<20)
assert input_each==7077888 and observed_internal==91721728
minimum_model=next(r for r in scenarios if r['ten_bit'] and r['assumed_firmware_minimum']==4)
assert minimum_model['input_internal_bytes']==observed_internal
assert minimum_model['steady_bytes']>256<<20 and minimum_model['pre_DPB_bytes']>256<<20
# Original b5q DRAM union minus fixed no-map, Kernel and Display reservations:
# [BAB00000,D4D00000) is a static candidate span, not a live EFI free descriptor.
layout=dict(candidate_low_span=[hex(0xbab00000),hex(0xd4d00000)],candidate_bytes=0xd4d00000-0xbab00000,live_EFI_free_extents='unknown',current_pool=128<<20,proposed_256_delta=128<<20,model_minimum_384_delta=256<<20,alignment=2<<20,extra_table_bytes=32*4096,retained_iova=[hex(0x40000000),hex(0x40000000+(384<<20))],fixed_GDSC_GPIO_SMMU_unchanged=True,limitation='Static418MiB candidate before other EFI allocations;384MiB+2MiB alignment+tables needs a real conventional-memory-map proof.512MiB cannot fit this span.')
references=[I/'src/IrisBuffers.c',I/'src/IrisSession.c',L/'iris_vpu_buffer.c',R/'b5q-runtime.fdt',R/'uefi-b5q/Platforms/Samsung/b5qPkg/Drivers/B5qHandoffDxe/MediaDma.c',R/'uefi-b5q/Platforms/Samsung/b5qPkg/Library/MemoryMapLib/MemoryMapLib.c',R/'uefi-b5q/Platforms/Samsung/b5qPkg/Include/B5qReservedMemory.h',log]
report=dict(passed=True,hardware_verified=False,status='MEMORY_ACCOUNTED_UEFI_EXPANSION_DEFERRED',observed_pre_INPUT=dict(base=4<<20,used=used_before,internal=observed_internal),models=scenarios,firmware_minimum_at_failed_session='unknown;minimum4model matches observed input-internal allocation,does not prove post-settings-change minimum',minimum_queue_evidence='VtHost documents4 CAPTURE does not decode aerials,5 only layers0-1,6 original. OUTPUT4 selected;even1OUTPUT+1CAPTURE plus DPB/internal exceed128MiB. No firmware minimum lowered.',unknown_tile_protocol='first16 unknown FourCC+parameter keys added;no unsupported message guessed or capability falsely claimed',layout=layout,decision='Keep existing128MiB firmware for this incremental release.256MiB demonstrably insufficient,384MiB model conditional on fw minimum4 and live EFI free span;new requirement probe supplies exact fw minimum/stage before allocating CAPTURE.',source_sha256={str(p.relative_to(R)):hashlib.sha256(p.read_bytes()).hexdigest()for p in references})
(W/'video-memory-ledger.json').write_text(json.dumps(report,indent=2)+'\n')
print('PASS production Iris ledger; minimum10bit bytes',minimum_model['steady_bytes'],'MiB',minimum_model['steady_bytes']/2**20,'beforeDPB',minimum_model['pre_DPB_bytes']/2**20)
