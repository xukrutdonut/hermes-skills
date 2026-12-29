# GPU Isolation via Vulkan ICD Separation

## Problem

On a dual-GPU system (Intel Arc iGPU + AMD RX 480 dGPU on the same
host), the RX 480 crashed repeatedly under load because multiple host
processes could open the GPU simultaneously:

- LM Studio desktop (AppImage) discovered the RX480 via Vulkan and
  could route inference to it.
- Ollama (systemd service) discovered the RX480 via Vulkan and listed
  it as a discrete GPU target.
- Any shell process inheriting VK_ICD_FILENAMES with both ICDs could
  access the RX480.

When two workloads hit the RX480 at once (e.g. LM Studio desktop
loading a model while Ollama also tried to use it), the GPU dropped
off the PCIe bus (`device lost from bus!`, DMAR IOMMU fault 0x0d),
processes entered D-state, and the session froze.

## Solution: ICD-Level GPU Isolation

Restrict the host to the Intel Arc iGPU only, and give the RX480
exclusively to a Docker container. This is **Layer 0** — it prevents
the crash by ensuring only one process can ever open the RX480.

### How Vulkan ICD Files Work

Vulkan uses ICD (Installable Client Driver) JSON files to enumerate
available GPUs. `VK_ICD_FILENAMES` (and the newer `VK_DRIVER_FILES`)
controls which ICD files Vulkan loads. Each ICD file points to a
vendor-specific driver library:

```
/usr/share/vulkan/icd.d/intel_icd.json   -> libvulkan_intel.so  (Intel)
/usr/share/vulkan/icd.d/radeon_icd.json  -> libvulkan_radeon.so  (AMD)
```

If `VK_ICD_FILENAMES` lists both, Vulkan sees BOTH GPUs. If it lists
only one, Vulkan sees only that vendor's GPUs.

### Host Isolation: Remove radeon ICD from All Host Env Sources

There are **5 places** that can set VK_ICD_FILENAMES on a typical
Ubuntu/GNOME system. ALL must be changed or the isolation leaks:

1. **`/etc/profile.d/<custom>.sh`** — sourced by all login shells
2. **`~/.bashrc`** — sourced by interactive bash
3. **`~/.profile`** — sourced by login shells
4. **`~/.config/environment.d/<custom>.conf`** — sourced by systemd
   user session (GNOME, desktop apps)
5. **`/etc/systemd/system/<service>.service`** — per-service
   `Environment=` lines

```bash
# Example: in each file, change
VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/intel_icd.json:/usr/share/vulkan/icd.d/radeon_icd.json
# to
VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/intel_icd.json
```

Also set these to reinforce Intel-only selection:
```
MESA_VK_DEVICE_SELECT=8086:*
VK_DRIVER_FILES=/usr/share/vulkan/icd.d/intel_icd.json
DRI_PRIME=pci-0000_00_02_0
```

### Ollama-Specific: Force Intel Arc + Enable iGPU

Ollama discards the Intel Arc as "integrated GPU" by default
(`dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1`).
Without enabling it, Ollama falls back to CPU-only after isolation.

```ini
# /etc/systemd/system/ollama.service — add:
Environment="VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/intel_icd.json"
Environment="VK_DRIVER_FILES=/usr/share/vulkan/icd.d/intel_icd.json"
Environment="MESA_VK_DEVICE_SELECT=8086:*"
Environment="DRI_PRIME=pci-0000_00_02_0"
Environment="OLLAMA_IGPU_ENABLE=1"
```

After editing: `sudo systemctl daemon-reload && sudo systemctl restart ollama`

Verify: `journalctl -u ollama --since "1 min ago" | grep 'inference compute'`
should show only `Intel(R) Graphics (ARL)`, NOT `AMD Radeon RX 480`.

### Container Isolation: Give RX480 Exclusively to One Container

The container's `docker-compose.yml` passes the RX480's render node
and sets the radeon ICD as the ONLY Vulkan driver inside:

```yaml
services:
  lms-amd-rx480:
    image: lms-node-amd:latest
    container_name: lms-amd-rx480
    restart: unless-stopped
    devices:
      # RX480 = PCI 01:00.0 = renderD128 + card1
      - /dev/dri/renderD128:/dev/dri/renderD128
      - /dev/dri/card1:/dev/dri/card1
      - /dev/kfd:/dev/kfd
    environment:
      - MESA_VK_DEVICE_SELECT=1002:67df!
      - DRI_PRIME=1
      - GGML_VK_VISIBLE_DEVICES=0
      - VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/radeon_icd.json
    volumes:
      - lms_amd_profile:/root/.lmstudio
      - /home/arkantu/modelos_ssd_amd:/root/.lmstudio/models:ro
      - ./entrypoint.sh:/root/lms-amd-entrypoint.sh:ro
    entrypoint: ["/root/lms-amd-entrypoint.sh"]
    healthcheck:
      test: ["CMD-SHELL", "curl -sf --max-time 5 http://localhost:1234/api/v0/models || exit 1"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 60s
```

### Pitfall: Docker Compose Device Mapping with by-path Symlinks

Docker Compose rejects short-form device mappings that use `/dev/dri/by-path/`
symlinks:

```yaml
# FAILS: "confusing device mapping, please use long syntax"
- /dev/dri/by-path/pci-0000:01:00.0-render:/dev/dri/renderD128

# ALSO FAILS with long syntax: "device access at 16 field cannot be empty"
- source: /dev/dri/by-path/pci-0000:01:00.0-render
  target: /dev/dri/renderD128

# WORKS: use direct /dev/dri/ paths (the symlinks resolve to these)
- /dev/dri/renderD128:/dev/dri/renderD128
- /dev/dri/card1:/dev/dri/card1
```

The by-path symlinks are nice for documentation but Docker's device
cgroup logic doesn't follow them. Always map the actual char device
paths. To find the correct render node for a GPU:

```bash
# Check which render node maps to which PCI device
for r in /dev/dri/by-path/pci-*-render; do
  target=$(readlink -f "$r")
  pci=$(basename "$r" | sed 's/pci-//;s/-render//')
  echo "$r -> $target (PCI $pci)"
done
# /dev/dri/by-path/pci-0000:01:00.0-render -> /dev/dri/renderD128 (RX480)
# /dev/dri/by-path/pci-0000:00:02.0-render -> /dev/dri/renderD129 (Intel Arc)
```

### Killing Stale Host Processes After Isolation

Existing LM Studio desktop processes (lmlink-connector, systemresourcesworker)
inherit the old environment with both ICDs. They must be killed so they
restart with the new Intel-only env:

```bash
# Find host-side LM Studio processes (NOT the container's, which run as root)
ps aux | grep -i 'lmstudio\|llmster' | grep -v grep | grep -v conky

# Kill them (they'll respawn via desktop autostart or manual launch)
kill <pids>
```

Container processes (lms-amd-rx480) run as root and have /root/.lmstudio
paths — don't kill those.

## Verification

After isolation, verify the split:

```bash
# Host should see ONLY Intel
vulkaninfo --summary | grep deviceName
# -> Intel(R) Graphics (ARL)

# Ollama should see ONLY Intel Arc
journalctl -u ollama --since "5 min ago" | grep 'inference compute'
# -> Intel(R) Graphics (ARL)

# Container should see ONLY AMD RX 480
docker exec lms-amd-rx480 vulkaninfo --summary | grep deviceName
# -> AMD Radeon RX 480 Graphics (RADV POLARIS10)
```

## Relationship to Other Prevention Layers

This is **Layer 0** — the most fundamental prevention. It works
BEFORE the driver-level (Layer 1: lockup_timeout, gpu_recovery),
container-level (Layer 2: healthcheck), and watchdog (Layer 4)
layers. By ensuring only one process can access the GPU, it
eliminates the contention that triggers most "device lost from bus"
crashes in dual-GPU systems.

| Layer | What it prevents | Where |
|-------|------------------|-------|
| 0: ICD isolation | Multiple processes opening GPU | env files + compose |
| 1: amdgpu params | Driver waiting forever on lockup | modprobe.d + cmdline |
| 2: healthcheck | Container running on dead GPU | docker-compose.yml |
| 3: entrypoint timeout | Probe entering D-state | entrypoint.sh |
| 4: systemd watchdog | Silent 0% busy with VRAM loaded | gpu-watchdog.service |

## Session Context

This reference captures the session where:
- The RX480 crashed 3 times in one day (kernel panics, session freezes)
  because LM Studio desktop and Ollama both tried to use it
- The RX480 was isolated to the `lms-amd-rx480` container exclusively
- The host (Ollama, LM Studio desktop) was restricted to Intel Arc only
- The `lms-amd-rx480` compose was reactivated from `.disabled` state
- The entrypoint was restored from `.orig` (with GPU Vulkan verification)
- LMLink was re-established: Khazad-dum-AMD-eGPU <-> intel-arc-vulkan