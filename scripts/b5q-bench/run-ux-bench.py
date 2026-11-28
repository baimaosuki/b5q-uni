#!/usr/bin/env python3
"""Read-only UX observer. Offline evaluation is default; --collect is explicit.

Observations use monotonic seconds since one run origin. A missing sensor, failed
capture, permission error or counter reset is UNVERIFIED, never a passing PID.
This tool never reboots, pairs, writes storage, flashes, or hotplugs a device.
External controlled GUI/peripheral observations can be merged using --input.
"""
import argparse, hashlib, json, math, re, statistics, subprocess, time
from pathlib import Path

DIMENSIONS=('compositor','visual','idle_thermal','memory_launch','bluetooth','response','peripheral')
BACKGROUND=('mds','mds_stores','mdworker','mdworker_shared','corespotlightd','BackgroundShortcutRunner')
# Narrow reads only: no log show/log stream or full ioreg dump in a timed run.
SENSORS={
 'processes':['/bin/ps','-A','-o','pid=,pcpu=,comm='],
 'memory':['/usr/bin/vm_stat'],
 'swap':['/usr/sbin/sysctl','vm.swapusage'],
 'thermal':['/usr/sbin/sysctl','kern.thermal_level'],
 'cpu':['/usr/bin/top','-l','1','-n','0'],
}

def percentile(values,q):
    if not values or not all(numeric(v)for v in values):return None
    a=sorted(values);return a[min(len(a)-1,math.ceil(q*len(a))-1)]

def numeric(x):return isinstance(x,(float,int)) and not isinstance(x,bool) and math.isfinite(x)

def delta(samples,key):
    values=[s.get(key) for s in samples]
    if len(values)<2 or not all(numeric(v) and v>=0 for v in values):return None
    if any(b<a for a,b in zip(values,values[1:])):return None
    return values[-1]-values[0]

def assess(doc,profile='daily'):
    """Fail closed, even for partial/corrupt input or missing rendering evidence."""
    result={'schema':1,'profile':profile,'hardware_verified':False,'dimensions':{}}
    samples=doc.get('samples',[])
    times=[s.get('t')for s in samples]
    aligned=bool(times) and all(numeric(t)and t>=0 for t in times) and all(b>a for a,b in zip(times,times[1:]))
    def put(name,requirements,failures,metrics):
        missing=[k for k,v in requirements.items()if not v]
        status='FAIL'if failures else 'UNVERIFIED'if missing or not aligned else 'PASS'
        result['dimensions'][name]={'status':status,'missing':missing+([]if aligned else ['monotonic_samples']),
                                  'failures':failures,'metrics':metrics}
    refusal={k:delta(samples,k)for k in ['surface_failures','metal_refusals','webkit_refusals']}
    frames=doc.get('window_frames_ms',[]);scroll=doc.get('scroll_frames_ms',[])
    valid_frames=lambda a:len(a)>=30 and all(numeric(v)and v>0 for v in a)
    if profile=='daily':
        put('compositor',{'controlled_drag':doc.get('controlled_drag')is True,'window_frames':valid_frames(frames),
              'controlled_scroll':doc.get('controlled_scroll')is True,'scroll_frames':valid_frames(scroll),
              'windowserver_cpu':all(numeric(s.get('windowserver_cpu'))for s in samples),'refusal_counters':all(v is not None for v in refusal.values())},
              [k+' delta='+str(v)for k,v in refusal.items()if v is not None and v!=0]+
              (['frame p99 >50ms']if any(percentile(a,.99)>50 for a in [frames,scroll]if valid_frames(a))else []),
              {'window_p99_ms':percentile(frames,.99),'scroll_p99_ms':percentile(scroll,.99),'refusal_delta':refusal})
        captures=doc.get('captures',{});missing_visual={}
        visual_fail=[]
        for name in ['fixture','settings','Photos']:
            c=captures.get(name,{})
            # A calibrated region comparison is needed: nonblank alone does not
            # prove icons/images are complete. Never score black screenshots.
            missing_visual[name]=c.get('capture_ok')is True and c.get('nonblank')is True and numeric(c.get('reference_match')) and 0<=c['reference_match']<=1
            if missing_visual[name] and c['reference_match']<.98:visual_fail.append(name+' incomplete')
        put('visual',dict(missing_visual,webkit_counter=refusal['webkit_refusals']is not None),visual_fail+
            (['webkit refusal']if refusal['webkit_refusals']not in [None,0]else []),{'captures':captures})
        duration=times[-1]-times[0]if aligned else 0
        temps=[s.get('temperature_c')for s in samples];idle=[s.get('cpu_idle')for s in samples]
        hot={}
        for s in samples:
            for p in s.get('processes',[]):
                if numeric(p.get('cpu')):
                    key=(p.get('pid'),p.get('name',''))
                    if key not in hot or p['cpu']>hot[key]['cpu']:
                        hot[key]=dict(p,known_background=any(x in p.get('name','')for x in BACKGROUND))
        hot=sorted(hot.values(),key=lambda p:p['cpu'],reverse=True)[:5]
        put('idle_thermal',{'180s_idle':doc.get('idle_seconds',0)>=180 and duration>=180,
             'temperature':bool(temps)and all(numeric(x)for x in temps),'cpu_idle':bool(idle)and all(numeric(x)for x in idle),
             'thermal_level':all(numeric(s.get('thermal_level'))for s in samples),'top_processes':bool(hot)},
             (['temperature >=85C']if any(numeric(t)and t>=85 for t in temps)else [])+
             (['thermal level >0']if any(numeric(s.get('thermal_level'))and s['thermal_level']>0 for s in samples)else []),
             {'temperature_peak_c':max([t for t in temps if numeric(t)],default=None),'cpu_idle_min':min([v for v in idle if numeric(v)],default=None),'top5':hot})
        launches=doc.get('launches',{})
        put('memory_launch',dict({n:n in launches and launches[n].get('visible_ready')is True and numeric(launches[n].get('seconds'))and launches[n]['seconds']>=0 for n in ['Settings','Safari','Terminal']},
              memory=all(all(numeric(s.get(k))for k in ['bo_mib','import_calls','import_refused','map_failures','physmem_used_mib','swap_used_mib'])for s in samples)),
              [k+' increased'for k in ['import_refused','map_failures']if delta(samples,k)not in[None,0]],{'launches':launches})
        bt=doc.get('bluetooth',{})
        put('bluetooth',{'two_boots':bt.get('before_boot')is not None and bt.get('after_boot')is not None and bt.get('before_boot')!=bt.get('after_boot'),
            'key_crc':bt.get('crc_valid_before')is True and bt.get('crc_valid_after')is True and bool(bt.get('crc_before'))and bool(bt.get('crc_after')),
            'auto_reconnect':bt.get('manual_pairing')is False and numeric(bt.get('reconnect_seconds'))and bt['reconnect_seconds']>=0},
            (['root key changed']if bt.get('crc_before')and bt.get('crc_after')and bt['crc_before']!=bt['crc_after']else []),bt)
        response=doc.get('response',{});rtt=response.get('wifi_ping_ms',[])
        required={'wifi_ping':len(rtt)>=20 and all(numeric(x)and x>=0 for x in rtt)}
        required.update({k:numeric(response.get(k))and response[k]>=0 for k in ['ssh_rtt_ms','ufs_seq_read_mib_s','ufs_random_read_ms','ufs_seq_write_mib_s','ufs_random_write_ms']})
        put('response',required,[],dict(response,wifi_p99_ms=percentile(rtt,.99),wifi_jitter_ms=(max(rtt)-min(rtt))if rtt else None))
    elif profile=='peripheral':
        p=doc.get('peripheral',{});cc6=delta(samples,'usb_cc6');cc27=delta(samples,'usb_cc27')
        put('peripheral',{'hotplug_observed':p.get('dp_insert_observed')is True,'stage_progress':bool(p.get('dp_stages')),
             'boot_continuity':p.get('boot_before')is not None and p.get('boot_after')is not None,'usb_enumeration':p.get('downstream_input_observed')is True,
             'cc_counters':cc6 is not None and cc27 is not None},
             (['hard reboot']if p.get('boot_before')is not None and p.get('boot_after')is not None and p['boot_before']!=p['boot_after']else [])+
             [k+' increased'for k,v in [('cc6',cc6),('cc27',cc27)]if v not in[None,0]],p)
    else:raise ValueError('unknown profile')
    statuses=[d['status']for d in result['dimensions'].values()]
    result['status']='FAIL'if 'FAIL'in statuses else 'PASS'if statuses and all(s=='PASS'for s in statuses)else 'UNVERIFIED'
    result['score']=round(100*statuses.count('PASS')/len(statuses))if statuses else 0
    result['hardware_verified']=result['status']=='PASS' and doc.get('origin')=='hardware'
    result['origin']=doc.get('origin','unknown')
    return result

def compare(old,new):
    return {k:{'before':old['dimensions'].get(k,{}).get('status'),'after':v['status'],
               'metrics_before':old['dimensions'].get(k,{}).get('metrics'),'metrics_after':v['metrics']}
            for k,v in new['dimensions'].items()}

class Remote:
    def __init__(self,target,runner=subprocess.run,clock=time.monotonic):
        if not re.fullmatch(r'[A-Za-z0-9_.@:-]+',target)or target.startswith('-'):raise ValueError('invalid SSH target')
        self.target,self.run,self.clock=target,runner,clock;self.origin=clock()
    def read(self,args,timeout=15):
        import shlex
        start=self.clock()
        try:
            r=self.run(['ssh','-oBatchMode=yes','-oConnectTimeout=5',self.target,shlex.join(args)],capture_output=True,text=True,timeout=timeout)
            return dict(t=start-self.origin,elapsed=self.clock()-start,ok=r.returncode==0,stdout=r.stdout,stderr=r.stderr[:1024])
        except (OSError,subprocess.TimeoutExpired)as e:return dict(t=start-self.origin,ok=False,error=str(e))

def collect(target,seconds=180,interval=5,runner=subprocess.run,clock=time.monotonic,sleeper=time.sleep):
    remote=Remote(target,runner,clock);samples=[];raw=[];end=clock()+seconds
    while True:
        s={'t':clock()-remote.origin};values={k:remote.read(v)for k,v in SENSORS.items()}
        proc=values['processes']
        if proc['ok']:
            s['processes']=[]
            for line in proc['stdout'].splitlines():
                m=re.match(r'\s*(\d+)\s+([\d.]+)\s+(.+)',line)
                if m:s['processes'].append(dict(pid=int(m[1]),cpu=float(m[2]),name=m[3]))
            ws=[p['cpu']for p in s['processes']if p['name'].endswith('/WindowServer')]
            if ws:s['windowserver_cpu']=sum(ws)
        swap=re.search(r'used\s*=\s*([\d.]+)M',values['swap'].get('stdout',''))
        if swap:s['swap_used_mib']=float(swap[1])
        cpu=re.search(r'([\d.]+)% idle',values['cpu'].get('stdout',''))
        if values['cpu']['ok']and cpu:s['cpu_idle']=float(cpu[1])
        mem=re.search(r'PhysMem:\s*([\d.]+)([MG]) used',values['cpu'].get('stdout',''))
        if values['cpu']['ok']and mem:s['physmem_used_mib']=float(mem[1])*(1024 if mem[2]=='G'else 1)
        level=re.search(r':\s*(\d+)',values['thermal'].get('stdout',''))
        if values['thermal']['ok']and level:s['thermal_level']=int(level[1])
        samples.append(s);raw.append(values)
        if clock()>=end:break
        sleeper(min(interval,max(0,end-clock())))
    return dict(origin='hardware',samples=samples,raw=raw,idle_seconds=seconds,
                limitations=['Controlled GUI/frame, kernel counters, thermometry, screenshots, cold-visible launch, BT two-boot and scratch storage observations must be supplied; absent sensors remain UNVERIFIED.'])

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--input',type=Path);ap.add_argument('--collect',metavar='SSH_TARGET')
    ap.add_argument('--profile',choices=['daily','peripheral'],default='daily');ap.add_argument('--seconds',type=float,default=180)
    ap.add_argument('--baseline',type=Path);ap.add_argument('--out',required=True,type=Path);a=ap.parse_args()
    if a.collect and a.profile=='peripheral':ap.error('peripheral is isolated, use recorded controlled hotplug --input; never auto-hotplug/reboot')
    doc=json.loads(a.input.read_text())if a.input else {}
    if a.collect:
        observed=collect(a.collect,a.seconds)
        if doc:observed['supplement']=doc # origins/timebases must be aligned explicitly; never silently splice timelines.
        doc=observed
    report=assess(doc,a.profile)
    if a.baseline:report['comparison']=compare(json.loads(a.baseline.read_text()),report)
    report['observation']=doc;a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(report,indent=2)+'\n')
    print(report['status'],str(a.out));return 1 if report['status']=='FAIL'else 0
if __name__=='__main__':raise SystemExit(main())
