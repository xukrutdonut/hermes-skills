# amdgpu Watchdog v5.5 — fuser D-state Hang + gpu-recovery Container Name Stale

## Problem

Watchdog v5.4 caused repeated system freezes on Khazad-dum (2026-09-23
through 2026-09-24). The host rebooted 5 times between 22:14 and 23:05
on Sep 23, then again at 16:52 on Sep 24. Each reboot followed the same
cycle: watchdog starts → detects GPU zombie → calls fuser → fuser hangs
in D-state → kernel oops → system freezes → softdog reboots.

### Bug 1: fuser opens renderD128 on zombie GPU → D-state → kernel oops

`kill_gpu_processes()` in v5.4 called `fuser /dev/dri/renderD128` to
enumerate host PIDs holding the render node open. But `fuser` internally
calls `open()` on the device node. When the GPU is in zombie state
(busy=0%, VRAM allocated, not responding to computes), the `open()`
syscall blocks on GPU I/O that will never complete — the fuser process
enters **D state** (uninterruptible sleep).

This D-state process triggers a kernel oops:
```
BUG: kernel NULL pointer dereference / general protection fault
RIP: 0010:string+0x4f/0x120
...
RDX: 9000000000004  ← invalid pointer returned by dead GPU
```

The oops count increments (#8, #9, #10, #11, #12) every ~2 minutes as
the watchdog restarts, detects zombie again, calls fuser again, oops
again — until the system fully freezes.

### Bug 2: gpu-recovery.sh short-circuits when called from watchdog

`gpu-recovery.sh` v2.0 starts with `check_gpu()` which tests:
- Is the PCI device present?
- Is a driver bound?
- Is a render node visible?

When called from the watchdog after a zombie detection, ALL THREE pass
(the driver is still loaded, renderD128 still exists, the PCI device is
still on the bus). The script prints "GPU ya activa con amdgpu y render
node presente" and exits without doing anything — while the GPU is
functionally dead.

### Bug 3: gpu-recovery.sh container name stale

`gpu-recovery.sh` v2.0 had `CONTAINER="lms-amd-rx480"` but the actual
Docker container was renamed to `ia-gpu-amd-rx480`. The
`restart_container()` function silently failed (docker inspect returns
non-zero for a non-existent container name).

### Bug 4: gpu_bus_remove not called in zombie/stall paths

v5.4 only called `gpu_bus_remove()` (unbind driver + remove from PCI
bus) inside `check_ring_timeout()` after 3 "last message was failed"
messages. The zombie/stall detection paths went straight to
`attempt_gpu_reset()` without first removing the GPU from the bus. A
non-functional GPU still attached to the bus can still receive (and
hang on) sysfs writes during the reset attempt.

### Bug 5: sysfs writes in gpu_bus_remove had no timeout

`echo 1 > /sys/bus/pci/devices/.../remove` on a zombie GPU can itself
hang. v5.4 had no timeout wrapper on these writes.

## Fix: v5.5

### Fix 1: safe_fuser parameter — skip fuser on zombie/stall paths

`kill_gpu_processes()` now accepts `safe_fuser` (true/false):

- **safe_fuser=true**: used in temperature and sustained-busy paths
  where the GPU is still responding. fuser is called with a 5s timeout.
- **safe_fuser=false**: used in zombie, stall, and ring-timeout paths.
  fuser is skipped entirely. Only `docker stop --time=5` is used to
  kill container processes (works via cgroup signaling, no GPU I/O).

```bash
kill_gpu_processes() {
    local safe_fuser="${1:-true}"
    # ...
    if [[ "$safe_fuser" == "true" ]]; then
        timeout 5 fuser /dev/dri/renderD128 2>/dev/null | tr -d ' ' | ...
    fi
    # docker stop ALWAYS (cgroup-level, no GPU I/O)
    docker_stop_container
}
```

### Fix 2: gpu_bus_remove before attempt_gpu_reset in all degraded paths

In the zombie/stall detection branches, the sequence is now:
1. `kill_gpu_processes safe_fuser=false` (docker stop only, no fuser)
2. `gpu_bus_remove` (detach GPU from kernel)
3. `attempt_gpu_reset` (calls gpu-recovery.sh --from-watchdog)

Previously step 2 was missing — the GPU stayed on the bus during reset.

### Fix 3: sysfs_write wrapper with timeout

All writes to sysfs in `gpu_bus_remove()` now go through:
```bash
sysfs_write() {
    local path="$1" val="$2"
    timeout 5 bash -c "echo $val > '$path'" 2>/dev/null || true
}
```

### Fix 4: gpu-recovery.sh --from-watchdog flag

New CLI flag `--from-watchdog` skips the `check_gpu()` short-circuit.
When passed, the script always runs the full unbind + remove + bridge
rescan sequence, even if the driver appears loaded and the render node
exists.

### Fix 5: Container name corrected

`CONTAINER="ia-gpu-amd-rx480"` (was `lms-amd-rx480`).

## The Freeze Cycle (Khazad-dum, 2026-09-23/24)

```
22:14  boot 1  → watchdog v5.4 starts → detects zombie → fuser → oops → freeze
22:17  boot 2  → same cycle → oops → freeze
22:22  boot 3  → same cycle → oops → freeze
22:25  boot 4  → same cycle → oops → freeze
23:05  boot 5  → same cycle → oops → freeze
   -- gap overnight (system off or stable) --
16:52  boot 6  → system rebooted (cold start)
17:02  watchdog v5.5 deployed → fuser bypassed on zombie path → stable
```

Key log evidence from watchdog log:
```
[gpu-watchdog] 2026-09-23 23:04:26 ACCION: mitigando procesos en GPU RX480...
[gpu-watchdog] 2026-09-23 23:04:27 ACCION: GPU no responde. Intentando reset PCIe via gpu-recovery.sh...
[gpu-recovery] 2026-09-23 23:04:27 GPU ya activa con amdgpu y render node presente.  ← short-circuit, exits
```

The recovery script was called but exited immediately because check_gpu()
saw the driver loaded. The watchdog then continued polling, detected
zombie again, called fuser again, and the cycle repeated.

## Watchdog Evolution Summary (updated through v5.5)

| Version | Key Change | Pitfall Fixed |
|---|---|---|
| v1-v2 | Basic busy% monitoring, sysfs timeout | D-state hang from unguarded sysfs writes |
| v3 | Stuck-at-same-value detection | GPU hung but sysfs still returned a fixed value |
| v4 | Ring timeout detection in kernel log | GPU reset fails silently without proactive detection |
| v5 | VRAM-based workload check | v4 treated idle GPU (0%) as zombie in destructive loop |
| v5.1 | fuser for workload detection | v5 false positives from processes holding fds open |
| v5.2 | Kill host PIDs first, docker stop fallback | docker exec fails during GPU reset (setns blocked) |
| v5.3 | "last message was failed" detection, docker stop immediate, bus remove, timestamp cooldown | v5.2 still tried docker exec first; ring timeout pattern missed; subshell cooldown broken |
| v5.4 | (interim) hwmon glob fix, ring timeout bus remove | hwmon path dynamic between boots |
| **v5.5** | **safe_fuser parameter, gpu_bus_remove before reset in all degraded paths, sysfs_write timeout wrapper, gpu-recovery --from-watchdog, container name fix** | **fuser open() on zombie GPU render node → D-state → kernel oops; gpu-recovery short-circuit; stale container name; sysfs writes hang on zombie device** |

## Files Modified

- `/usr/local/sbin/gpu-watchdog.sh` — v5.4 → v5.5
- `/usr/local/sbin/gpu-watchdog.sh.v5.4.bak` — backup
- `/usr/local/sbin/gpu-recovery.sh` — v2.0 → v2.1
- `/usr/local/sbin/gpu-recovery.sh.v2.0.bak` — backup

## Key Lesson

**Never call fuser (or any tool that opens a DRM/render node) on a GPU
that may be in zombie state.** The `open()` syscall itself can block in
D-state on a non-responsive GPU, and this D-state process can trigger a
kernel oops. The only safe way to kill processes using a zombie GPU is
`docker stop` (cgroup-level signaling, no GPU I/O) or `kill -9` on PIDs
already known (without opening the device to discover them).

The general pattern for GPU watchdog process killing:
1. If the GPU is responsive (temperature alert, sustained busy): fuser
   with timeout is acceptable.
2. If the GPU may be non-responsive (zombie, stall, ring timeout, PCIe
   comm loss): NEVER open the render node. Use docker stop only.
3. Always detach the GPU from the bus (gpu_bus_remove) BEFORE attempting
   any reset — a zombie GPU on the bus can hang sysfs writes.