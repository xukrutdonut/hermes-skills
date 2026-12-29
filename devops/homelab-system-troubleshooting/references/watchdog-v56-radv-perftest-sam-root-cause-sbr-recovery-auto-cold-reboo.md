# Watchdog v5.6 — RADV_PERFTEST=sam Root Cause + SBR Recovery + Auto Cold-Reboot

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


A sixth RX480 freeze pattern (2026-09-24): the GPU enters zombie state
after ~15 min of Vulkan inference, config space corrupts to 0xFF, and
all sysfs PCI operations (unbind, bind, remove, bridge rescan) hang in
D-state (timeout exit 124). The watchdog v5.5 correctly avoided the
fuser hang but could not recover the GPU — every recovery path timed out.

### Root cause: RADV_PERFTEST="sam" on Polaris via PCIe x4 riser

The container entrypoint exported `RADV_PERFTEST="sam"` (Smart Access
Memory / Resizable BAR). SAM/ReBAR is NOT supported on Polaris (RX480),
and when combined with a PCIe x4 riser at 2.5 GT/s (31.5 Gb/s vs the
126 Gb/s the GPU was designed for), the compute ring saturates and
times out internally (`comp_1.1.0 timeout`, "last message was failed
ret is 65535"). AER counters were all 0 — no PCIe errors, the link
doesn't drop, the GPU hangs internally from the SAM memory mapping
over a constrained PCIe link.

**Fix**: change `RADV_PERFTEST="sam"` to `RADV_PERFTEST="no_sam"` in
the container entrypoint. If the entrypoint is bind-mounted from the
host, the change takes effect on container restart without rebuilding
the image.

### Contributing factor: ppfeaturemask=0xffffffff

`amdgpu.ppfeaturemask=0xffffffff` in modprobe.d unlocks all power
state overrides. On Polaris via a riser, this allows the driver to
switch power states that the riser's power delivery cannot sustain
stably, contributing to ring timeouts. Remove it — let the driver
use conservative defaults.

### Contributing factor: modprobe.d conflict (two files, contradictory gpu_recovery)

Two files in `/etc/modprobe.d/` set `amdgpu.gpu_recovery` to
contradictory values (one =0, one =1). The kernel loads the last file
processed alphabetically, so the effective value depends on filename
ordering — non-deterministic across distros. When `gpu_recovery=1` is
active on Polaris, the driver attempts a GPU reset that causes a NULL
pointer dereference panic (`general protection fault in string+0x4f`).
When `gpu_recovery=0`, the GPU enters zombie without a panic but cannot
be recovered. Ensure ONLY ONE file sets `amdgpu.gpu_recovery` and that
it is `0`.

### Fix: SBR (Secondary Bus Reset) via setpci as recovery strategy

Watchdog v5.6 adds SBR as the FIRST recovery strategy before sysfs
remove. When the GPU's config space is 0xFF, all sysfs operations on
the GPU device hang. But the parent bridge (e.g. 0000:00:06.0) is
still alive. SBR writes to the bridge's Bridge Control Register
(offset 0x3E, bit 6 = Secondary Bus Reset) via `setpci`, which
asserts PERST# on the secondary bus and physically resets the GPU.

```bash
BRIDGE="0000:00:06.0"
ORIG=$(setpci -s $BRIDGE 0x3E.w)
timeout 5 setpci -s $BRIDGE 0x3E.w=0052  # assert PERST#
sleep 2
timeout 5 setpci -s $BRIDGE 0x3E.w=$ORIG  # deassert
sleep 3
timeout 5 bash -c 'echo 1 > /sys/bus/pci/rescan'
timeout 10 bash -c 'echo 0000:01:00.0 > /sys/bus/pci/drivers/amdgpu/bind'
```

**CAVEAT**: SBR via setpci may NOT work through OCuLink/M.2 risers
that don't propagate PERST# to the endpoint. In that case the GPU
remains in hard-lock and cold-reboot is the only option. The watchdog
handles this by falling through to auto cold-reboot after 3 failed
SBR + modprobe cycles.

### Fix: auto cold-reboot as last resort

When SBR fails 3 times, the watchdog runs `systemctl reboot` (or
`echo b > /proc/sysrq-trigger` as fallback). This is the ultimate
safety net — the user no longer needs to manually cold-reboot. The
watchdog logs the decision and recovery attempts before rebooting.

### Diagnostic: PCIe link speed and width

Always check the PCIe link speed/width when diagnosing GPU instability
on a riser-connected GPU:

```bash
cat /sys/bus/pci/devices/0000:01:00.0/current_link_speed
cat /sys/bus/pci/devices/0000:01:00.0/current_link_width
lspci -s 01:00.0 -vvv | grep -iE 'LnkSta|LnkCap'
```

If `LnkSta` shows x4 at 2.5 GT/s but `LnkCap` shows x16 at 8.0 GT/s,
the GPU is running at 1/16th of its designed bandwidth. This is not
an error condition (AER counters will be 0) but it constrains the GPU
under load and makes features like SAM/ReBAR dangerous.

See `references/amdgpu-radv-sam-watchdog-v56-sbr.md` for the full
diagnostic chain, modprobe.d conflict analysis, SBR technique details,
and auto cold-reboot implementation. Script:
`scripts/gpu-watchdog-v56.sh` contains the key SBR function and
watchdog loop structure.

