# Ring comp_1.2.0 Timeout → Cross-GPU "Bad Page Map" → System Freeze

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


A fourth distinct RX480 crash pattern (2026-09-23, second crash same day):
ring comp_1.2.0 timeout → device lost from bus → GPU recovery -19 →
**secondary "Bad page map in process python3" kernel BUG** with i915
call traces → full system freeze.

The "Bad page map" BUG is a CROSS-GPU corruption: when amdgpu disappears
from the bus, the kernel's memory teardown corrupts page table entries
in processes that also have i915 (Intel Arc) GPU memory mappings. The
openvino-embedding service (python3 on Intel Arc) was killed by the
kernel's page table validation during munmap of i915 gem objects, with
the BUG firing in vms_complete_munmap_vmas. This freezes the system
because the BUG fires under mmap_lock.

Key differences from other patterns:
- NOT DMAR/MGAW (IOMMU already disabled)
- NOT "last message was failed" (no PCIe comm loss messages)
- NOT warm-boot VRAM (GPU initialized fine at boot)
- NOT config-space 0xff (GPU didn't appear in lspci at all after reboot)

GRUB params (gpu_recovery=1, lockup_timeout=10000) did NOT prevent
the crash — the GPU electrically disappeared from PCIe, so the
driver's reset mechanism returned -19 (ENODEV). The watchdog v5.4
could not act because the crash was sub-second (faster than the 3s
poll interval).

**Critical finding: panic_on_oops=1 is what converts the "Bad page
map" BUG into an unrecoverable system hang.** The BUG itself is a
kernel warning about page table corruption during munmap of i915
gem objects when amdgpu has disappeared from the bus. With
panic_on_oops=0, the BUG becomes a warning and the system survives
(though the RX480 is still lost). Set via
`/etc/sysctl.d/99-gpu-hardlockup.conf` or `sysctl -w
kernel.panic_on_oops=0`. Note: the existing 3-layer freeze
protection intentionally sets panic_on_oops=1 for hard lockups —
the tension is that panic_on_oops helps for hard lockups but hurts
for this cross-GPU page table BUG. The ideal fix is upgrading the
kernel to 7.0.0-34+ (may fix the cross-GPU teardown bug) so the BUG
doesn't fire at all.

Post-reboot: GPU NOT on PCI bus at all (lspci empty, no sysfs entry).
Bridge 0000:00:06.0 present but GPU not re-enumerated. Requires cold
boot (power cycle). Warm reboot does not re-enumerate.

wp-translator = medical-translator (Docker, khazad-dum :8090), cuyo compose
apunta a 192.168.0.100:8285 (RX480, LM Studio Vulkan) y no al 8000 de Intel
Arc OpenVINO: el 7B cayó igualmente en el límite de Polaris.

**Prevention measures (3 layers):**
1. **Avoid ring timeout at origin**: switch medical-translator to a
   model within the 3B safe limit (Qwen3-4B, Qwen3-1.7B, or
   Qwen3-0.6B from the 7 RX480-indexed models), OR redirect to Intel
   Arc OpenVINO (port 8000) which handles 7B+ models safely.
2. **Survive the BUG**: set `kernel.panic_on_oops=0` so the cross-GPU
   page table corruption becomes a warning, not a system hang. The
   RX480 is still lost but the Intel Arc services survive.
3. **Fix the kernel bug**: upgrade 7.0.0-31 → 7.0.0-34 (available via
   apt). The cross-GPU "Bad page map" in vms_complete_munmap_vmas
   may be fixed in newer kernels' DRM memory teardown path.

See `references/amdgpu-ring-timeout-bad-page-map-cross-gpu.md` for
the full timeline, root cause analysis, and diagnostic commands.

