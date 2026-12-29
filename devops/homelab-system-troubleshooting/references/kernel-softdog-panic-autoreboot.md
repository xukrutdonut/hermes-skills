# Kernel softdog + Sysctl Panic Auto-Reboot — 3-Layer Freeze Protection

## Problem

The existing userspace `gpu-watchdog.service` (documented in
`amdgpu-watchdog-khazad-dum-high-busy.md`) monitors `gpu_busy_percent`
and kills inference processes before the GPU reaches a hard freeze.
However, when the GPU triggers a **kernel hard lockup**, the entire
kernel freezes — no userspace process can run, including the watchdog.
The watchdog log shows only its startup message, then nothing for hours
until someone performs a manual physical reboot.

On Khazad-dum (x86 desktop, Intel Arc + AMD RX 480), the system froze
at 20:41 on 2026-09-08 and stayed frozen for ~9 hours until a manual
cold reboot. The watchdog (started at 20:32) never fired any alert.

Root cause: `kernel.panic=0` and `kernel.hardlockup_panic=0` by default.
The kernel detects the lockup but does NOT reboot — it just hangs
indefinitely.

## Solution: 3-Layer Protection

### Layer 1 — Kernel softdog (fires when userspace is completely frozen)

The softdog module creates `/dev/watchdog0`. A feeder service writes
to it every 10s. If the kernel freezes and the feeder stops writing,
the softdog forces a reboot after `soft_margin` seconds (60s).

```bash
# Load module with 60s margin
modprobe softdog soft_margin=60

# Verify
ls -la /dev/watchdog0
# Should show: crw------- 1 root root 243, 0 ... /dev/watchdog0
```

Persist module load across boots:

```bash
# /etc/modules-load.d/softdog.conf
softdog
```

systemd feeder service:

```ini
# /etc/systemd/system/softdog-feeder.service
[Unit]
Description=Software Watchdog feeder - alimenta /dev/watchdog0 para detectar kernel lockup
After=multi-user.target
DefaultDependencies=no

[Service]
Type=simple
ExecStartPre=/sbin/modprobe softdog soft_margin=60
ExecStart=/bin/sh -c 'exec 3>/dev/watchdog0; while true; do echo 1 >&3; sleep 10; done'
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now softdog-feeder.service
```

### Layer 2 — Sysctl panic auto-reboot (kernel panics instead of hanging)

Without these settings, the kernel detects hard/soft lockups but does
not reboot — it hangs forever. With them, the kernel panics and reboots
automatically.

```ini
# /etc/sysctl.d/99-gpu-hardlockup.conf
# Auto-reboot tras hard lockup / soft lockup / panic
# En lugar de quedarse congelado, el sistema se reinicia solo
kernel.panic = 10
kernel.panic_on_oops = 1
kernel.hardlockup_panic = 1
kernel.softlockup_panic = 1
kernel.hung_task_panic = 1
kernel.hung_task_timeout_secs = 60
```

```bash
sudo sysctl --system  # apply immediately
# Verify:
sysctl kernel.panic kernel.hardlockup_panic kernel.softlockup_panic kernel.hung_task_panic
```

| Setting | Effect |
|---|---|
| `kernel.panic=10` | Reboot 10s after any kernel panic |
| `kernel.panic_on_oops=1` | Panic on kernel oops (not just log) |
| `kernel.hardlockup_panic=1` | Panic on CPU hard lockup (the key one) |
| `kernel.softlockup_panic=1` | Panic on CPU soft lockup |
| `kernel.hung_task_panic=1` | Panic when a task is stuck in D-state >60s |
| `kernel.hung_task_timeout_secs=60` | D-state threshold before panic |

### Layer 3 — Userspace watchdog (prevents freeze before it happens)

The existing `gpu-watchdog.service` with improved thresholds:

- **Threshold**: 85% for 20s (was 95% for 30s — more aggressive)
- **Poll**: every 3s (was 5s)
- **Temperature**: alert at 85C (85000 millicelsius)
- **Stall detection**: 45s without readable `gpu_busy_percent` = GPU zombie

See `amdgpu-watchdog-khazad-dum-high-busy.md` for the full script.
The key v2 fix is in the hwmon path (see pitfall below).

## Pitfall: hwmon sysfs path changes between boots

The GPU temperature sysfs path uses a dynamic `hwmonN` component:

```
/sys/class/drm/card1/device/hwmon/hwmon1/temp1_input   # boot A
/sys/class/drm/card1/device/hwmon/hwmon3/temp1_input   # boot B (same GPU)
```

The v1 watchdog hardcoded `hwmon1`. On a boot where the GPU was
`hwmon3`, `cat "$TEMP_FILE"` failed (quoted glob = no expansion),
`read_temp` returned `0` with `return 1`, and the caller's
`$(read_temp 2>/dev/null || echo "0")` produced `0\n0` (two lines),
causing bash arithmetic syntax errors on every poll cycle:

```
/usr/local/sbin/gpu-watchdog.sh: línea 137: [[: 0
0: error de sintaxis aritmética en la expresión (el elemento de error es "0")
```

**Fix**: use a glob without quotes in `cat`, and validate/trim the
result:

```bash
read_sysfs() {
    local file="$1"
    local val
    val=$(cat $file 2>/dev/null | tr -d '[:space:]')  # NO quotes on $file for glob
    if [[ -z "$val" ]] || [[ ! "$val" =~ ^[0-9]+$ ]]; then
        echo "$2"  # default value
        return 1
    fi
    echo "$val"
}

# Usage:
TEMP_FILE="${GPU_CARD}/device/hwmon/hwmon*/temp1_input"  # glob, not hardcoded
temp=$(read_sysfs "$TEMP_FILE" "0")
busy=$(read_sysfs "$BUSY_FILE" "-1")
```

## Verification

After applying all 3 layers, verify:

```bash
# Layer 1: softdog
lsmod | grep softdog                    # softdog loaded
ls /dev/watchdog0                       # device exists
systemctl status softdog-feeder.service # active (running)

# Layer 2: sysctl
sysctl kernel.panic                     # 10
sysctl kernel.hardlockup_panic          # 1
sysctl kernel.softlockup_panic          # 1
sysctl kernel.hung_task_panic           # 1

# Layer 3: watchdog v2
systemctl status gpu-watchdog.service   # active (running)
journalctl -u gpu-watchdog -n 5         # "Watchdog v2 iniciado..." with NO syntax errors
```

## Recovery Time Analysis

| Scenario | Before fix | After fix |
|---|---|---|
| GPU hard lockup, kernel panics | Hangs forever (manual reboot) | Reboot in ~10s (kernel.panic) |
| GPU hard lockup, kernel frozen (no panic) | Hangs forever | Reboot in ~60s (softdog) |
| GPU approaching lockup (85% for 20s) | Watchdog at 95% for 30s (may be too late) | Watchdog kills inference in 20s |
| Total worst-case downtime | 9 hours (manual cold reboot) | ~60-70 seconds |

## Files Modified This Session

- `/etc/sysctl.d/99-gpu-hardlockup.conf` — kernel panic settings (persistent)
- `/etc/modules-load.d/softdog.conf` — load softdog on boot (persistent)
- `/etc/systemd/system/softdog-feeder.service` — feeds /dev/watchdog0, enabled
- `/usr/local/sbin/gpu-watchdog.sh` — v2: lower thresholds, hwmon glob fix
- `/etc/systemd/system/gpu-watchdog.service` — restarted with v2 script

## Sudo Pitfall (Hermes Terminal Tool)

The Hermes terminal tool blocks `sudo -S` (password via stdin) as a
brute-force protection. To run sudo commands:

1. Use `pty=true` on the terminal call — the PTY allows interactive
   password entry.
2. For file writes to system paths (e.g. `/usr/local/sbin/`), write
   to a user-writable location first with `write_file`, then
   `sudo cp` with `pty=true`.
3. Do NOT pipe passwords to `sudo -S` — it will be blocked.

See also `amdgpu-watchdog-khazad-dum-high-busy.md` which documents
this same sudo pitfall from a prior session.