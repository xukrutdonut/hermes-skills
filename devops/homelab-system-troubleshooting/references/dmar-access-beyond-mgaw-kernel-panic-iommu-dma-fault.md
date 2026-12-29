# DMAR "Access beyond MGAW" → Kernel Panic (IOMMU DMA Fault)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


On systems with Intel IOMMU enabled (`intel_iommu=on iommu=pt`) and a
GPU with a 40-bit DMA mask (e.g. AMD Polaris RX 480), the kernel IOVA
allocator (working top-down) can assign DMA addresses beyond the
IOMMU's Maximum Guest Address Width (MGAW). The IOMMU blocks the DMA
with `DMAR: ... Access beyond MGAW`, the GPU ring times out, amdgpu
reset fails, and `hung_task_panic=1` triggers a kernel panic.

This is a **distinct failure mode** from Vulkan crashes, warm-boot VRAM
bugs, D-state device-lost crashes, and hard lockups. Key signature in
logs:

```
DMAR: [DMA Read NO_PASID] Request device [01:00.0] fault addr 0x14104202000 [fault reason 0x04] Access beyond MGAW
amdgpu: ring comp_1.2.0 timeout, signaled seq=496, emitted seq=499
```

**Fix**: if the system does not use VFIO passthrough (no VMs), disable
the IOMMU entirely: change GRUB `intel_iommu=on,sm_off iommu=pt` to
`intel_iommu=off iommu=off`, `update-grub`, reboot.

**Watchdog v3**: the crash also revealed that the v2 watchdog only
detected stall when sysfs was *inaccessible*, but the GPU was hung for
~42s while sysfs still returned a fixed value. v3 adds
stuck-at-same-value detection: if `gpu_busy_percent` doesn't change for
`STALL_SECONDS`, the GPU is declared zombie even if sysfs responds.

See `references/amdgpu-dmar-mgaw-iommu-panic.md` for the full diagnostic
chain, IOVA allocator analysis, verification steps, and the watchdog v3
improvement.

