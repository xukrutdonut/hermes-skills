# amdgpu GRUB Cmdline Overriding modprobe.d — Root Cause of Repeated Kernel Panics

## Date

2026-09-23 (session 3, after 4 crashes in one day).

## Problem

A GPU stability plan was implemented in a prior session:
- `/etc/modprobe.d/amdgpu.conf` set `gpu_recovery=0` (correct for
  Polaris — no hardware reset support)
- `/etc/modprobe.d/amdgpu.conf` set `lockup_timeout=60000` (60s tolerance)
- Watchdog v5.4 deployed to detect and kill GPU hangs

Despite this, 4 kernel panics occurred the same day (21:13, 21:14,
22:17, 22:22), all with the same crash chain:
llama-server → ring timeout → amdgpu gpu_recovery → "device lost from
bus!" ret=-19 → NULL pointer dereference in `amdgpu_device_gpu_recover`
at address 0x2 → kernel panic → system reboot.

## Root Cause

**Kernel command-line parameters (from GRUB) take PRECEDENCE over
modprobe.d options.** The GRUB cmdline contained:

```
GRUB_CMDLINE_LINUX_DEFAULT="quiet splash pcie_aspm=off intel_iommu=off iommu=off amdgpu.gpu_recovery=1 amdgpu.lockup_timeout=10000,10000,10000,10000 amdgpu.runpm=0 amdgpu.vm_fault_stop=0"
```

The `amdgpu.gpu_recovery=1` in GRUB silently overrode the
`gpu_recovery=0` in modprobe.d. The modprobe.d file was correct and
included in the initramfs, but the kernel cmdline won.

Confirmed by checking live kernel values:
```
/sys/module/amdgpu/parameters/gpu_recovery = 1   # WRONG — GRUB overriding
/sys/module/amdgpu/parameters/lockup_timeout = 10000  # WRONG — GRUB overriding
```

These values should have been 0 and 60000 respectively (from
modprobe.d), but GRUB's cmdline took precedence.

## Why gpu_recovery=1 Causes Kernel Panics on Polaris

Polaris (RX 470/480/570/580) does not support reliable hardware reset
under Linux. When gpu_recovery=1 is active and a ring timeout fires:

1. Kernel calls `amdgpu_device_gpu_recover()` to reset the GPU
2. The GPU has electrically disappeared from PCIe (device lost from bus)
3. The recovery code dereferences a NULL pointer at address 0x2
4. Kernel panic → system reboot

With gpu_recovery=0, the kernel aborts the timed-out job with a clean
error code. The system survives. The watchdog can then kill the
offending process and remove the GPU from the PCIe bus.

## Fixes Applied (5 changes)

### Fix 1: Remove all amdgpu params from GRUB cmdline

```bash
# Backup
sudo cp /etc/default/grub /etc/default/grub.bak.$(date +%Y%m%d%H%M%S)

# New GRUB_CMDLINE_LINUX_DEFAULT (no amdgpu params):
GRUB_CMDLINE_LINUX_DEFAULT="quiet splash pcie_aspm=off intel_iommu=off iommu=off"
```

Now modprobe.d is the single source of truth for amdgpu parameters.

### Fix 2: modprobe.d already correct (no change needed)

`/etc/modprobe.d/amdgpu.conf`:
```
options amdgpu gpu_recovery=0
options amdgpu lockup_timeout=60000
options amdgpu runpm=0
options amdgpu vm_fault_stop=0
options amdgpu ppfeaturemask=0xffffffff
```

### Fix 3: Correct watchdog container name

The watchdog script `/usr/local/sbin/gpu-watchdog.sh` had:
```bash
CONTAINER="lms-amd-rx480"   # WRONG — old container name
```

The actual running container (from ia-services-stack) is:
```bash
CONTAINER="ia-gpu-amd-rx480"   # CORRECT
```

With the wrong name, `docker stop` silently failed — the watchdog
could never stop the container during a GPU hang.

### Fix 4: Disable hardlockup_panic and softlockup_panic

`/etc/sysctl.d/99-gpu-hardlockup.conf`:
```
kernel.hardlockup_panic = 0
kernel.softlockup_panic = 0
kernel.panic = 10
kernel.panic_on_oops = 0
```

With `hardlockup_panic=1` and `softlockup_panic=1`, any GPU hang
triggered an immediate kernel panic and reboot — before the watchdog
could act. With panic=0, the system survives the hang, the watchdog
kills the process and removes the GPU from the bus, and Intel Arc
services continue running.

**Tension**: the 3-layer freeze protection (see
`references/kernel-softdog-panic-autoreboot.md`) intentionally set
hardlockup_panic=1 to ensure the kernel reboots on hard lockups
instead of hanging indefinitely. For a system with an unstable dGPU
where the watchdog can recover, panic=0 is better — the system
survives the GPU hang. The softdog (layer 1) still ensures a reboot
if the kernel itself completely freezes.

### Fix 5: Update GRUB + initramfs

```bash
sudo update-grub
sudo update-initramfs -u -k all
```

Verify the initramfs contains the correct amdgpu.conf:
```bash
lsinitramfs /boot/initrd.img-$(uname -r) | grep modprobe.d/amdgpu
```

## Verification (post-reboot)

```bash
# 1. Check live kernel values match modprobe.d (not GRUB)
cat /sys/module/amdgpu/parameters/gpu_recovery      # should be 0
cat /sys/module/amdgpu/parameters/lockup_timeout     # should be 60000
cat /sys/module/amdgpu/parameters/runpm              # should be 0

# 2. Check sysctl panic settings
sysctl kernel.hardlockup_panic kernel.softlockup_panic  # both 0
sysctl kernel.panic kernel.panic_on_oops               # 10 and 0

# 3. Check watchdog container name
grep '^CONTAINER=' /usr/local/sbin/gpu-watchdog.sh     # ia-gpu-amd-rx480
docker ps --format '{{.Names}}' | grep rx480            # must match

# 4. Check GRUB has no amdgpu params
grep "GRUB_CMDLINE" /etc/default/grub | grep amdgpu    # should be empty
```

## Key Lesson

**Always verify the LIVE kernel value** (`/sys/module/<module>/parameters/`)
after applying module configuration changes, not just the config files.
If the live value disagrees with modprobe.d, check the kernel cmdline
in `/proc/cmdline` and `/etc/default/grub` — cmdline params override
modprobe.d silently.

## Diagnostic Commands

```bash
# Check live kernel module parameters
cat /sys/module/amdgpu/parameters/gpu_recovery
cat /sys/module/amdgpu/parameters/lockup_timeout

# Check what the kernel actually booted with
cat /proc/cmdline

# Check modprobe.d config
grep "^options" /etc/modprobe.d/amdgpu.conf

# Check GRUB config
grep "GRUB_CMDLINE" /etc/default/grub

# If /sys/module disagrees with modprobe.d, GRUB is overriding
```