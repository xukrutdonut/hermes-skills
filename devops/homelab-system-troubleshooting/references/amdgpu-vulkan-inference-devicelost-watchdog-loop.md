# Vulkan Inference DeviceLost + Watchdog Infinite Recovery Loop

## System

Khazad-dum: Intel Arc Pro 130T (iGPU, 00:02.0, i915) + AMD RX 480
(dGPU, 01:00.0, amdgpu, card1/renderD128). IOMMU already disabled
(`intel_iommu=off iommu=off`) from the DMAR/MGAW fix. Kernel 7.0.0-31-generic.

## Failure Mode (distinct from all previously documented crashes)

This is NOT warm-boot VRAM, NOT hot-plug config 0xff, NOT D-state
device-lost, NOT DMAR/MGAW, NOT a hard lockup. It is a **Vulkan
compute ring timeout during inference** — the model loads fine but
the first `predict` call crashes the GPU's compute ring.

### Chain of events

1. Boot normal. amdgpu initializes RX480 correctly (8GB VRAM, Polaris10).
2. LM Studio container (`lms-amd-rx480`) starts. LMLink connects:
   the RX480 registers as "Khazad-dum-AMD-eGPU" and the Intel Arc
   host sees it as connected.
3. Model loads successfully via LMLink:
   `"Model loaded successfully on Khazad-dum-AMD-eGPU in 3.93s"`
4. Inference request arrives. llama.cpp Vulkan backend calls
   `vk::Queue::submit` → **`vk::DeviceLostError`**.
5. dmesg shows:
   ```
   amdgpu 0000:01:00.0: ring comp_1.1.0 timeout, signaled seq=437, emitted seq=439
   amdgpu 0000:01:00.0: GPU reset begin!. Source: 1
   amdgpu 0000:01:00.0: [drm] *ERROR* Failed to initialize parser -125!
   ```
6. The GPU reset "succeeds" (amdgpu stays bound, lspci shows the GPU,
   config space is normal) but the compute ring is functionally dead.
   The GPU is in a **zombie state**: driver loaded, sysfs responds,
   but any Vulkan compute operation fails.
7. The API returns `{"error":"Model unloaded."}` — the model was
   evicted when the GPU crashed mid-inference.

### Key diagnostic: how to distinguish from other crashes

```bash
# Model loads but inference fails → check for DeviceLost
curl -s -m 30 http://localhost:1235/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"...","messages":[{"role":"user","content":"hi"}],"max_tokens":20}'
# Returns: {"error":"Model unloaded."} = GPU crashed during inference

# dmesg — look for comp ring timeout (NOT sdma, NOT DMAR)
sudo dmesg -T | grep -iE 'comp_.*timeout|DeviceLost|parser.*-125'
# comp_1.1.0 timeout = compute ring (Vulkan), not DMA ring

# GPU zombie check: driver loaded but compute dead
cat /sys/class/drm/card1/device/gpu_busy_percent  # 0 or stuck
cat /sys/class/drm/card1/device/mem_info_vram_used  # may show stale
lspci -s 01:00.0  # GPU still present
sudo hexdump -C /sys/bus/pci/devices/0000:01:00.0/config | head -1  # normal, not 0xff
```

The signature is: **model loads OK (LMLink confirms in <5s) but
inference crashes with comp ring timeout**. This is different from
D-state device-lost (where the GPU drops off the bus entirely) and
from DMAR/MGAW (where DMA faults prevent data transfer).

## Watchdog Infinite Recovery Loop (NEW PITFALL)

### The problem

The gpu-watchdog v3 (with stuck-at-same-value detection) correctly
identifies the GPU as zombie: `gpu_busy_percent` is stuck at 0 for
45s. It then runs its recovery sequence: kill processes on
renderD128, run `gpu-recovery.sh`, which restarts the container.

But the recovery **cannot fix this failure mode**. The GPU hardware
compute ring is hung at a level that a container restart doesn't
touch. The container restarts, the model reloads, the next inference
request crashes the compute ring again, and 60s later the watchdog
fires again. **Infinite loop.**

Observed: 8 recovery cycles in 8 minutes (06:19 → 06:27), each cycle
identical:
```
detect zombie → kill processes → gpu-recovery.sh → docker restart →
  container starts → model loads → (GPU still hung) → 60s → detect zombie → ...
```

### Root cause of the loop

`gpu-recovery.sh` checks if amdgpu is bound (it is — the driver
survived the reset) and if the container is running (it can restart
it). But it never verifies that the GPU can actually do compute. A
container restart is sufficient for D-state crashes (where the
process is the problem, not the GPU) but NOT for Vulkan compute ring
hangs (where the GPU hardware itself is in a bad state).

### Fix: watchdog max-retry with alert-and-stop

The watchdog must track consecutive recovery attempts and **stop
trying after N failures** (e.g. 3). After exhausting retries, it
should:

1. Log a clear "GPU unrecoverable after N attempts" message.
2. Stop the dependent container (to prevent further crash-restart
   cycles from `restart: unless-stopped`).
3. Optionally disable itself to avoid waking up and retrying.
4. Leave the softdog + sysctl panic-reboot layers as the safety net
   (if the GPU eventually hard-locks, the kernel will panic and
   reboot).

```bash
# Pseudocode for max-retry in watchdog v4
MAX_RETRIES=3
retry_count=0

while true; do
    if gpu_is_zombie; then
        if (( retry_count >= MAX_RETRIES )); then
            echo "GPU unrecoverable after $MAX_RETRIES attempts — stopping"
            docker stop lms-amd-rx480 2>/dev/null
            systemctl stop gpu-watchdog.service  # stop self
            exit 0
        fi
        attempt_recovery
        ((retry_count++))
    else
        retry_count=0  # GPU recovered, reset counter
    fi
    sleep $POLL_INTERVAL
done
```

### Key insight

**Not all GPU crashes are recoverable by the watchdog.** The
watchdog's value is in catching preventable freezes (high busy%
before hard lockup, D-state before system hang). When the GPU
hardware enters a state that only a cold boot fixes, the watchdog
must recognize this and stop — otherwise it becomes the problem
(restarting a container that will immediately crash again, forever).

The 3-layer protection model still holds: the watchdog is the
*preventive* layer; the softdog + sysctl panic-reboot is the
*safety net*. When prevention fails repeatedly, the safety net
(kernel panic → reboot) is the correct resolution, not an infinite
userspace loop.

## Conky Autostart Triggers LM Studio Daemon

### The mystery

User reported: "the system boots with LM Studio running and I don't
understand why." No systemd service starts `llmster`. No Docker
container starts it on the host (the container runs it inside, but
the host has its own instance on port 1234).

### Root cause

GNOME autostart runs `~/.config/autostart/conky.desktop` (or similar),
which launches `start_all_conky.sh`. That script starts Conky widgets,
one of which is `fetch_lmstudio_stats.py` — a Python script that
polls LM Studio's API (`http://localhost:1234/v1/models`) to display
GPU/model stats in the Conky widget.

When `fetch_lmstudio_stats.py` finds the API not responding (fresh
boot, daemon not started), it **auto-starts the daemon** via
`lms server start` or `llmster` directly. This is the autostart
mechanism — not a systemd service, not a Docker container, but a
Conky stats script that side-effect-starts the LLM server.

### Diagnostic

```bash
# Find what started llmster on the host
ps aux | grep llmster | grep -v grep
# Check parent chain
ps -o pid,ppid,cmd -p <PID>
ps -o pid,ppid,cmd -p <PPID>
# Trace up to conky or start_all_conky.sh

# Check autostart entries
ls ~/.config/autostart/
grep -r 'conky\|lmstudio\|llmster\|fetch_lmstudio' ~/.config/autostart/

# Check the conky startup script
cat ~/start_all_conky.sh  # or wherever it lives
grep -r 'fetch_lmstudio_stats\|lms server\|llmster' ~/conky/ ~/scripts/
```

### Fix (if you don't want LM Studio auto-starting)

Either:
- Remove the auto-start call from `fetch_lmstudio_stats.py` (make it
  poll-only, no side-effect daemon start).
- Or don't autostart that particular Conky widget.
- Or add a guard: only start the daemon if a flag file exists
  (`~/.config/lmstudio_autostart`).

If you DO want it autostarting, this is fine — but it should be
documented so it's not a mystery on next reboot.