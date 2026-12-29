# amdgpu Watchdog v5.2 — docker exec Fails During GPU Reset

## Problem

The watchdog v5.1 correctly detected `amdgpu: ring comp_1.2.0 timeout` and
attempted to kill processes inside the `lms-amd-rx480` container using
`docker exec`. But `docker exec` fails when the GPU is in reset:

```
OCI runtime exec failed: exec failed: unable to start container process:
  error executing setns process: exit status 1
```

This means the watchdog's primary kill mechanism is dead at exactly the
moment it's needed most. By the time v5.1 fell through to the host-level
`fuser /dev/dri/renderD128` kill, the GPU reset had already failed and
the kernel hung. The system required a manual cold reboot.

## Root Cause

When amdgpu initiates a GPU reset (triggered by a ring timeout), the
kernel suspends processes that have the GPU device open. If the suspend
fails (`amdgpu: Failed to suspend process pid NNNN`), the process is in
an inconsistent state. Docker's `exec` path needs to `setns` into the
container's namespaces, which involves the process group that may be
blocked on GPU I/O — `setns` fails, and `docker exec` returns an OCI
error.

The container itself is not dead — `docker inspect` still shows it as
running — but you cannot enter it to run commands.

## Fix: v5.2 Kill Order

**Kill host PIDs FIRST, container PIDs SECOND.**

The previous order (v5.1) was: docker exec → fuser host.
The new order (v5.2) is: fuser host → docker exec (with docker stop fallback).

### Why fuser+kill on the host works during GPU reset

`fuser /dev/dri/renderD128` lists PIDs that have the render node open.
`kill -9 <PIDs>` kills them by PID at the kernel level — it does not
need to access the GPU device, enter any container, or do any GPU I/O.
This works even when:
- The GPU is in reset
- docker exec is broken
- The amdgpu driver is mid-recovery

### The kill sequence in v5.2

```bash
kill_gpu_processes() {
    # STEP 1: Kill host PIDs FIRST (works during GPU reset)
    host_pids=$(fuser /dev/dri/renderD128 2>/dev/null || true)
    if [[ -n "$host_pids" ]]; then
        echo "$host_pids" | xargs -r kill -9 2>/dev/null || true
    fi
    # Also card1 (some processes hold the card device, not just render)
    card_pids=$(fuser /dev/dri/card1 2>/dev/null || true)
    if [[ -n "$card_pids" ]]; then
        echo "$card_pids" | xargs -r kill -9 2>/dev/null || true
    fi

    # STEP 2: Try docker exec (may fail during GPU reset)
    if docker inspect "$CONTAINER" >/dev/null 2>&1; then
        pids=$(docker exec "$CONTAINER" bash -c \
            "fuser /dev/dri/renderD128 2>/dev/null" 2>/dev/null || true)
        if [[ -n "$pids" ]]; then
            docker exec "$CONTAINER" bash -c "kill -9 $pids" 2>/dev/null \
                || docker_exec_ok=false
        else
            docker exec "$CONTAINER" true 2>/dev/null || docker_exec_ok=false
        fi

        if [[ "$docker_exec_ok" == true ]]; then
            docker exec "$CONTAINER" /root/.lmstudio/bin/lms unload --all \
                2>/dev/null || true
        else
            # docker exec failed — GPU is in reset. Force stop the container.
            docker stop --time=3 "$CONTAINER" 2>/dev/null || true
            sleep 2
            docker start "$CONTAINER" 2>/dev/null || true
        fi
    fi
}
```

### Detecting docker exec failure

The tricky part: `docker exec ... 2>/dev/null || true` always returns 0
because of `|| true`. To detect if docker exec actually worked, run a
trivial command:

```bash
docker exec "$CONTAINER" true 2>/dev/null || docker_exec_ok=false
```

If `true` fails, docker exec is broken (GPU in reset). Fall through to
`docker stop --time=3` which works from the host daemon side and doesn't
need to enter the container's namespaces.

## The Ring Timeout Sequence (Khazad-dum, 2026-09-09)

```
19:46:58  amdgpu: ring comp_1.2.0 timeout, signaled seq=42821, emitted seq=42823
19:46:58  amdgpu: Dumping IP State
19:46:58  amdgpu: GPU reset begin! Source: 1
19:47:02  amdgpu: Failed to suspend process pid 3627
19:47:03  watchdog: Matando PIDs del host en renderD128: 3627
19:47:06  watchdog: ALERTA CRITICA: Ring timeout detectado
19:47:06  docker exec: OCI runtime exec failed: setns: exit status 1  ← KILL FAILS
19:47:33  watchdog: GPU no responde durante 45s
19:47:37  gpu-recovery: Reiniciando contenedor lms-amd-rx480
19:47:41  LM Studio: ERR_HTTP_HEADERS_SENT (cascade)
          -- system hangs, no kernel panic logged, softdog unable to fire --
```

PID 3627 was `openvino-embedding-server` running on the HOST (not in the
container). It holds `/dev/dri/renderD128` open to use the RX 480 for
embeddings via OpenVINO. The watchdog v5.1 only tried to kill processes
inside the container, missing this host process entirely until the
final `fuser` step — which came too late.

## Watchdog Evolution Summary

| Version | Key Change | Pitfall Fixed |
|---|---|---|
| v1-v2 | Basic busy% monitoring, sysfs timeout | D-state hang from unguarded sysfs writes |
| v3 | Stuck-at-same-value detection | GPU hung but sysfs still returned a fixed value |
| v4 | Ring timeout detection in kernel log | GPU reset fails silently without proactive detection |
| v5 | VRAM-based workload check | v4 treated idle GPU (0%) as zombie in destructive loop |
| v5.1 | fuser for workload detection | v5 false positives from processes holding fds open |
| **v5.2** | **Kill host PIDs first, docker stop fallback** | **docker exec fails during GPU reset (setns blocked)** |

## Host Process Pitfall: openvino-embedding-server

The `openvino-embedding-server` runs on the HOST (not in Docker) and
uses the RX 480 via `/dev/dri/renderD128` for Qwen3 embedding inference.
This process is invisible to container-scoped watchdog logic. The v5.2
fix of killing host PIDs with `fuser` first catches this process.

After the watchdog kills it, it needs manual restart (or a systemd
service with `Restart=on-failure`). Without restart, embedding endpoints
will be down.

## Files Modified

- `/usr/local/sbin/gpu-watchdog.sh` — v5.1 → v5.2 (kill host PIDs first,
  docker stop fallback, also fuser on card1)
- `/usr/local/sbin/gpu-watchdog.sh.bak-v5.1` — backup of v5.1