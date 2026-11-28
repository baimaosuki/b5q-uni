# b5q UX observations

Default operation evaluates a saved JSON observation, without opening any
network connection. `run-ux-bench.py --input run.json --out score.json` scores a
run; add `--baseline previous-score.json` for an aligned dimension comparison.
Use `--profile peripheral` for a separate, operator-controlled USB/DP run.
Mock input must have `origin: "mock"`; it cannot establish hardware verification.

`--collect user@host --out score.json` explicitly starts the small read-only SSH
sensor loop (180 seconds by default). It never reboots, pairs, launches programs,
hotplugs, writes a disk or runs broad unified-log queries. Missing GUI/kernel
sensors remain UNVERIFIED. It records raw command failures as well as values.
Do not combine an unrelated before/after counter or wall-clock timestamp with
this timeline. Collect controlled observations in one common monotonic origin;
use `--input` to evaluate that completed observation. `--collect` keeps a supplied
input under `supplement` only; it cannot silently join different boot/timebases.

Open `fixtures/index.html` locally for fixed glyph, SVG, Canvas, image and scroll
content. The page exports `window.b5qResult`: browser monotonic frame intervals,
Canvas readback and image-load status. These are browser observations, not a
WindowServer present fence. Supply independent `window_frames_ms` for the
controlled window drag. A PID, RAF result, Canvas readback, nonblank screenshot
or low BO usage alone does not prove complete compositor output.

Daily input fields:

* `samples`: increasing `t` (relative monotonic seconds), `windowserver_cpu`,
  `surface_failures`, `metal_refusals`, `webkit_refusals`, `cpu_idle`,
  `temperature_c`, `thermal_level`, `processes` ({name,cpu,pid}), `bo_mib`,
  `import_calls`, `import_refused`, `map_failures`, `physmem_used_mib`,
  `swap_used_mib`. Counter reset/decrease makes its delta unknown.
* `controlled_drag`, `controlled_scroll`, `window_frames_ms`, `scroll_frames_ms`;
  `idle_seconds` >=180. Frame p99 >50ms, temperature >=85C or thermal level >0
  fail; refusal/import/map deltas must be zero. These explicit limits are a
  first baseline policy, not a claim of measured Review24 FPS.
* `captures.fixture`, `captures.settings`, `captures.Photos`: `capture_ok`,
  `nonblank`, `reference_match` (0..1 from calibrated ROI reference comparison).
  Require >=0.98. Capture is evaluated separately from process launch.
* `launches.Settings/Safari/Terminal`: `seconds`, `visible_ready`. Record elapsed
  until visible content, not process creation; use the same cold-start script
  and app/cache state on both runs.
* `bluetooth`: `before_boot`, `after_boot` (distinct non-identity boot labels),
  `crc_valid_before/after`, `crc_before/after` (CRC only; never copy root keys),
  `manual_pairing:false`, `reconnect_seconds` measured from host-monotonic
  reconnect observation. The suite never issues reboot or pairing commands.
* `response`: `wifi_ping_ms` >=20 samples, `ssh_rtt_ms`,
  `ufs_seq_read_mib_s`, `ufs_random_read_ms`, `ufs_seq_write_mib_s`,
  `ufs_random_write_ms`. Storage observations must use an explicitly approved
  scratch file on APFS Data, never raw disks/protected partitions. This read-only
  driver does not run writes; absent approved results stay UNVERIFIED.

Peripheral input: two `samples` with `usb_cc6/usb_cc27`; `peripheral` supplies
`dp_insert_observed`, `dp_stages`, `boot_before/after`,
`downstream_input_observed`. A changed boot label or new cc6/cc27 is FAIL.
Never mix this potentially disruptive profile with the daily UX baseline.

Review24 capture evidence only establishes `screencapture` returned
"could not create image from display"; it does not distinguish TCC/console
session/display enumeration from a driver capture failure. Before the next
hardware run, use the logged-in console session, record active display IDs and
screen-capture permission, then try the standard capture. If it fails, record
stderr and use an independently photographed fixed fixture with calibrated ROIs;
mark the capture source and keep automated capture UNVERIFIED. Do not replace a
missing image with a synthetic fixture or claim visual success from an app PID.
