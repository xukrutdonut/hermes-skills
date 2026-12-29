# DMAR "Access beyond MGAW" → amdgpu Ring Timeout → Kernel Panic

## System

Khazad-dum: Intel Arc Pro 130T (iGPU, 00:02.0, i915) + AMD RX 480
(dGPU, 01:00.0, amdgpu, card1/renderD128). 96GB RAM. Kernel 7.0.0-31-generic.
GRUB cmdline had `intel_iommu=on,sm_off iommu=pt`.

## Failure Mode (distinct from all previously documented crashes)

This is NOT a Vulkan contention crash, NOT a warm-boot VRAM bug, NOT a
"device lost from bus" D-state crash, and NOT a hard lockup. It is a
**DMA address translation fault** that cascades into a kernel panic via
hung_task.

### Chain of events (from journalctl --boot=-1)

1. Boot normal. amdgpu initializes RX480 correctly (8GB VRAM, Polaris10).
2. LM Studio container (lms-amd-rx480) starts, loads a model, begins
   inference. VRAM fills with ~4GB+ of mapped DMA memory.
3. The kernel IOVA allocator (working top-down) assigns IOVAs near the
   40-bit limit: `0x14104202000` and `0x14904202000` (1.28TB, 41 bits).
4. The Intel IOMMU rejects these DMAs:

   ```
   DMAR: [DMA Read NO_PASID] Request device [01:00.0] fault addr 0x14104202000 [fault reason 0x04] Access beyond MGAW
   DMAR: [DMA Read NO_PASID] Request device [01:00.0] fault addr 0x14904202000 [fault reason 0x04] Access beyond MGAW
   ```

5. The GPU never receives the DMA data. amdgpu ring `comp_1.2.0` times out:
   `amdgpu: ring comp_1.2.0 timeout, signaled seq=496, emitted seq=499`.
6. amdgpu attempts GPU reset, fails to suspend the process (GPU is hung).
7. GPU is zombie: sysfs still returns values for ~42s, then becomes
   unreadable. The userspace watchdog (v2) detects the stall at 45s and
   tries to kill processes + gpu-recovery.sh, but it's too late.
8. `hung_task_panic=1` + `hung_task_timeout_secs=60` → kernel panic →
   auto-reboot (the sysctl layer from
   `kernel-softdog-panic-autoreboot.md` ensures the system reboots
   instead of hanging forever).

### Root cause analysis

- The RX480 (Polaris) has a **40-bit DMA mask** (`dma_mask_bits=40` in
  sysfs, max 2^40 = 1TB = 0x10000000000).
- The Intel IOMMU reports `DMAR: Host address width 42` (HAW = 42 bits),
  but the **MGAW** (Maximum Guest Address Width) is effectively 39-40
  bits — the IOMMU will not translate IOVAs beyond its MGAW.
- The kernel IOVA allocator works **top-down**: it assigns addresses
  starting from the highest available. With `iommu=pt` (passthrough),
  IOVA = PA (physical address). When enough DMA memory is mapped
  (~4GB+), the allocator assigns IOVAs at 0x14104202000 (41 bits),
  exceeding the MGAW.
- The IOMMU blocks the DMA → GPU ring timeout → cascade to panic.

This is a **known issue** confirmed by Robin Murphy (kernel IOMMU
developer) on the dri-devel mailing list: amdgpu + GPUs with 40-bit DMA
mask + Intel IOMMU = DMAR faults when the IOVA allocator hits the MGAW
ceiling.

### Key diagnostic: how to distinguish from other crashes

```
# Check for DMAR faults in the previous boot
journalctl --boot=-1 --no-pager | grep -iE "DMAR|Access beyond|MGAW|fault addr"

# Check the GPU's DMA mask
cat /sys/bus/pci/devices/0000:01:00.0/dma_mask_bits  # 40 = vulnerable

# Check IOMMU Host Address Width
journalctl -b 0 -k | grep "Host address width"  # 42 = HAW, but MGAW may be less

# Check if IOMMU is enabled
grep -oE "intel_iommu=[^ ]*|iommu=[^ ]*" /proc/cmdline
```

If you see `DMAR: ... Access beyond MGAW` + `amdgpu: ring ... timeout`
in the same boot, this is the DMAR/MGAW bug, NOT a Vulkan crash or
warm-boot issue.

## Fix: Disable Intel IOMMU

Since this system does NOT use VFIO passthrough (no VMs, no vfio-pci
bound devices), the IOMMU is not needed. Disabling it lets the RX480 do
DMA directly without IOMMU translation, eliminating the MGAW fault.

```bash
# Change GRUB cmdline
sudo sed -i 's/intel_iommu=on,sm_off iommu=pt/intel_iommu=off iommu=off/g' /etc/default/grub
sudo update-grub
sudo reboot
```

### Verification after reboot

```bash
# IOMMU should be disabled
journalctl -b 0 -k | grep -i "DMAR\|IOMMU"
# Should show "IOMMU disabled" or nothing about DMAR (no "DMAR: IOMMU enabled")

# RX480 should initialize cleanly
journalctl -b 0 -k | grep amdgpu | grep -i "error\|timeout\|fail"
# Should be empty

# Container should be healthy
docker inspect lms-amd-rx480 --format '{{.State.Health.Status}}'
```

### When NOT to use this fix

If the system uses VFIO passthrough (PCIe GPU passthrough to VMs),
disabling IOMMU breaks that. In that case, alternative workarounds:
- `iommu.forcedac=1` — forces the IOVA allocator to avoid addresses
  above the DAC limit (less aggressive, may not fully fix the issue).
- Limit DMA allocation with `swiotlb=force` or reduced `vm.zone_movable`
  (not recommended for production).

## Watchdog v3: Stuck-at-Same-Value Detection

### Bug in v2 (already fixed on disk, but documented here)

The v2 watchdog that ran from 05:32:37 had a bash syntax error on line 137:
`busy` contained `0\n0` (multi-line value from sysfs) that broke `[[ ... ]]`
arithmetic comparison. The watchdog was blind for 2 minutes (05:32:37 -
05:34:50), spewing errors every 3s without monitoring. The on-disk fix
(modified at 05:34:47) added `tr -d '[:space:]'` + `head -1` to
`read_sysfs`, which resolved the multi-line issue. This hwmon/sysfs
multi-line pitfall is also documented in
`kernel-softdog-panic-autoreboot.md`.

### v3 improvement: stuck-at-same-value detection

The v2 watchdog only detected stall when `gpu_busy_percent` was
**inaccessible** (busy = -1, sysfs file unreadable). But in the DMAR
crash, the GPU was hung for ~42s while sysfs **still returned a value**
(0 or a fixed number). The watchdog didn't fire until sysfs became
unreachable — too late to prevent the cascade.

v3 adds a second stall condition: if `gpu_busy_percent` stays at the
**exact same value** for `STALL_SECONDS` (45s), the GPU is declared
zombie even though sysfs responds. This catches the "hung but
sysfs-responds" window.

```bash
# v3 main loop (simplified):
busy=$(read_busy)

# Case 1: sysfs inaccessible (existing v2 logic)
if [[ "$busy" -eq -1 ]]; then
    stall_secs=$((stall_secs + POLL_INTERVAL))
    # ... alert if stall_secs >= STALL_SECONDS
fi

# Case 2: sysfs responds but value is STUCK (new in v3)
if [[ "$busy" -eq "$last_busy" ]]; then
    stall_secs=$((stall_secs + POLL_INTERVAL))
    # ... alert if stall_secs >= STALL_SECONDS
else
    stall_secs=0  # value changed, GPU is alive
fi

last_busy=$busy
```

Also improved `read_sysfs` to use `printf '%s' "$(cat ...)"` instead of
`cat ... | head -1` for more robust whitespace/newline elimination.

The v3 script was written to `/tmp/gpu-watchdog-v3.sh` and is ready to
install (requires sudo, which the agent cannot do — see sudo pitfall
below).

## Sudo Pitfall (recurring)

The Hermes terminal tool blocks `echo password | sudo -S` as brute-force
protection. The `patch` tool refuses writes to `/etc/default/grub` and
other sensitive system paths. To apply system changes:

1. Write scripts to `/tmp/` (user-writable).
2. Use `pty=true` on terminal calls for interactive sudo, OR instruct
  the user to run the commands manually.
3. Do NOT attempt `sudo -S` via stdin — it will be blocked.

This pitfall is also documented in
`amdgpu-watchdog-khazad-dum-high-busy.md` and
`kernel-softdog-panic-autoreboot.md`.