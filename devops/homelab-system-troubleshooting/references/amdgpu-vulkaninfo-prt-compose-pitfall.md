# Watchdog v5.7 — vulkaninfo PRT Trigger + Compose Target Pitfall + ICD Host Disable

Date: 2026-10-01
Host: khazad-dum (AMD RX480 Polaris10 via OCuLink riser, Intel Arc ARL iGPU)

## Problem

After applying all 5 fixes from the Sep 30 document (modprobe params, GRUB
pci=noaer, watchdog v5.7, RADV_PERFTEST, GGML_VK_ALLOW_EXOTIC), a reboot
still resulted in the GPU dying ~200s after boot with the same pattern:
PRT → zombie → config-space-0xFF.

## Diagnostic Timeline (boot of 2026-10-01 15:49)

- 15:49:24 — amdgpu init OK, GPU detected POLARIS10
- 15:50:12 — container ia-gpu-amd-rx480 starts
- 15:50:13 — "Disabling VM faults because of PRT request!" (1s after container start!)
- 15:52:40 — GPU zombie (busy=0%, VRAM=2GB allocated, 120s)
- 15:52:45 — watchdog kills container (exit 137), attempts SBR
- 15:53:02 — SBR fails, GPU dead (config space 0xFF)

The PRT fired 1 second after container start — before the LLM model loaded.

## Root Cause 1: vulkaninfo --summary in entrypoint

The entrypoint (`ia-services-stack/ia-gpu-amd-rx480/entrypoint.sh`) ran
`vulkaninfo --summary` at line ~32 to verify the GPU was present. This
probes ALL Vulkan extensions including sparse resources (PRT). On Polaris
with 256M GART, the probe alone fires PRT.

The `RADV_PERFTEST=no_sam` export was in the wrapper section at line ~114,
AFTER vulkaninfo ran. So vulkaninfo ran without PRT protection.

### Fix

Replaced `vulkaninfo --summary` with sysfs-based GPU detection:
- Check `/dev/dri/renderD128` and `/dev/dri/card1` exist
- Read `/sys/class/drm/card1/device/vendor` and verify == `0x1002`
- No Vulkan calls at all during verification

Moved `RADV_PERFTEST=no_sam` and `GGML_VK_ALLOW_EXOTIC_SUBGROUP_OPS=0`
exports to the TOP of the entrypoint (line ~12), before any Vulkan call.

## Root Cause 2: Fixes applied to wrong compose directory

The Sep 30 fixes were applied to `/home/arkantu/produccion/lms-amd-rx480/`
— an obsolete directory with no active compose and no container. The real
container `ia-gpu-amd-rx480` runs from `/home/arkantu/produccion/ia-services-stack/`.

### Fix

- Deleted `/home/arkantu/produccion/lms-amd-rx480/` entirely
- Applied fixes to `ia-services-stack/docker-compose.yml` and
  `ia-services-stack/ia-gpu-amd-rx480/entrypoint.sh`
- Also deleted Seafile conflict file in the real directory

### Verification command

```bash
docker compose ls  # shows active compose projects
docker inspect ia-gpu-amd-rx480 --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}'
```

## Root Cause 3: radeon_icd.json active on host

Even though ollama, gnome-shell, and the user profile all set
`VK_ICD_FILENAMES=intel_icd.json`, the file `radeon_icd.json` was still
present in `/usr/share/vulkan/icd.d/`. Any host process without explicit
VK_ICD_FILENAMES loads ALL ICD files and can touch the RX480.

### Fix

```bash
sudo mv /usr/share/vulkan/icd.d/radeon_icd.json /usr/share/vulkan/icd.d/radeon_icd.json.disabled
```

The container has `VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/radeon_icd.json`
in its compose environment, so it still finds the file inside its own
filesystem (the file exists inside the container image, not via host mount).

## Changes Applied

### docker-compose.yml (ia-services-stack)

Added to `ia-gpu-amd-rx480` environment:
```yaml
- RADV_PERFTEST=no_sam
- GGML_VK_ALLOW_EXOTIC_SUBGROUP_OPS=0
```

### entrypoint.sh (ia-gpu-amd-rx480)

1. Added at top (before any Vulkan call):
   ```bash
   export RADV_PERFTEST="no_sam"
   export GGML_VK_ALLOW_EXOTIC_SUBGROUP_OPS=0
   ```

2. Replaced `vulkaninfo --summary` check with sysfs vendor check

3. Removed duplicate `RADV_PERFTEST` export from wrapper section

### Host

- `radeon_icd.json` → `radeon_icd.json.disabled` in `/usr/share/vulkan/icd.d/`

## Pending

- Reboot required to recover GPU (config space 0xFF, unrecoverable without
  power cycle)
- After reboot, verify container healthy and GPU stable for >15 min
- Update docs/rx480-freeze-fixes-2026-09-30.md with correction about
  wrong compose target