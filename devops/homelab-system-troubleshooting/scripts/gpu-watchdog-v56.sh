#!/bin/bash
# gpu-watchdog.sh v5.6 — AMD RX480 (0000:01:00.0 / card1 / renderD128)
# Changes v5.6 (over v5.5):
#   1. SBR (Secondary Bus Reset) via setpci as FIRST recovery strategy
#   2. No fuser on zombie GPU (causes D-state hang → kernel oops)
#   3. docker_stop_container() before any sysfs access
#   4. Auto cold-reboot after 3 failed SBR+modprobe cycles
#   5. sysfs_write() with 5s timeout
#
# Full source is session-specific. Key function: do_sbr()
#
# SBR technique:
#   BRIDGE="0000:00:06.0"  # parent bridge of GPU
#   GPU="0000:01:00.0"
#   # Save original bridge control register
#   ORIG=$(setpci -s $BRIDGE 0x3E.w)
#   # Assert Secondary Bus Reset (bit 6 = 1)
#   timeout 5 setpci -s $BRIDGE 0x3E.w=0052 2>/dev/null
#   sleep 2  # hold reset
#   # Deassert reset (restore original)
#   timeout 5 setpci -s $BRIDGE 0x3E.w=$ORIG 2>/dev/null
#   sleep 3  # wait for GPU to re-enumerate
#   # Rescan to pick up the device
#   timeout 5 bash -c 'echo 1 > /sys/bus/pci/rescan' 2>/dev/null
#   # Rebind amdgpu
#   timeout 10 bash -c 'echo 0000:01:00.0 > /sys/bus/pci/drivers/amdgpu/bind' 2>/dev/null
#
# do_sbr() returns 0 if GPU comes back with readable sysfs, 1 otherwise.
#
# Watchdog loop:
#   1. Check GPU: read /sys/class/drm/card1/device/gpu_busy_percent
#      - If unreadable → GPU zombie → enter recovery
#      - If busy=0% but VRAM>500MB for 2 consecutive checks → zombie
#   2. Recovery:
#      a. docker_stop_container() (timeout 10)
#      b. do_sbr()  (setpci on bridge, not GPU)
#      c. If SBR fails: modprobe -r amdgpu && modprobe amdgpu
#      d. If still fails after 3 cycles: cold-reboot
#   3. NEVER call fuser on /dev/dri/renderD128 when GPU is zombie
#
# CAVEAT: SBR via setpci may NOT work through OCuLink/M.2 risers
# that don't propagate PERST# to the endpoint. In that case,
# the GPU remains in hard-lock and cold-reboot is the only option.
# The watchdog handles this by falling through to auto cold-reboot.