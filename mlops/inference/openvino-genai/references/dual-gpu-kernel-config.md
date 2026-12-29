# Dual-GPU Kernel Configuration — Khazad-dum

Detailed kernel-level configuration for the dual-GPU host (Intel Arc iGPU + AMD RX480 dGPU)
captured 2025-09-15. This file complements `intel-arc-igpu-notes.md` which covers
model conversion, server architecture, and performance benchmarks.

## Hardware

- CPU: Intel Core Ultra 9 285H (16C/16T, 400-5400 MHz)
- RAM: 91 GiB DDR5-5600 (2x48GB dual-channel)
- Swap: 8 GiB (/swap.img)
- GPU0 (iGPU): Intel Arc Pro 130T/140T (Arrow Lake-P, Xe2 128 EU) — PCI 00:02.0
- GPU1 (dGPU): AMD Radeon RX480 8GB GDDR5 (Ellesmere/Polaris10) — PCI 01:00.0
- NPU: Intel Meteor Lake NPU — PCI 00:0b.0

## GRUB / boot parameters

### /etc/default/grub
```
GRUB_CMDLINE_LINUX_DEFAULT="quiet splash pcie_aspm=off intel_iommu=off iommu=off amdgpu.lockup_timeout=10000,10000,10000,10000 amdgpu.runpm=0"
GRUB_CMDLINE_LINUX="intel_iommu=off iommu=off"
```

### Parameters and rationale

| Parameter | Value | Reason |
|-----------|-------|--------|
| `intel_iommu=off` | disabled | Prevents IOMMU conflicts with iGPU Intel Arc in compute workloads. Required for i915 stability. |
| `iommu=off` | disabled | Disables generic IOMMU. Active Intel IOMMU caused hangs with iGPU + dGPU PCIe combination. |
| `pcie_aspm=off` | disabled | Prevents PCIe bus timeouts/disconnections with RX480 (Ellesmere). |
| `amdgpu.lockup_timeout=10000,10000,10000,10000` | 10s | Raises lockup timeout for sdma/gfx/compute/vm. Prevents false GPU hang detection during long OpenCL/Vulkan workloads. |
| `amdgpu.runpm=0` | runtime PM off | Keeps RX480 permanently on. Sleep/wake causes artefacts and hangs on Ellesmere. |

## Kernel modules loaded

- `i915` 1.6.0 — Intel Arc (Arrow Lake-P), primary driver (5099520 bytes, 55 refs)
- `amdgpu` 3.64.0 — AMD RX480 (21569536 bytes, 1 ref)
- `xe` — available (CONFIG_DRM_XE=m) but NOT loaded; i915 has priority for Arrow Lake
- `intel_vpu` 1.0.0 — NPU Meteor Lake (firmware: vpu_37xx_v1.bin, scheduler mode: HW)
- `evdi` 1.14.16 — DisplayLink (4 instances for USB monitors)

## Render nodes

```
/dev/dri/renderD128 → 01:00.0 AMD RX480 (amdgpu) [226:128]
/dev/dri/renderD129 → 00:02.0 Intel Arc (i915)   [226:129]
```

Note: renderD128 = AMD, renderD129 = Intel. The numbering follows PCI bus order, not
GPU type. Always verify with `ls -la /dev/dri/by-path/` before pinning devices.

## amdgpu module parameters (key ones)

```
lockup_timeout      = 10000,10000,10000,10000  (overridden from cmdline)
runpm               = 0                        (overridden from cmdline)
dc                  = 0                        (Display Core legacy DAL)
gpu_recovery        = 0                        (auto-recovery off)
ip_block_mask       = 4294967295               (all IP blocks enabled)
pg_mask             = 4294967295               (full power gating)
cg_mask             = 18446744073709551615     (full clock gating)
ppfeaturemask       = 0xffffffff               (all powerplay features)
pcie_p2p            = Y
sched_jobs          = 32
sched_hw_submission = 2
cwsr_enable         = 1
max_num_of_queues_per_device = 4096
```

## i915 module parameters

All `/sys/module/i915/parameters/*` are empty (kernel defaults, no modprobe overrides).
Key kernel config values from /boot/config-7.0.0-31-generic:
```
CONFIG_DRM_I915_REQUEST_TIMEOUT=20000
CONFIG_DRM_I915_FENCE_TIMEOUT=10000
CONFIG_DRM_I915_HEARTBEAT_INTERVAL=2500
CONFIG_DRM_I915_PREEMPT_TIMEOUT=640
CONFIG_DRM_I915_PREEMPT_TIMEOUT_COMPUTE=7500
CONFIG_DRM_I915_TIMESLICE_DURATION=1
```

## Kernel config highlights (GPU-related)

```
CONFIG_DRM_I915=m, CONFIG_DRM_AMDGPU=m, CONFIG_DRM_XE=m
CONFIG_HSA_AMD=y, CONFIG_HSA_AMD_SVM=y, CONFIG_HSA_AMD_P2P=y
CONFIG_INTEL_IOMMU=y, CONFIG_AMD_IOMMU=y  (compiled but disabled via cmdline)
CONFIG_PCIEASPM=y, CONFIG_PCIEASPM_DEFAULT=y
CONFIG_VFIO=m, CONFIG_VFIO_PCI_VGA=y, CONFIG_VFIO_PCI_IGD=y
```

## Firmware

- i915: mtl_gsc_1.bin (GSC), HuC authenticated for all workloads, PXP active
- amdgpu: polaris10_{ce,me,pfp,mec,rlc,smc,sdma,mc,uvd}.bin
- NPU: intel/vpu/vpu_37xx_v1.bin (version 20260630*MTL_CLIENT_SILICON)

## Graphics stack versions

- Mesa: 26.2.2 (kisak-mesa PPA)
- Vulkan: 1.4.341
- libdrm: 2.4.134-3~kisak~r
- OpenGL: 4.6 Compatibility Profile (Mesa Intel(R) Graphics (ARL))

## OpenVINO / oneAPI (host)

- OpenVINO: 2024.6.0.17404 (host) — plugins: CPU, GPU, NPU, Auto, Hetero
- oneAPI: 2025.1 + 2026.0 (DPC++ compiler, MKL SYCL, TBB, OpenMP, UMF)
- Level-Zero: intel-level-zero-gpu 1.3.29735.27, libze1 1.28.2-2, libze-intel-gpu1 26.05.37020.3
- intel-gpu-tools 2.3-1

## Container: intel-gemma4-optimum (actual running config)

### Docker compose (full, verified 2025-09-15)

```yaml
intel-gemma4-optimum:
    build:
      context: ./intel-gemma4-optimum
      dockerfile: Dockerfile
    image: ia-services-stack-lms-optimum-intel:latest
    container_name: intel-gemma4-optimum
    restart: unless-stopped
    privileged: true
    shm_size: "64gb"
    ports:
      - "8006:8000"
    ipc: host
    ulimits:
      memlock:
        soft: -1
        hard: -1
      nofile:
        soft: 65536
        hard: 65536
    devices:
      - /dev/dri:/dev/dri
    group_add:
      - "44"    # video
      - "992"   # render
    volumes:
      - /home/arkantu/produccion/modelos:/models:rw
      - /opt/intel/oneapi:/opt/intel/oneapi:ro
      - /opt/llama-cpp-intel-arc/build_sycl/bin:/opt/llama-sycl/bin:ro
      - ./intel-gemma4-optimum/entrypoint.sh:/entrypoint.sh:ro
      - ./intel-gemma4-optimum/server.py:/app/server.py:ro
      - ov_cache:/tmp/ov_cache
    environment:
      - MODELS_DIR=/models/.openvino-ir
      - MODEL_PATH=/models/.openvino-ir/qwen2.5-7b-instruct-int4-ov
      - DEVICE=GPU
      - PRELOAD_MODELS=qwen2.5-3b-instruct-int4-ov,qwen2.5-7b-instruct-int4-ov,qwen2.5-coder-7b-instruct-int4-ov,gpt-oss-20b-int4-ov
      - ONEAPI_DEVICE_SELECTOR=level_zero:*
      - ZES_ENABLE_SYSMAN=1
      - ZE_AFFINITY_MASK=0
      - UR_L0_ENABLE_RELAXED_ALLOCATION_LIMITS=1
      - SYCL_PI_LEVEL_ZERO_USM_RESIDENT=1
      - NEOReadDebugKeys=1
      - OverrideGpuAddressSpace=48
      - DisableImplicitScaling=0
      - IGC_EnableDPEmulation=0
      - MESA_VK_DEVICE_SELECT=8086:7d51!
      - GGML_VK_VISIBLE_DEVICES=0
      - OMP_NUM_THREADS=16
      - KMP_AFFINITY=granularity=fine,compact,1,0
    deploy:
      placement:
        constraints:
        - node.hostname == khazad-dum
```

### Base image (corrected)

The container now uses `python:3.11-slim` as base (NOT `openvino/ubuntu24.10_runtime`).
Intel Compute Runtime is installed from Intel's apt repo (noble):
  - intel-level-zero-gpu, intel-opencl-icd, libze1, libigc1, libigdgmm12

### Pip packages (exact versions)
```
openvino==2026.3.0
openvino-genai==2026.3.0.0
openvino-tokenizers==2026.3.0.0
optimum-intel==1.27.0
optimum==2.1.0
transformers==4.57.6
nncf==3.3.0
```

### Level-Zero / SYCL environment variables

| Variable | Value | Purpose |
|----------|-------|---------|
| `ONEAPI_DEVICE_SELECTOR` | `level_zero:*` | Select only Level-Zero devices |
| `ZE_AFFINITY_MASK` | `0` | Pin to GPU 0 (Intel Arc = renderD129) |
| `ZES_ENABLE_SYSMAN` | `1` | Enable Sysman for power/thermal management |
| `UR_L0_ENABLE_RELAXED_ALLOCATION_LIMITS` | `1` | Allow allocations exceeding VRAM (use host memory) |
| `SYCL_PI_LEVEL_ZERO_USM_RESIDENT` | `1` | Keep USM resident on GPU to reduce migrations |
| `NEOReadDebugKeys` | `1` | Enable NEO runtime debug keys |
| `OverrideGpuAddressSpace` | `48` | Override GPU address space (48-bit for Arrow Lake) |
| `DisableImplicitScaling` | `0` | Allow implicit scaling between tiles |
| `IGC_EnableDPEmulation` | `0` | Disable DP emulation in IGC |
| `MESA_VK_DEVICE_SELECT` | `8086:7d51!` | Select only Intel Arc for Vulkan |
| `GGML_VK_VISIBLE_DEVICES` | `0` | llama.cpp Vulkan uses only device 0 |
| `OMP_NUM_THREADS` | `16` | 16 OpenMP threads (one per logical core) |
| `KMP_AFFINITY` | `granularity=fine,compact,1,0` | Fine-grained compact affinity for OpenMP |

### Models precargados

| Model | Path | Notes |
|-------|------|-------|
| qwen2.5-3b-instruct-int4-ov | /models/.openvino-ir/ | ~35 tok/s |
| qwen2.5-7b-instruct-int4-ov | /models/.openvino-ir/ | ~21 tok/s |
| qwen2.5-coder-7b-instruct-int4-ov | /models/.openvino-ir/ | ~17 tok/s |
| gpt-oss-20b-int4-ov | /models/.openvino-ir/ | MoE, ~1.4 tok/s (unusable) |
| qwen1.5-moe-a2.7b-chat-int4-ov | /models/.openvino-ir/ | MoE (not preloaded) |

### Other GPU containers on this host

| Container | Image | Port | GPU |
|-----------|-------|------|-----|
| lms-amd-rx480 | lms-node-amd:latest | 1235→1234 | AMD RX480 (LM Studio) |
| comfyui | ia-comfyui:latest | 8188 | (per config) |

## dmesg highlights (boot)

```
i915 1.6.0 initialized for 00:02.0 — GSC firmware mtl_gsc_1.bin loaded, HuC authenticated
amdgpu 3.64.0 initialized for 01:00.0 — 36 CUs active (4 SE × 1 SH × 9 CU), runtime PM off
intel_vpu 1.0.0 initialized for 00:0b.0 — scheduler mode HW
amdgpu: Disabling VM faults because of PRT request (normal with PRT)
```