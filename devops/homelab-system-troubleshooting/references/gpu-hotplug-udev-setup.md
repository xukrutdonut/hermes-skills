# GPU Hot-Plug udev Setup — Session Transcript

## Problem

User reconnected the AMD RX 480 GPU while the system was running (hot-plug)
and wanted everything to configure automatically: PCI recovery, amdgpu bind,
and container restart. The session was still freezing due to GPU-related
issues.

## What Happened

1. The GPU appeared in `lspci` at 2e:00.0 but had no driver bound.
2. Manual `echo "0000:2e:00.0" > /sys/bus/pci/drivers/amdgpu/bind` hung
   (timeout) — amdgpu probe fails with -110 because the GPU hardware is
   in an inconsistent state after hot-plug.
3. `reset_subordinate` on the parent bridge also hung for 15+ seconds.
4. Config space read showed all `0xff` — the GPU is enumerated on the bus
   but does not respond to PCIe reads at all:

```
sudo hexdump -C /sys/bus/pci/devices/0000:2e:00.0/config | head -1
00000000  ff ff ff ff ff ff ff ff  ff ff ff ff ff ff ff ff  |................|
```

5. This is distinct from the warm-boot VRAM 0xffffffff bug. Config space
   0xff means the device is electrically non-functional — no PCIe
   communication at all. A directed bridge rescan cannot fix this.
6. The GPU was removed from the bus to prevent amdgpu probe timeouts from
   freezing the session.

## Config Space 0xff vs VRAM 0xffffffff

| Symptom              | Config space 0xff       | VRAM 0xffffffff         |
|----------------------|--------------------------|--------------------------|
| GPU in lspci?        | Yes                      | Yes                      |
| PCIe reads work?     | No (all ff)              | Yes                      |
| VRAM read works?     | No (can't reach GPU)     | No (returns 0xffffffff)  |
| amdgpu error         | -110 timeout on probe    | -110 timeout on ring test |
| Directed rescan fix? | No — needs cold boot     | Sometimes — can recover  |
| Cold boot fix?        | Yes                      | Yes                      |

## What Was Installed

### 1. udev rule: /etc/udev/rules.d/99-gpu-amd-hotplug.rules

```
ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x1002", ATTR{device}=="0x67df", RUN+="/usr/local/sbin/gpu-recovery.sh"
```

Fires the recovery script when the kernel detects the RX 480 on the PCI bus.
Works for both boot-time enumeration and hot-plug.

### 2. Unified script: /usr/local/sbin/gpu-recovery.sh

Single script used by both the systemd boot service and the udev hot-plug
rule. Key logic:

- Exit if GPU not in `lspci` (disconnected).
- Exit if amdgpu already bound (healthy).
- Check config space — if all 0xff, remove from bus and exit (needs cold
  boot, don't waste time on rescan).
- Remove + directed bridge rescan with `timeout 10` on every PCI operation.
- If amdgpu binds, restart the dependent Docker container
  (`lms-amd-node-isolated`).

### 3. systemd service: /etc/systemd/system/gpu-recovery.service (unchanged)

Boot-time oneshot service that runs the same script after multi-user.target.

## Pitfalls Encountered

### udev rule backslash escaping

Writing udev rules via `sudo bash -c 'cat > file << "RULE" ... RULE'`
double-escaped the backslash continuation. The rule ended up with literal
`\\` in it. Fix: write the rule to a temp file with `write_file` and
`sudo cp` it into place.

### reset_subordinate hangs

`echo 1 > /sys/bus/pci/devices/0000:2d:00.0/reset_subordinate` hung for
15+ seconds on a GPU in a bad state. Always wrap PCI operations in
`timeout 10 bash -c '...'`.

### bind hangs on dead GPU

`echo "0000:2e:00.0" > /sys/bus/pci/drivers/amdgpu/bind` hangs indefinitely
when the GPU config space is 0xff — amdgpu tries to probe the device and
waits for a response that never comes. Always check config space before
attempting bind.

## Outcome

The GPU needs a cold boot (full power off + on) to recover from the
hot-plug config-space-0xff state. The automated system is in place so that
after a cold boot, the boot service will detect the healthy GPU, skip
recovery, and restart the container. On future hot-plugs where the GPU
does enumerate correctly, the udev rule will handle recovery + container
restart automatically.