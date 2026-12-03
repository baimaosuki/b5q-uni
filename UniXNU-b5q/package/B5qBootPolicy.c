// SPDX-License-Identifier: BSD-2-Clause-Patent
// Fixed kernel policy follows UniXNU-sheng@9a69dc2d's PE_builtin_boot_args.
// Explicit loader arguments win. Metal/userland switches stay in board.toml.
// PMK8550 clock stays mode1 (RAM offset); never adopt sheng SDAM writes.
char PE_builtin_boot_args[] =
"exec-stand-in=/private/var/ngpu/bin/b5q-absentd deny-exec=/usr/libexec/mobileactivationd,/usr/libexec/cryptexd b5q-dpi=425 gpu-bundle-system=1 use_contiguous_hint=0 "
"kt_fixed_zones=120 -no_slto_panic smp=1 armcpu-spi-ipi=1 armcpu-self-ipi=1 "
"armcpu-edge=1 vc-text=1 native-source-storage=1 b5q-root=2 root-container=1 "
"data-persist=2 vm_max_num_swap_files=8 b5q-psci-reset=1 b5q-smmu-reuse=1 offline-mobile-graphics-load=1 offline-legacy-register=1 "
"offline-legacy-gop=1 offline-legacy-pm=1 offline-legacy-validate=1 offline-legacy-transfer=1 offline-legacy-cpu-present=1 "
"offline-legacy-phase=4 offline-key-events=1 timebase-hz=24000000 cs-lazy=1 boot-payload-release=1 "
// Scaled reads must trap: in-place libsystem edits are not restored by signed-text revalidation.
"b5q-ws-signal=1 timebase-user=0 cpufreq=4 cpufreq-cap=1950 thermal=1 thermal-ms=100 "
"thermal-level=1 board-clock=1 offline-hid-input=1 offline-hid-home=1 offline-legacy-unit-scale=2 "
"sched_preemption_disable_debug_mode=0 interrupt-masked-debug-mode=0 validation_disables=0x11040 acm_fastsim=1 vmm-hide=adid,fairplayd,fairplaydeviceidentityd,akd "
"gpu-pool=0 gpu-owned-coherent=1 gpu-dcvs-min=1 gpu-dcvs-span=3 gpu-dcvs-boost-ms=200"
;
