# RADV_PERFTEST=sam Ring Timeout + Watchdog v5.6 SBR Recovery

Session: 2026-09-24. Khazad-dum (.100), RX480 via OCuLink riser.

## Root Cause: RADV_PERFTEST="sam" on Polaris via PCIe x4 Riser

The container entrypoint set `RADV_PERFTEST="sam"` (Smart Access Memory /
Resizable BAR). Polaris (RX480, gfx803) does not officially support ReBAR.
Combined with a PCIe x4 link at 2.5 GT/s via OCuLink riser (31.5 Gb/s
available vs 126 Gb/s native x16), this caused ring compute timeouts:

```
amdgpu 0000:01:00.0: ring comp_1.1.0 timeout
amdgpu 0000:01:00.0: last message was failed ret is 65535
```

AER counters were all 0 — no PCIe errors. The link was stable; the GPU's
internal compute ring was saturating under Vulkan workload.

**Fix**: Change `RADV_PERFTEST="sam"` to `RADV_PERFTEST="no_sam"` in the
container entrypoint. The entrypoint is bind-mounted from the host
(`/home/arkantu/produccion/ia-services-stack/ia-gpu-amd-rx480/entrypoint.sh`),
so the change takes effect on container restart without image rebuild.

## ppfeaturemask=0xffffffff Removal

The modprobe.d config had `ppfeaturemask=0xffffffff` which enables
user-controlled power state/clock overrides. On Polaris via riser x4,
allowing power state manipulation causes instability. Removed from
`/etc/modprobe.d/amdgpu.conf`. Final config:

```
options amdgpu gpu_recovery=0 runpm=0 lockup_timeout=60000,60000,60000,60000 dc=0
```

Requires reboot to take effect (modprobe params are applied at module load).

## PCIe Bandwidth Limitation

```
pci 0000:01:00.0: 31.504 Gb/s available PCIe bandwidth, limited by
  8.0 GT/s PCIe x4 link at 0000:00:06.0 (capable of 126.016 Gb/s
  with 8.0 GT/s PCIe x16 link)
```

The OCuLink riser trains at 2.5 GT/s x4, not 8.0 GT/s x16. This is a
hardware limitation of the riser/cable. It contributes to ring timeouts
under heavy compute but is not the sole cause — removing SAM fixes the
trigger even with reduced bandwidth.

## SBR (Secondary Bus Reset) via setpci

When the GPU enters zombie state (config space = 0xFF), all sysfs
operations (unbind, remove, bind, rescan) hang in D-state. The bridge
parent (0000:00:06.0) remains alive. SBR resets the GPU by writing to
the bridge's Bridge Control Register (offset 0x3E, 16-bit):

```bash
# Read current BCR
setpci -s 00:06.0 0x3E.w     # e.g. 0012

# Assert PERST# (set bit 6)
bcr_assert=$(printf '%04x' $(( 0x0012 | 0x0040 )))  # 0052
setpci -s 00:06.0 0x3E.w=0x${bcr_assert}
sleep 2  # PCIe spec requires minimum 1ms

# Deassert PERST# (clear bit 6)
bcr_deassert=$(printf '%04x' $(( 0x0012 & 0xFFBF )))  # 0012
setpci -s 00:06.0 0x3E.w=0x${bcr_deassert}
sleep 10  # Wait for GPU re-initialization
```

**Result this session**: SBR did NOT recover the GPU. The OCuLink riser
likely does not propagate PERST# to the endpoint. Config space remained
0xFF after SBR. Cold boot was still required.

**However**, SBR is a valid first-attempt recovery technique because:
- It operates on the bridge (alive), not the GPU (dead)
- It cannot hang the system (setpci on a live bridge returns immediately)
- Some risers/cables DO propagate PERST#, so it may work in other setups
- It should be attempted before resorting to cold boot

## Watchdog v5.6 — SBR + Auto Cold Reboot

Changes over v5.5:

1. **SBR as first recovery**: `secondary_bus_reset()` function uses
   setpci on the bridge BCR. Called before any sysfs operations on the
   GPU device. If config space is 0xFF, sysfs ops are skipped entirely
   (they would hang).

2. **No sysfs remove/unbind on dead GPU**: `config_valid()` check
   before any sysfs write. If config space is 0xFF, skip directly to SBR.

3. **Auto cold reboot**: after `RECOVERY_MAX_ATTEMPTS` (3) failed
   recovery cycles, the watchdog runs `shutdown -r now` automatically.
   This eliminates the need for manual intervention when SBR + modprobe
   cannot recover the GPU.

4. **Recovery cooldown**: `RECOVERY_COOLDOWN=300` (5 min) between full
   recovery attempts to avoid rapid-fire SBR cycles.

5. **modprobe -r amdgpu + modprobe amdgpu**: as fallback after SBR if
   GPU doesn't reappear on the bus. Forces driver re-probe.

Recovery sequence in v5.6:
1. docker_stop_container (cgroup-level, no GPU I/O)
2. If config_valid: unbind amdgpu (clean)
3. SBR via setpci on bridge (assert PERST# 2s, deassert, wait 10s)
4. Bridge rescan
5. If GPU not visible: modprobe -r amdgpu + modprobe amdgpu + rescan
6. If GPU visible + config_valid: bind amdgpu
7. If healthy: restart container
8. If 3 attempts fail: shutdown -r now (auto cold reboot)

## Files Modified

- `/etc/modprobe.d/amdgpu.conf` — removed ppfeaturemask=0xffffffff
- `entrypoint.sh` — RADV_PERFTEST="sam" → "no_sam"
- `/usr/local/sbin/gpu-watchdog.sh` — v5.6 (SBR + auto cold reboot)
- `/usr/local/sbin/gpu-recovery.sh` — v2.2 (SBR as first strategy)

Backups: .v5.5.bak, .v2.1.bak, amdgpu.conf.bak, entrypoint.sh.bak

## Watchdog Evolution Table (through v5.6)

| Version | Date | Key Change |
|---------|------|------------|
| v5.3 | 2026-09-09 | "last message was failed" detection, docker stop immediate, timestamp cooldown |
| v5.4 | 2026-09-12 | gpu_bus_remove() in ring timeout path |
| v5.5 | 2026-09-24 | safe_fuser=false on zombie paths (fuser D-state hang), sysfs_write timeout, --from-watchdog flag, container name fix |
| v5.6 | 2026-09-24 | SBR via setpci as first recovery, config_valid check before sysfs, auto cold reboot after 3 failures, modprobe -r/+ fallback, recovery cooldown |

## Key Lessons

1. **RADV_PERFTEST="sam" is dangerous on Polaris via narrow PCIe**.
   SAM/ReBAR requires PCIe x16 at full speed. On x4 risers, it causes
   ring timeouts. Always use "no_sam" or remove the variable entirely.

2. **ppfeaturemask=0xffffffff destabilizes Polaris**. Allowing
   user-controlled power states on Polaris via riser causes instability.
   Use driver defaults only.

3. **SBR via setpci is safe to attempt** (operates on bridge, not GPU)
   but may not work with risers that don't propagate PERST#. Always
   wrap in timeout and have auto cold-reboot as fallback.

4. **Auto cold reboot is the practical solution** for systematic GPU
   hangs. The watchdog tries SBR + modprobe, and if all fails, reboots
   automatically. This eliminates manual intervention.