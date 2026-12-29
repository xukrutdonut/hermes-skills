# AMD Polaris Crash Prevention and Post-Reboot Recovery

## Problem

The AMD RX 480 (Polaris, device ID 0x67df) on host 192.168.0.80
repeatedly crashes under sustained Vulkan compute load (LM Studio
llama.cpp backend). The crash pattern is:

1. GPU drops off PCIe bus mid-operation (`amdgpu: device lost from bus!`)
2. Driver reset fails (`GPU Recovery Failed: -19` / -ENODEV)
3. Inference process enters D state (uninterruptible sleep)
4. Docker container becomes unkillable
5. Only a cold reboot (power off + on) restores the GPU

After reboot, the old container's D-state zombie process can block
the Vulkan ICD for new containers on the same host.

## Crash Prevention: Kernel Parameters

Add to the kernel command line (`/boot/cmdline.txt` on Raspberry Pi,
`GRUB_CMDLINE_LINUX` in `/etc/default/grub` on x86):

```
amdgpu.runpm=0 amdgpu.gpu_recovery=1 amdgpu.bapm=0
```

### Parameter Details

- **`amdgpu.runpm=0`** -- Disables runtime power management. Polaris
  GPUs are unstable when the driver repeatedly powers the card
  up/down between idle and compute states. Keeping the GPU in D0
  (always on) eliminates power transitions as a crash trigger. This
  is the most impactful parameter for Polaris stability.

- **`amdgpu.gpu_recovery=1`** -- Enables automatic GPU reset on hang
  instead of leaving it dead. For transient hangs (not full bus
  drops), the driver attempts a GPU reset and may recover without a
  reboot. If the GPU has truly dropped off the PCIe bus (error -19),
  automatic recovery still fails.

- **`amdgpu.bapm=0`** -- Disables battery average power management.
  Relevant on mobile Polaris parts; harmless on desktop cards.

### Applying on Raspberry Pi

```bash
# On the GPU host (e.g. 192.168.0.80)
sudo cp /boot/cmdline.txt /boot/cmdline.txt.bak
# cmdline.txt is a single line -- append parameters (space-separated)
sudo sed -i 's/$/ amdgpu.runpm=0 amdgpu.gpu_recovery=1 amdgpu.bapm=0/' /boot/cmdline.txt
sudo reboot
```

### Applying on x86 (GRUB)

```bash
sudo sed -i 's/GRUB_CMDLINE_LINUX="\(.*\)"/GRUB_CMDLINE_LINUX="\1 amdgpu.runpm=0 amdgpu.gpu_recovery=1 amdgpu.bapm=0"/' /etc/default/grub
sudo update-grub
sudo reboot
```

## Post-Reboot Recovery Sequence

After a cold reboot, the GPU should be visible and functional. But
watch for the zombie container problem:

1. **Remove the old zombie container** (if still present):
   ```bash
   docker rm -f lms-amd-node-isolated 2>/dev/null || true
   # If rm hangs (D-state process), the host needs another reboot.
   # The container will be gone after reboot if it wasn't restarted.
   ```

2. **Verify Vulkan before starting containers**:
   ```bash
   # On the GPU host, test Vulkan directly (not in a container)
   vulkaninfo --summary  # should list the GPU
   # If this hangs, the Vulkan stack is not ready -- do NOT start
   # inference containers yet. Reboot again.
   ```

3. **Start a fresh inference container**:
   ```bash
   docker run -d --name lms-amd-fresh \
     --device /dev/dri:/dev/dri \
     --network host \
     -v lms_amd_profile:/root/.lmstudio \
     -v /mnt/docker-ssd/modelos:/root/.lmstudio/models:ro \
     <lms-image>
   ```

4. **Verify GPU compute works** (not just model loading):
   ```bash
   # Check VRAM is allocated (model loaded)
   cat /sys/class/drm/card2/device/mem_info_vram_used  # should show GB

   # Check GPU is actually computing (NOT 0%)
   cat /sys/class/drm/card2/device/gpu_busy_percent  # should be >0 during inference

   # Test inference end-to-end
   curl -s -m 30 http://127.0.0.1:1234/v1/chat/completions \
     -H "Content-Type: application/json" \
     -d '{"model":"<model-name>","messages":[{"role":"user","content":"hi"}],"max_tokens":5}'
   ```

## Key Diagnostic: gpu_busy_percent = 0% with Model Loaded

If after reboot:
- `lspci` shows the GPU
- `mem_info_vram_used` shows the model is loaded (several GB)
- `gpu_busy_percent` stays at 0% during inference requests
- `vulkaninfo` inside the container hangs

...the Vulkan ICD is not functional. The GPU is visible and VRAM is
allocable, but the compute backend cannot submit work. This is NOT
a container configuration error -- it is a host-level Vulkan stack
issue, likely caused by a zombie D-state process from the previous
crash holding DRM/Vulkan resources.

**Fix**: Ensure no zombie containers exist before starting the fresh
one. If the problem persists, perform another cold reboot and
verify `vulkaninfo` works on the host before starting any containers.

## LM Studio lmlink Topology (This Homelab)

```
192.168.0.100 (Intel ARC Pro 130T, Docker: lms-openvino-intel)
  Port 1236 -> container internal 1234
  lmlink-connector -> routes [rx480]-tagged models to 192.168.0.80

192.168.0.80 (AMD RX 480, Docker: lms-amd-node-isolated)
  Port 1234 (direct)
  lmlink-connector -> publishes models to Intel ARC node

192.168.0.105 (Swarm manager)
  wp-editorial_reviewer -> LLM_API_URL=192.168.0.100:1236
  wp-translator -> LLM_API_URL=192.168.0.80:1234
```

When the RX480 crashes, both nodes' inference breaks because the
Intel ARC node's lmlink routes tagged model requests to the dead
backend. See `references/amdgpu-runtime-crash-dstate.md` for the
model-name routing pitfall that prevents automatic OpenVINO fallback.

## Watchdog Script Concept

A systemd watchdog can detect the GPU crash early and attempt
recovery before the D-state process locks the host:

```bash
#!/bin/bash
# /usr/local/sbin/gpu-watchdog.sh
GPU_BUS=0001:01:00.0  # adjust to actual PCI address
GPU_CARD=card2         # adjust to actual card number

while true; do
    sleep 30
    # Check if GPU is still on the bus
    if [ ! -f "/sys/bus/pci/devices/$GPU_BUS/config" ]; then
        logger "gpu-watchdog: GPU disappeared from bus -- needs cold reboot"
        # Could trigger a smart plug power cycle here
        continue
    fi
    # Check for D-state inference processes
    D_PROCS=$(ps aux | grep -E 'llama-server|lms' | awk '$8 ~ /D/ {print $2}')
    if [ -n "$D_PROCS" ]; then
        logger "gpu-watchdog: D-state process detected ($D_PROCS) -- GPU crash"
        # Attempt PCIe device reset (may fail if device is gone)
        timeout 5 bash -c "echo 1 > /sys/bus/pci/devices/$GPU_BUS/reset" 2>/dev/null
        # If reset fails, reboot is the only option
        sleep 10
        if ps aux | grep -E 'llama-server|lms' | awk '$8 ~ /D/' | grep -q .; then
            logger "gpu-watchdog: D-state persists -- initiating reboot"
            # Uncomment when ready for automatic reboots:
            # /sbin/reboot
        fi
    fi
done
```

Note: The PCIe device reset (`echo 1 > .../reset`) often fails on
Polaris after a bus drop. The watchdog's main value is early
detection and logging, and optionally triggering an automatic
reboot or smart-plug power cycle before the user notices.

## Session Context

This reference captures the session where:
- The RX480 crashed mid-operation (ring sdma1 timeout, device lost
  from bus, recovery failed -19)
- The host was cold-rebooted
- A fresh LM Studio container was created (lms-amd-fresh)
- LM Link connectivity was restored
- Models loaded into VRAM (4.2GB/8GB)
- BUT gpu_busy_percent stayed at 0% and vulkaninfo hung inside
  the container -- the Vulkan ICD was not functional
- The old container (lms-amd-node-isolated) had a zombie D-state
  process that Docker could not remove
- The user asked how to prevent the recurring crash problem
- Kernel parameters (amdgpu.runpm=0, gpu_recovery=1, bapm=0) were
  recommended as mitigations