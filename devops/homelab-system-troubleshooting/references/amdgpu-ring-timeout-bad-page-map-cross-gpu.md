# amdgpu Ring comp_1.2.0 Timeout → Bad Page Map → System Freeze

## Date

2026-09-23 (second crash same day, after GRUB params update).

## Crash Pattern

This is a DISTINCT failure mode from previously documented crashes:
- NOT DMAR/MGAW (no IOMMU, intel_iommu=off iommu=off already set)
- NOT "last message was failed" PCIe comm loss
- NOT warm-boot VRAM 0xffffffff
- NOT config-space 0xff hot-plug failure

**CORRECTION**: This IS a 7B model overload. The model was
DeepSeek-Coder-7B-Instruct-v1.5 Q4_K_M (4.0 GB GGUF), exceeding the
3B safe limit for Polaris Vulkan compute. The ring instance was
comp_1.2.0 (vs comp_1.1.0 in the polaris-model-size-limit section),
but the root cause is the same class: 7B shaders exceed the compute
ring timeout window. The prior version of this file incorrectly
stated the model was within the 3B safe limit.

New signature: ring comp_1.2.0 timeout → device lost from bus →
GPU recovery -19 → **secondary "Bad page map" kernel BUG in a
different GPU's driver (i915)** → full system freeze.

## Timeline (from journalctl -b -1)

```
21:11:53  Boot. RX480 (POLARIS10 0000:01:00.0) initializes OK with amdgpu.
          Kernel cmdline includes amdgpu.gpu_recovery=1,
          amdgpu.lockup_timeout=10000,10000,10000,10000,
          amdgpu.runpm=0, amdgpu.vm_fault_stop=0.
21:12:00  Services start: openvino-embedding (Qwen3 on Intel Arc),
          ollama, Docker containers.
21:12:42  qwen3-embedding loaded on Intel Arc iGPU.
          bge-m3 starts loading.
21:12:50  Container ia-gpu-amd-rx480 starts llama-server.re (pid 11103)
          via Vulkan. Loading DeepSeek-Coder-7B-Instruct-v1.5
          Q4_K_M (4.0 GB GGUF). Serving wp-translator = medical-
          translator (batch LLM translation via port 8285).
21:13:13  CRASH:
          amdgpu ring comp_1.2.0 timeout, signaled seq=3056, emitted seq=3058
          Process: llama-server.re pid 11103
          GPU reset begin -> device lost from bus!
          GPU reset end with ret = -19 (ENODEV)
          GPU Recovery Failed: -19
21:13:23  Second GPU reset attempt: same result. -19.
21:13:35  BUG: Bad page map in process python3  pte:9b8e79909
          Call trace: vms_complete_munmap_vmas <- do_vmi_align_munmap <-
          __vm_munmap <- __x64_sys_munmap
          With i915_gem_object_wait / i915_gem_wait_ioctl in the trace.
          -> System frozen. Manual reboot required.
```

## Root Cause Analysis

### Primary: amdgpu ring comp_1.2.0 timeout (7B model overload)

The compute ring (comp_1.2.0) timed out during Vulkan inference.
This is the same ring family as the comp_1.1.0 timeouts documented
in polaris-model-size-limit, but on a different ring instance.
The GPU was running DeepSeek-Coder-7B-Instruct-v1.5 Q4_K_M (4.0 GB
GGUF), which exceeds the 3B safe limit for Polaris Vulkan compute.
The 7B shader kernels are too heavy for the compute ring timeout
window, regardless of batch size or concurrency.

The prior version of this file incorrectly stated the model was
within the 3B safe limit and speculated that batch size or
concurrency was the trigger. The root cause is model size, same
as the comp_1.1.0 pattern.

### Secondary: Cross-GPU "Bad page map" kernel BUG

When the RX480 disappeared from the PCIe bus (device lost from bus,
-19), the kernel's memory management could not cleanly tear down
the GPU's memory mappings. The python3 process (openvino-embedding
service running on the Intel Arc iGPU) had memory mappings via
i915 that shared kernel memory infrastructure with the amdgpu
mappings. The "Bad page map" BUG in vms_complete_munmap_vmas with
i915_gem_wait_ioctl in the call trace indicates the page table
corruption propagated to the i915 driver's gem object wait path.

This is a CROSS-GPU corruption: amdgpu dies, but i915 processes
with active GPU memory mappings get killed by the kernel's page
table validation. The system freezes because the BUG is in the
munmap path which holds mmap_lock.

### Tertiary: panic_on_oops=1 converts BUG to system hang

The "Bad page map" BUG is normally a kernel warning that kills the
offending process but leaves the system running. However, with
`panic_on_oops=1` (set by the 3-layer freeze protection in
`/etc/sysctl.d/99-gpu-hardlockup.conf`), any kernel BUG triggers a
panic and system hang. This is the reason the entire system froze
instead of just the python3 process dying.

**Tension**: panic_on_oops=1 is intentionally set for hard lockup
detection (the softdog + hardlockup_panic stack needs it to convert
lockups into reboots). But for this cross-GPU page table BUG,
panic_on_oops=1 makes things worse — the BUG is recoverable (kill
the process, lose the RX480, keep the Intel Arc services).

**Mitigation**: set `kernel.panic_on_oops=0` to survive the BUG.
The RX480 is still lost, but the system stays up. The ideal fix is
upgrading the kernel (7.0.0-31 → 7.0.0-34+) so the cross-GPU
teardown bug doesn't fire at all.

### Why GRUB params didn't help

The kernel cmdline had:
  amdgpu.gpu_recovery=1
  amdgpu.lockup_timeout=10000,10000,10000,10000
  amdgpu.runpm=0
  amdgpu.vm_fault_stop=0

These params:
- gpu_recovery=1: enabled GPU reset on timeout, but reset FAILED
  with -19 (device lost from bus). The reset mechanism cannot
  recover a device that has electrically disappeared from PCIe.
- lockup_timeout=10000: extended the timeout to 10s per ring,
  but the GPU still timed out. The issue is not timeout duration
  but the GPU hardware becoming unresponsive.
- runpm=0: disabled runtime power management (correct for eGPU).
- vm_fault_stop=0: disabled VM fault stop (correct for compute).

The params CANNOT prevent a hardware-level PCIe link drop. They
only control the driver's response to it.

### Why the watchdog v5.4 didn't act

The watchdog polls every 3s (POLL_INTERVAL=3). The crash sequence
from ring timeout to "device lost from bus" was under 1 second.
The GPU went from functional to gone before the next poll cycle.
The watchdog log shows no alert messages for this crash — only
the startup message at 21:17:04 (after reboot).

## Post-Crash State

After reboot, the RX480 was NOT on the PCI bus at all:
- `lspci` did not list it (no 01:00.0 entry)
- `/sys/bus/pci/devices/0000:01:00.0` did not exist
- Bridge parent 0000:00:06.0 was present but GPU not enumerated
- Container ia-gpu-amd-rx480: Exited(1) — "No se detectó ninguna
  GPU AMD activa por Vulkan"
- Container ia-gpu-intel-openvino: Exited(255) — also down

This is different from previous crashes where the GPU appeared in
lspci with config space 0xff. Here it didn't appear at all — the
PCIe bridge didn't re-enumerate the device after reboot.

## Recovery

Requires cold boot (full power cycle, not warm reboot). The PCIe
bridge does not re-enumerate the GPU after a warm reboot when the
GPU was lost from the bus due to a ring timeout crash.

## wp-translator Workload Context

wp-translator is a Docker Swarm service on .105 that uses the RX480
(via LM Studio on khazad-dum .100, port 1235) as its LLM backend
for batch WordPress content translation. The service sends
translation requests to llama-server running on the RX480 via
Vulkan. Previous session (20260923_181003) already escalated this
crash pattern and did a cold boot + GRUB update, but the crash
recurred with the same workload.

The medical-translator service on khazad-dum (port 8090) is a
separate service that uses a different endpoint (192.168.0.100:8285,
Intel Arc OpenVINO) and was NOT the trigger.

## Open Questions

- Is the ring comp_1.2.0 timeout caused by the wp-translator
  workload pattern (batch requests, specific prompt lengths) rather
  than model size? The model was within the 3B safe limit.
- Would limiting batch size or request concurrency in wp-translator
  reduce the ring timeout risk?
- Is there a VRAM pressure component? (bge-m3 was loading on Intel
  Arc at the same time — was there memory contention in the kernel's
  GPU memory manager between i915 and amdgpu?)
- The cross-GPU "Bad page map" corruption suggests the kernel's
  GPU memory teardown for amdgpu can corrupt i915 mappings. This
  may be a kernel bug specific to dual-GPU systems where both GPUs
  have active memory mappings in the same process or shared pages.

## Diagnostic Commands for This Pattern

```bash
# Check if GPU is on the bus at all (not just driver missing)
lspci -s 01:00.0
ls /sys/bus/pci/devices/0000:01:00.0

# Check bridge parent
cat /sys/bus/pci/devices/0000:00:06.0/uevent

# Previous boot crash logs
journalctl -b -1 --no-pager -o short-iso | grep -iE 'ring|timeout|device lost|GPU reset|Bad page|BUG'

# Watchdog log
cat /var/log/gpu-watchdog.log | tail -30

# Container status
docker ps -a --format '{{.Names}}\t{{.Status}}' | grep -iE 'rx480|amd|openvino'
```