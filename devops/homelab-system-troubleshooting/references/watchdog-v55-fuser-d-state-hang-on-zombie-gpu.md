# Watchdog v5.5 — fuser D-state Hang on Zombie GPU

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


A fifth RX480 freeze pattern (2026-09-23/24): the watchdog ITSELF caused
the system freeze. v5.4's `kill_gpu_processes()` called
`fuser /dev/dri/renderD128` to enumerate host PIDs. But `fuser`
internally calls `open()` on the render node. On a zombie GPU (busy=0%,
VRAM allocated, not responding), this `open()` blocks in **D-state**
(uninterruptible sleep), which triggers a kernel oops
(`general protection fault in string+0x4f` — the GPU returned an
invalid pointer `0x9000000000004`). The watchdog restarts, detects
zombie again, calls fuser again — oops count climbs (#8 to #12) every
~2 minutes until the system fully freezes. Host rebooted 5 times in 1 hour.

Three additional bugs compounded the freeze:

1. **gpu-recovery.sh short-circuit**: `check_gpu()` saw the driver
   loaded + render node present and exited with "GPU ya activa" without
   doing anything -- while the GPU was functionally dead. Fix: new
   `--from-watchdog` flag skips this short-circuit and forces the full
   unbind + remove + bridge rescan sequence.

2. **Container name stale**: gpu-recovery.sh had `CONTAINER="lms-amd-rx480"`
   but the Docker container was renamed to `ia-gpu-amd-rx480`.
   `restart_container()` silently failed.

3. **gpu_bus_remove not called in zombie/stall paths + no sysfs timeout**:
   v5.4 only called `gpu_bus_remove()` in `check_ring_timeout()`. Fix:
   v5.5 calls `gpu_bus_remove()` before `attempt_gpu_reset()` in ALL
   degraded paths, and all sysfs writes use a `timeout 5` wrapper
   (`sysfs_write()`).

### Fix: v5.5 safe_fuser parameter

`kill_gpu_processes()` now accepts `safe_fuser` (true/false):
- **true** (temperature, sustained-busy paths): fuser with 5s timeout
- **false** (zombie, stall, ring-timeout paths): fuser skipped entirely,
  only `docker stop --time=5` (cgroup signaling, no GPU I/O)

### Key lesson

**Never call fuser or any tool that opens a DRM render node on a GPU
that may be non-responsive.** The `open()` syscall itself can block in
D-state and trigger a kernel oops. Use `docker stop` (cgroup-level) or
`kill -9` on already-known PIDs -- never discover PIDs by opening the
device. Always detach the GPU from the bus (`gpu_bus_remove`) BEFORE
attempting any reset.

See `references/amdgpu-watchdog-v55-fuser-dstate-oops.md` for the full
freeze cycle, oops trace, the five bugs fixed, and the updated watchdog
evolution table through v5.5.

