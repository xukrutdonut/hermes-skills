# amdgpu Watchdog — Khazad-dum (x86 Desktop) High-Busy% Variant

## Context

Khazad-dum: Intel Arc Pro 130T (iGPU, 00:02.0) + AMD RX 480 (dGPU, 01:00.0).
The RX 480 runs in a Docker container (`lms-amd-rx480`) via Vulkan for LM Studio
inference. Unlike the RPi5 variant (see `amdgpu-watchdog-systemd-service.md`),
the failure mode here is NOT "GPU at 0% with VRAM loaded" — it's the opposite:
the GPU pegs at 98-99% during Vulkan init or heavy inference and then hard-freezes
the entire system. No kernel panic, no oops — the machine just stops responding
and requires a physical cold reboot.

## Problem

The `gpu-watchdog.service` documented in the RPi5 reference was MISSING from
Khazad-dum — it had been lost (likely during a reinstall/migration). The
existing `gpu-powercycle.sh` had the wrong PCI ID (0000:2e:00.0, which is the
RPi5 address — should be 0000:01:00.0 on Khazad-dum), and `gpu-recovery.sh`
referenced the old container name `lms-amd-node-isolated` instead of the
current `lms-amd-rx480`.

## Fix Applied This Session

### 1. New watchdog script: /usr/local/sbin/gpu-watchdog.sh

Different strategy from the RPi5 variant:

- **Monitors for HIGH busy% (>=95% for 30s consecutive)**, not low busy%.
  The RX 480 freezes when sustained at 98-99% — the watchdog kills inference
  BEFORE the freeze becomes unrecoverable.
- **Also detects GPU zombie**: if `gpu_busy_percent` is unreadable for 60s,
  the GPU is in D-state and the watchdog attempts PCIe recovery.
- **Kill sequence**: `lms unload --all` + `kill -9` on processes holding
  /dev/dri/renderD128 inside the container, then `docker restart` if still
  pinned.
- Poll interval: 5s. Threshold: 95%. Sustained: 30s. Stall: 60s.
- Device paths: `/sys/class/drm/card1/device/gpu_busy_percent` (card1 = RX 480
  on Khazad-dum, NOT card2 as in older memory notes).

### 2. Fixed gpu-powercycle.sh PCI ID

```diff
- GPU_PCI_ID="0000:2e:00.0"
+ GPU_PCI_ID="0000:01:00.0"
```

The 0000:2e:00.0 address is the RPi5 PCIe HAT address. On Khazad-dum (x86
desktop), the RX 480 is at 0000:01:00.0. The powercycle script was silently
doing nothing (GPU not found at the wrong address) on every shutdown/reboot.

### 3. Fixed gpu-recovery.sh container name

```diff
- CONTAINER="lms-amd-node-isolated"
+ CONTAINER="lms-amd-rx480"
```

### 4. Enabled gpu-recovery.service (was disabled)

The boot-time oneshot recovery service existed but was disabled. Enabled it
alongside the new gpu-watchdog.service.

## Systemd unit: gpu-watchdog.service

```ini
[Unit]
Description=Watchdog para AMD RX 480 - mata procesos antes de freeze
After=multi-user.target docker.service
Requires=docker.service

[Service]
Type=simple
ExecStart=/usr/local/sbin/gpu-watchdog.sh
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

## Three GPU Services on Khazad-dum

| Service | Type | When | Purpose |
|---|---|---|---|
| gpu-watchdog.service | simple (daemon) | always running | Polls gpu_busy_percent every 5s, kills inference before freeze |
| gpu-recovery.service | oneshot | boot | Verifies amdgpu bound, recovers via PCI rescan if needed, restarts container |
| gpu-powercycle.service | oneshot | shutdown/reboot | Removes GPU from PCI bus before poweroff to ensure clean re-enumeration on next boot |

## Diagnostic: How to Identify a Hard Freeze (No Panic)

When the system freezes from the RX 480 Vulkan bug, there is NO kernel panic
or oops in the logs. The diagnosis is:

1. `journalctl -b -1` — check the previous boot's last messages.
2. If the last messages are normal (LM Studio inference logs, NUT driver
   restarts) with NO panic/oops/lockup, it was a hard freeze.
3. Look for the amdgpu warning that precedes the freeze:
   `amdgpu 0000:01:00.0: Disabling VM faults because of PRT request!`
4. `uptime` shows the system just rebooted (low uptime, high load average
   from boot).

## Pitfall: sudo -S Blocked by Hermes Terminal Tool

The Hermes terminal tool blocks `sudo -S` (password via stdin) as a
brute-force protection. To run sudo commands, use `pty=true` on the terminal
call instead — the PTY allows interactive password entry. Alternatively,
write files to a user-writable location first, then `sudo cp` them into
place with `pty=true`.

## Key Differences: Khazad-dum vs RPi5 Watchdog

| Aspect | RPi5 (amdgpu-watchdog-systemd-service.md) | Khazad-dum (this file) |
|---|---|---|
| Failure mode | GPU at 0% with VRAM loaded (silent death) | GPU at 95-99% sustained (imminent freeze) |
| Detection | VRAM > 100MB AND busy = 0% for 60s | busy >= 95% for 30s, OR busy unreadable for 60s |
| Recovery | PCIe reset → modprobe -r → reboot -f | Kill processes → docker restart → gpu-recovery.sh |
| PCI address | 0000:2e:00.0 (RPi5 PCIe HAT) | 0000:01:00.0 (x86 desktop PCIe) |
| DRM card | card2 | card1 |
| Container | lms-amd-node-isolated | lms-amd-rx480 |
| Script path | /usr/local/bin/gpu-watchdog.sh | /usr/local/sbin/gpu-watchdog.sh |
| Reboot fallback | reboot -f (D-state processes) | Not needed — kill before freeze prevents D-state |