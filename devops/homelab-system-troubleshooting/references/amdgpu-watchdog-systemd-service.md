# amdgpu Systemd Watchdog — Active Monitoring & Auto-Recovery

## Problem

The existing prevention layers (modprobe params, container healthcheck,
entrypoint timeout) reduce the frequency of GPU crashes but do not cover
all failure modes. When the GPU enters D-state or the Vulkan/ROCm backend
silently dies (GPU visible in lspci, VRAM allocated, but gpu_busy_percent
stuck at 0% during inference), the container healthcheck may still pass
(the API responds to /models) but no actual compute happens. Without
active monitoring, the system runs in a degraded state indefinitely.

## Solution: Layer 4 — Systemd Watchdog

A systemd service that polls `gpu_busy_percent` every 10s. If the GPU has
a model loaded (VRAM > 100MB) but reports 0% busy for 60 consecutive
seconds, it initiates a 3-level recovery sequence.

### Kernel cmdline parameters (applied this session)

```
# /boot/firmware/cmdline.txt (Raspberry Pi 5)
... amdgpu.runpm=0 amdgpu.gpu_recovery=1 amdgpu.bapm=0
```

- `runpm=0`: disables runtime power management. The RX480 on an RPi5
  PCIe HAT loses the bus when amdgpu puts it to D3sleep. This is the
  primary cause of "device lost from bus" crashes.
- `gpu_recovery=1`: same as the modprobe.d param, but on the cmdline so
  it applies even before modprobe.d is read (early boot).
- `bapm=0`: disables battery average power management (irrelevant on
  a desktop/SBC but prevents spurious power-state transitions on Polaris).

These are COMPLEMENTARY to the modprobe.d params from the previous session
(lockup_timeout, queue_preemption_timeout_ms). Use BOTH: cmdline for
boot-critical params (runpm, bapm), modprobe.d for driver-behavior params
(lockup_timeout).

### Watchdog script

Installed at `/usr/local/bin/gpu-watchdog.sh`. Key design decisions:

1. **All sysfs operations wrapped in `timeout`**: writing to
   `/sys/bus/pci/devices/<addr>/d3cold_allowed` or `/remove` can block
   forever if the GPU is in D-state. The v1 script hung in D-state
   itself because it wrote to d3cold_allowed without a timeout. Every
   sysfs write must be `timeout N bash -c 'echo ... > ...'`.

2. **3-level recovery**:
   - Level 1: PCIe reset (remove device + rescan). Often fails when GPU
     is in D-state — that's expected, fall through.
   - Level 2: `modprobe -r amdgpu && modprobe amdgpu`. Only works if no
     process holds the device open.
   - Level 3: `reboot -f` (forced reboot, bypasses systemd's clean
     shutdown which would hang on D-state processes).

3. **GPU-disappeared-from-bus detection**: if `lspci -D` no longer shows
   the PCI address, skip recovery levels 1-2 and go straight to reboot.
   No hot recovery is possible when the device is physically gone from
   the bus.

4. **`reboot -f` not `reboot`**: normal `reboot` waits for systemd to
   stop all services, which hangs on D-state processes. `reboot -f`
   forces an immediate reboot, bypassing the shutdown sequence.

### Systemd service

```ini
# /etc/systemd/system/gpu-watchdog.service
[Unit]
Description=GPU Watchdog - AMD RX480 auto-recovery
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/local/bin/gpu-watchdog.sh
Restart=always
RestartSec=30
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now gpu-watchdog.service
# Monitor:
sudo journalctl -u gpu-watchdog.service -f
```

### Known limitation: VRAM-threshold false positives

The watchdog uses `mem_info_vram_used > 100MB` to determine if a model is
loaded. If the GPU has residual VRAM allocation from a crashed process
but no active model, the watchdog may trigger recovery unnecessarily.
This is acceptable — a false positive recovery is far cheaper than a
missed GPU hang.

### Recovery flow (all 4 layers)

```
Boot → amdgpu loads with runpm=0 (cmdline) + lockup_timeout=2000 (modprobe.d)
     → gpu-recovery.service verifies config space, restarts container
     → gpu-watchdog.service starts polling gpu_busy_percent every 10s
     → Container starts with healthcheck (Layer 2)
        → GPU hangs during inference:
           a) amdgpu lockup_timeout fires → driver resets GPU (Layer 1)
           b) If reset fails, healthcheck fails → Docker restarts (Layer 2)
           c) If GPU stuck at 0% busy with VRAM loaded for 60s:
              watchdog triggers PCIe reset (Layer 4, Level 1)
           d) If PCIe reset fails: watchdog reloads amdgpu (Layer 4, Level 2)
           e) If reload fails: watchdog reboots host with reboot -f (Layer 4, Level 3)
```

## Files Modified This Session

- `/boot/firmware/cmdline.txt` — added `amdgpu.runpm=0 amdgpu.gpu_recovery=1 amdgpu.bapm=0`
- `/usr/local/bin/gpu-watchdog.sh` — new watchdog script (v2, with timeout on all sysfs ops)
- `/etc/systemd/system/gpu-watchdog.service` — new systemd unit, enabled

## Key Lessons

1. **Never write to sysfs without `timeout`** when the target device may be
   in D-state. The write itself will block, putting YOUR script in D-state.
2. **`reboot -f` is required** when D-state processes exist — normal reboot
   hangs waiting for them to terminate.
3. **Kernel cmdline params and modprobe.d params are complementary**:
   cmdline applies at earliest boot; modprobe.d applies at module load.
   Use cmdline for power-management params (runpm, bapm), modprobe.d for
   driver-behavior params (lockup_timeout).
4. **gpu_busy_percent = 0% with VRAM allocated** is the signature of a
   silent Vulkan/ROCm backend death — the API is alive but no compute
   reaches the GPU. Monitor for this specifically.