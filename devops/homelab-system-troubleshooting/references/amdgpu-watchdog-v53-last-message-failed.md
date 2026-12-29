# amdgpu Watchdog v5.3 — "last message was failed" + docker stop Priority

## Problem

Watchdog v5.2 failed to prevent system hangs on Khazad-dum (2026-09-09).
Three hangs occurred in the same evening (19:47, ~20:23, 21:20). The last
hang's sequence revealed three bugs in v5.2:

### Bug 1: "last message was failed ret is 0" not detected

The `check_ring_timeout` function grepped for:
```
amdgpu.*ring.*timeout|amdgpu.*GPU reset begin|drm.*ERROR.*Failed to initialize parser
```

But the ACTUAL kernel message the Polaris RX 480 emits when losing PCIe
communication is:
```
amdgpu 0000:01:00.0: last message was failed ret is 0
```

This message appears every ~6 seconds for over a minute BEFORE the GPU
reset that hangs the system. v5.2 never detected it, missing the entire
window where preventive action could have saved the system.

### Bug 2: docker exec tried before docker stop (still broken in v5.2)

v5.2 documented the fix as "kill host PIDs first, docker exec second,
docker stop fallback." But the actual v5.2 code still attempted
`docker exec` to kill container processes and unload LM Studio models
BEFORE falling through to `docker stop`. When the GPU is in reset,
`docker exec` fails with:
```
OCI runtime exec failed: exec failed: unable to start container process:
  error executing setns process: exit status 1
```

The `docker_exec_ok` flag detection was flawed: `docker exec "$CONTAINER" true`
returns empty output on failure (stderr suppressed), and the flag check
`docker_exec_ok=false` was only set inside a branch that required non-empty
output from `fuser`. When `fuser` inside the container returned empty
(because the process was already in D-state), the flag stayed `true`,
and `docker stop` never ran.

The watchdog then tried `docker exec ... lms unload --all` which also
failed, wasted ~6 seconds, and by then the kernel's GPU reset had
already hung the system.

### Bug 3: ring_timeout_actioned cooldown via subshell

v5.2 reset the `ring_timeout_actioned` flag with:
```bash
(sleep 60 && echo "ring_timeout_actioned=false" > /dev/null 2>&1) &
```

This subshell writes to `/dev/null` — it does NOT modify the parent
process's variable. The flag stayed `false` forever after the first
ring timeout, meaning the watchdog would either (a) never action again
or (b) action every cycle depending on the logic path.

## Fix: v5.3

### Fix 1: Added "last message was failed" to ring timeout detection

```bash
check_ring_timeout() {
    local kmsg
    kmsg=$(dmesg --time-format=delta 2>/dev/null | tail -100 | \
        grep -iE 'amdgpu.*ring.*timeout|amdgpu.*GPU reset begin|drm.*ERROR.*Failed to initialize parser|amdgpu.*last message was failed' || true)
    # ...
}
```

Also added a `fail_msg_count` counter. If 3+ consecutive "last message
was failed" messages appear, the watchdog removes the GPU from the PCIe
bus via `gpu_bus_remove()` — the last resort before the kernel reset
hangs the system.

### Fix 2: docker stop IMMEDIATE, no docker exec

v5.3 skips `docker exec` entirely. The kill sequence is now:

1. Kill host PIDs via `fuser /dev/dri/renderD128` + `kill -9` (excluding
   display server processes: gnome-shell, Xwayland, mutter, ibus, gdm)
2. `docker stop --time=5` IMMEDIATELY (uses cgroup signaling, does NOT
   need `setns` into the container, works during GPU reset)
3. Wait 3s, check if GPU recovered
4. If still busy: `docker restart`. If recovered: `docker start`.

No `docker exec` is ever attempted. `docker stop` works from the host
daemon side via cgroup signaling and does not need to enter the
container's namespaces.

### Fix 3: Timestamp-based cooldown

Replaced the broken subshell with a timestamp comparison:
```bash
ring_timeout_last=0  # initialized at script start
# ...
if [[ $((now - ring_timeout_last)) -ge $RING_COOLDOWN ]]; then
    # action
    ring_timeout_last=$now
fi
```

### Additional tuning

- STALL_SECONDS: 45 -> 30 (45s is too long when kernel is about to hang)
- BUSY_SECONDS: 20 -> 15
- New `gpu_bus_remove()`: unbinds driver + removes GPU from PCIe bus as
  last resort after 3 consecutive "last message was failed" messages.
- New `docker_start_container()`: explicitly starts container after
  recovery (v5.2 only restarted, never started from stopped state).

## The Hang Sequence (Khazad-dum, 2026-09-09 21:20)

```
21:19:29  watchdog: GPU bajo threshold (80%). Reiniciando contador.
21:19:37  kernel: amdgpu 0000:01:00.0: last message was failed ret is 0  ← NOT DETECTED by v5.2
21:19:43  kernel: amdgpu 0000:01:00.0: last message was failed ret is 0
21:19:49  kernel: amdgpu 0000:01:00.0: last message was failed ret is 0
21:19:55  kernel: amdgpu 0000:01:00.0: last message was failed ret is 0
21:20:01  kernel: amdgpu 0000:01:00.0: last message was failed ret is 0
21:20:03  watchdog: ALERTA: GPU al 100% durante 21s seguidos (>= 85%)
21:20:03  watchdog: No hay procesos host matables con renderD128 abierto
21:20:03  watchdog: Descargando modelos LM Studio en lms-amd-rx480...  ← docker exec FAILS
21:20:07  kernel: amdgpu 0000:01:00.0: last message was failed ret is 0
21:20:13  kernel: amdgpu 0000:01:00.0: last message was failed ret is 0
           -- system hangs, kernel GPU reset fails, complete freeze --
21:31:29  -- system reboots (manual or softdog) --
```

Key observations:
- The "last message was failed" messages started at 21:19:37, 26 seconds
  before the watchdog detected high busy%. v5.3 would have caught this at
  the first message and acted immediately.
- The watchdog said "No hay procesos host matables" because the only
  process using renderD128 was the Docker container (openvino-embedding
  had been migrated to Intel Arc/NPU). The watchdog's only option was
  docker stop, but it tried docker exec first and wasted critical seconds.
- VRAM was 8.25GB (model loaded), temp was 54C (not a thermal issue).

## Watchdog Evolution Summary (updated)

| Version | Key Change | Pitfall Fixed |
|---|---|---|
| v1-v2 | Basic busy% monitoring, sysfs timeout | D-state hang from unguarded sysfs writes |
| v3 | Stuck-at-same-value detection | GPU hung but sysfs still returned a fixed value |
| v4 | Ring timeout detection in kernel log | GPU reset fails silently without proactive detection |
| v5 | VRAM-based workload check | v4 treated idle GPU (0%) as zombie in destructive loop |
| v5.1 | fuser for workload detection | v5 false positives from processes holding fds open |
| v5.2 | Kill host PIDs first, docker stop fallback | docker exec fails during GPU reset (setns blocked) |
| **v5.3** | **"last message was failed" detection, docker stop immediate, bus remove, timestamp cooldown** | **v5.2 still tried docker exec first; ring timeout pattern missed "last message was failed"; subshell cooldown broken** |

## Diagnostic: How to Identify This Failure Mode

1. `journalctl -b -1 -k | grep "last message was failed"` — if present,
   the GPU lost PCIe communication. This is the signature of the v5.3
   failure mode.
2. Check the watchdog log: if it shows "Descargando modelos LM Studio"
   followed by silence, docker exec failed and the system hung waiting
   for the fallback that never came.
3. `uptime` shows just-rebooted with high load average.
4. The system reboots either via softdog (if kernel softdog is configured)
   or requires manual physical reboot.

## Files Modified

- `/usr/local/sbin/gpu-watchdog.sh` — v5.2 -> v5.3
- `/usr/local/sbin/gpu-watchdog.sh.v5.2.bak` — backup of v5.2

## Root Cause Note

The underlying issue is the RX 480 Polaris losing PCIe communication
during heavy Vulkan inference. The watchdog can only mitigate — it
cannot fix the hardware instability. If hangs persist after v5.3,
consider removing the RX 480 from the homelab or limiting inference
workload intensity.