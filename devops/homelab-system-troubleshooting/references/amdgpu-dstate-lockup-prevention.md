# amdgpu D-State Lockup Prevention — Session Transcript

## Problem

LM Studio container (`lms-amd-node-isolated`) using the AMD RX 480 GPU got
stuck. The GPU entered a zombie state (config space 0xff) while processes were
actively using it. This caused 24 kernel kworker TTM threads to enter D-state
(uninterruptible sleep), blocking all PCI sysfs operations and making software
recovery impossible without a reboot.

## Root Cause Chain

1. A process inside the container (vulkaninfo or inference) sent work to the GPU.
2. The GPU stopped responding (entered zombie state, config space 0xff).
3. The kernel's TTM memory manager kworkers started waiting for I/O completion
   that would never come → entered D-state.
4. D-state kernel threads (`kworker/u68:*+ttm`) cannot be killed — not even
   with `kill -9`. They hold the PCI device locked.
5. All sysfs PCI operations (unbind, remove, reset, rescan) hang indefinitely
   because the kernel waits for the kworkers to finish I/O.
6. `ps`, `docker stop`, `docker kill` also hang because reading /proc of
   D-state processes blocks.
7. amdgpu had no `lockup_timeout` configured — the driver waited forever
   instead of declaring a lockup and resetting the GPU.

## Diagnosis (when ps hangs)

When the system is partially blocked by D-state processes, `ps aux` may hang
because it tries to read /proc of blocked PIDs. Use a Python one-liner that
skips unreadable /proc entries:

```python
import os
for pid in os.listdir('/proc'):
    if not pid.isdigit(): continue
    try:
        with open(f'/proc/{pid}/status') as f:
            for line in f:
                if line.startswith('State:') and 'D' in line:
                    try:
                        name = open(f'/proc/{pid}/comm').read().strip()
                    except: name='?'
                    print(f'PID {pid} ({name}) D-state')
                    break
    except: pass
```

Look for: `kworker/u68:*+ttm` (TTM = GPU memory manager), `blocking-2`,
`node-MainThread` (llmster inside container), `chrome`.

## Fixes Applied (3 layers of defense)

### Layer 1: amdgpu module parameters (prevents D-state at driver level)

```bash
# /etc/modprobe.d/amdgpu.conf
options amdgpu pcie_gen_cap=0x40000 audio=0 gpu_recovery=1 lockup_timeout=2000 queue_preemption_timeout_ms=1000
```

- `gpu_recovery=1`: auto-reset GPU on lockup detection.
- `lockup_timeout=2000`: 2000ms before declaring a ring locked up (all blocks).
  After timeout, driver initiates reset instead of waiting forever.
- `queue_preemption_timeout_ms=1000`: timeout for preempting GPU queues.

**Requires reboot** to take effect (module parameters only apply at load time).

### Layer 2: Docker container healthcheck (auto-restart before D-state)

```yaml
# docker-compose.yml
healthcheck:
  test: ["CMD-SHELL", "curl -sf --max-time 5 http://localhost:1234/api/v0/models || exit 1"]
  interval: 30s
  timeout: 10s
  retries: 3
  start_period: 60s
```

When the GPU hangs, the API stops responding → healthcheck fails 3 times →
Docker restarts the container (`restart: unless-stopped`). This kills
processes before they enter D-state and block the GPU's PCI device.

### Layer 3: Entry point timeout on GPU probes

```bash
# BAD — vulkaninfo hangs forever on zombie GPU → D-state
until vulkaninfo 2>&1 | grep -iE "vendorID.*0x1002" > /dev/null; do ...

# GOOD — timeout 10 kills vulkaninfo before it enters D-state
until timeout 10 vulkaninfo 2>&1 | grep -iE "vendorID.*0x1002" > /dev/null; do ...
```

### Bug fix: check_gpu() in gpu-recovery.sh

The `check_gpu()` function only checked if amdgpu was bound, not if the GPU
was actually responding. A zombie GPU (config space 0xff) with amdgpu still
bound would pass the check and skip recovery. Fix: call `config_valid()`
BEFORE checking driver binding.

## Files Modified

- `/etc/modprobe.d/amdgpu.conf` — added lockup_timeout, gpu_recovery params
- `/usr/local/sbin/gpu-recovery.sh` — check_gpu() now verifies config space
- `docker/lms-amd-rx480/entrypoint.sh` (3 copies) — timeout 10 on vulkaninfo
- `docker/lms-amd-rx480/docker-compose.yml` (3 copies) — added healthcheck
- `docker/lms-amd-rx480/run.sh` — added --health-* flags for docker run

## Recovery Flow After Reboot

```
Boot → amdgpu loads with lockup_timeout=2000 + gpu_recovery=1
     → gpu-recovery.service checks config space (not just driver binding)
        → config valid + amdgpu bound: OK, restart container
        → config 0xff: remove + rescan bridge (3 retries)
     → Container starts with healthcheck
        → vulkaninfo with timeout 10 verifies GPU
        → GPU responds: LMLink starts normally
        → GPU zombie: entrypoint aborts (exit 1), no CPU fallback
        → GPU hangs during operation: healthcheck fails → Docker restarts
        → amdgpu lockup_timeout detects lockup → driver resets GPU
        → Container restarts with recovered GPU
```

## Key Lesson

The critical failure mode is NOT the GPU hanging — it's processes entering
D-state while holding the PCI device locked. Once kworker TTM enters D-state,
no software recovery is possible. The entire strategy must be **prevention**:
1. Driver-level: lockup_timeout so the driver resets before kworkers block.
2. Container-level: healthcheck so Docker kills processes before they hang.
3. Entry-point-level: timeout on GPU probes so they can't enter D-state.