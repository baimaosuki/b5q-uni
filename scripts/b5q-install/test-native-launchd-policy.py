#!/usr/bin/env python3
"""Exercise offline Data policy installation; fakeroot models macOS ownership."""
from pathlib import Path
import hashlib,importlib.util,json,os,plistlib,stat,subprocess,sys,tempfile
R=Path(__file__).resolve().parents[2];W=Path(os.environ.get('B5Q_GATE_WORK',R/'artifacts/b5q-mainline-alignment-local')).resolve();W.mkdir(parents=True,exist_ok=True)
if os.geteuid()!=0:
 raise SystemExit(subprocess.run(['fakeroot',sys.executable,str(Path(__file__).resolve())],env=os.environ).returncode)
sys.path.insert(0,str(R/'UniXNU-b5q/scripts'));from b5q_native_policy import stage
spec=importlib.util.spec_from_file_location('native_container_policy',R/'UniXNU/scripts/macos_container.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
checks=[]
with tempfile.TemporaryDirectory(prefix='native-policy-',dir=W)as td:
 t=Path(td);source=stage(t/'input');mount=t/'Data';mount.mkdir()
 ready=mount/'private/var/run/b5q-wifi-ready';ready.parent.mkdir(parents=True);ready.write_text('stale')
 receipt=m.install_launchd_policy(source,mount);policy=json.loads((R/'UniXNU-b5q/package/b5q-launchd-lite.json').read_text())
 for name,digest in receipt.items():
  p=mount/'private/var/db/com.apple.xpc.launchd'/name;raw=p.read_bytes();s=p.stat()
  assert hashlib.sha256(raw).hexdigest()==digest and raw.startswith(b'bplist00')
  assert(s.st_uid,s.st_gid,stat.S_IMODE(s.st_mode))==(0,0,0o644)
  if name=='disabled.501.plist':assert plistlib.loads(raw)=={} and 0<len(raw)<=16384
  else:
   values=plistlib.loads(raw);assert values['com.apple.watchdogd']is True
   assert all(values[n]is True for n in policy['system'])
   assert all(values[n]is False for n in policy['system_enabled'])
 assert not ready.exists();assert m.install_launchd_policy(source,mount)==receipt
 checks.append('native-Data-defaults-binary-plists-watchdog-Spotlight-root0644-emptyGUI-and-ready-cleanup')
 original=(source/'disabled.plist').read_bytes();(source/'disabled.plist').write_bytes(plistlib.dumps({'com.apple.watchdogd':False},fmt=plistlib.FMT_BINARY))
 try:m.install_launchd_policy(source,mount)
 except ValueError:pass
 else:raise AssertionError('watchdog-enabled policy accepted')
 (source/'disabled.plist').write_bytes(original)
 outside=t/'outside';outside.mkdir();bad=t/'BadData';bad.mkdir();(bad/'private').symlink_to(outside,target_is_directory=True)
 try:m.install_launchd_policy(source,bad)
 except ValueError:pass
 else:raise AssertionError('template symlink escape accepted')
 assert not list(outside.iterdir());checks.append('watchdog-enabled-and-Data-template-symlink-refused')
(W/'native-launchd-policy-tests.json').write_text(json.dumps(dict(passed=True,hardware_verified=False,native_macos_build_performed=False,ownership_model='fakeroot host test; actual macOS inode readback remains returned-build verification',checks=checks),indent=2)+'\n')
for name in checks:print('PASS',name)
