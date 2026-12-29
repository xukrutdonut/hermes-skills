# External NVMe / USB-bridge boot loop

Symptom: the machine boots fine with the external disk detached, but as soon as
an M.2 NVMe in a USB3 enclosure is attached it reboots in a loop during early
boot. The NVMe is almost never the culprit — the USB-SATA/NVMe bridge (ASMedia
ASM2xx, JMicron, Realtek) fails to enumerate under UAS, stalls the kernel, and
trips the hardware watchdog.

Note: with a **USB4/Thunderbolt** enclosure, the same reboot loop can instead be
the BIOS boot order (the tunnel exposes the NVMe first and the watchdog resets)
— check boot order before blaming the bridge.

## Identify the real device path first

Never assume the connection from notes or from the disk label. Confirm what the
kernel actually bound:

    udevadm info --query=all --name=/dev/sdX | \
      grep -E 'ID_VENDOR_ID|ID_MODEL_ID|ID_USB_DRIVER|ID_TYPE|DEVPATH'
    readlink -f /sys/block/sdX/device/driver

- A real NVMe shows `/dev/nvme0n1` with driver `nvme`. An enclosure shows
  `/dev/sdX` with driver `uas` (or `usb-storage`) and `ID_USB_DRIVER=uas`.
  If `ls /dev/nvme*` is empty, the "NVMe" is behind a USB bridge — the fix
  lives in the USB stack, not in `nvme_core`.
- `ID_VENDOR_ID:ID_MODEL_ID` (e.g. `174c:2463`) is the key kernel quirks match on.

## Confirm the signature in the previous boot

The failed boot's journal is the evidence; the current boot looks healthy:

    journalctl -b -1 -p err --no-pager | tail -40

Look for, in order:

- `usb X-Y: device descriptor read/64, error -71` / `device not accepting
  address N, error -71` / `unable to enumerate USB device`
- `watchdog: watchdog0: watchdog did not stop!` — the reset that produces the loop

## Mitigation (apply, then verify)

Add the bridge quirk and disable USB autosuspend on the kernel cmdline:

    # /etc/default/grub — GRUB_CMDLINE_LINUX_DEFAULT
    usb_storage_quirks=<VID>:<PID>:u usb_core_autosuspend=-1
    sudo update-grub

`u` is the standard quirk flag for flaky USB bridges; disabling autosuspend stops
the link being suspended mid-enumeration. Verify by rebooting **with the disk
attached** and checking `journalctl -b` is free of `-71` and watchdog lines —
never declare it fixed from the cmdline alone.

## Pitfalls

- Edit system files with a timestamped backup (`cp -a` first) — the `patch` and
  `write_file` tools are scoped to the workspace and will not touch `/etc`.
- If the loop survives the quirk, suspect the enclosure's D3cold / USB4 path
  rather than the quirk string; a different cable, port, or a powered hub is a
  faster test than piling on more kernel parameters.

## USB4 box fails probe at boot → desktop stutter via `/mnt/data` automount

Symptom the user reports: "the mouse stutters since the last boot, the desktop feels overloaded"
with CPU mostly idle. Not Bluetooth, not the compositor.

1. Look at load vs CPU: `uptime` high (10-20) with `top` mostly idle and D-state tasks → I/O wait.
   `ps -eo pid,stat,comm,wchan:16 | awk '$2 ~ /D/'` shows `gjs`/`conky`/`nautilus` stuck in
   `autofs_wait`.
2. `journalctl -b | grep 'automount request'` repeats every ~30 s (the device timeout), triggered by
   `gjs` (desktop icons extension, GIO statfs on the mount point) and by `df`/`nautilus`; `nautilus`
   respawns ~15/min (hundreds since boot). That churn is the stutter.
3. Root cause in kernel log: `nvme 0000:04:00.0: Unable to change power state from D3cold to D0,
   device inaccessible` + `error -ENODEV: probe failed` → the NVMe behind the USB4/Thunderbolt tunnel
   (`boltctl list` shows the ASMedia bridge) did not probe; `/mnt/data` never mounted.

### Boot-time race: firmware tunnel vs `thunderbolt` host router reset

The real mechanism behind that `D3cold→D0` probe failure (confirmed by line order
in `journalctl -k -b 0`):

1. The **BIOS leaves the USB4 PCIe tunnel already set up** (pre-boot tunneling),
   so the PCI core enumerates the bridge chain and the NVMe endpoint
   (`02:00.0` → `03:00.0` → `04:00.0`) early during boot — before the
   `thunderbolt` module has probed.
2. The `thunderbolt` driver loads milliseconds later and **resets the host
   router** (`module_param host_reset`, default `true`), tearing down the
   firmware tunnel mid-enumeration; the log then shows
   `thunderbolt 0-1: new device found … ASMedia 246x` and
   `pcieport 0000:02:00.0: bridge configuration invalid ([bus 00-00]), reconfiguring`.
3. Meanwhile `nvme` probed `04:00.0` and got `-ENODEV` (device inaccessible); a
   failed probe is **never retried** by a plain rescan because the `pci_dev`
   still exists (`/sys/bus/pci/rescan` only discovers new devices).

How to prove it from the log of the boot that failed:

```bash
journalctl -k -b 0 -o short-iso | grep -nE 'pci 0000:0[234]:00\.0|pcieport 0000:0[234]:00\.0|nvme 0000:04|thunderbolt 0-1'
```

The order `pci 02:00.0 … 04:00.0` → `nvme … probe failed` → `thunderbolt 0-1: new
found` → `bridge configuration invalid` is the signature. If the
`thunderbolt 0-1` line appears *before* the `nvme` probe with no D3cold failure,
it was not this race.

**Hot recovery that works without rebooting** (verified): write `1` to the
`remove` attribute of the tunnel's upstream bridge, then write `1` to the `rescan`
attribute of the USB4 root port (as root):

```bash
echo 1 > /sys/bus/pci/devices/0000:02:00.0/remove
sleep 1
echo 1 > /sys/bus/pci/devices/0000:00:07.0/rescan
```

(`02:00.0` is the first PCIe device of the 246x tunnel — verify with
`lspci -tv -s <root port>` — and `00:07.0` is the USB4 root port.
After that the bridge chain is re-enumerated from scratch, `nvme0n1` appears and
the fstab automount mounts `/mnt/data`.) Removing only the endpoint `04:00.0`
is not enough when the bridge config was invalidated: the `remove` has to start
at the tunnel's upstream bridge.

**Candidate root fix — verify after reboot, do not claim as solved before:** if
the firmware pre-tunnel is healthy and only the driver reset destroys it, add to
`GRUB_CMDLINE_LINUX_DEFAULT` (backup `/etc/default/grub`, `update-grub`):

    thunderbolt.host_reset=0

`nhi.c` skips `REG_RESET_HRR` when `host_reset` is false, so the driver adopts
the firmware-configured router instead of resetting it; the early `nvme` probe
should then succeed. This parameter is global (affects the other USB4 domain,
e.g. a V100/UT4G on domain1) — check both devices after the reboot; if the
other domain regresses, remove the parameter and revert to the hot recovery.
The alternative BIOS-level fix is disabling pre-boot Thunderbolt PCIe tunneling
(`Thunderbolt Boot Support`) so the devices only appear after the driver
creates the tunnel.

### Other diagnosis rules

- Check `power_state` and `current_link_speed`: `cat /sys/bus/pci/devices/0000:04:00.0/power_state`.
  `remove` + `rescan` of the endpoint only re-probes successfully when the bridge is up and the endpoint
  reads **D0**; in D3cold the rescan just repeats `-ENODEV`.
- An unplug/replug that the host did not notice leaves no kernel event: compare `boltctl list`
  `connected:` timestamp with the plugin time and `journalctl -k --since` for new `nvme` lines. If the
  TB device still reports the old timestamp, the link never dropped (USB4 hotplug needs a cold power
  cycle of the box or the host, not a cable wiggle).
- `lspci` reporting `2.5 GT/s x1` on the ASM2464PD bridge is cosmetic here: a direct read of a
  file on `/mnt/data` (`iflag=direct`) measured ~2.9 GB/s, so the tunnel is fine and the x1 line is
  the non-data leg reporting. Do not chase the link width as the cause.
- Do not blame Bluetooth or DisplayLink without measure: `ps -o pcpu` on `bluetoothd` (0 %) and
  `journalctl -b -u bluetooth` with no errors rules them out in seconds.

Mitigations that need no root (user-level):
- Remove the `/mnt/data` line from `~/.config/gtk-3.0/bookmarks` (backup first). Necessary but not
  sufficient: `gjs`/ding still triggers the automount via GIO volume enumeration.
- Any conky widget that does `${fs_used /mnt/data}`/`${fs_size /mnt/data}`/`${fs_bar … /mnt/data}`
  stats the mountpoint every refresh and triggers the automount itself: wrap those lines in
  `${if_mounted /mnt/data}` … `${else}… DESMONTADO${endif}`.
- With root: `systemctl stop mnt-data.automount` stops the loop immediately (until next boot) while
  the disk stays absent; the real fix is getting the NVMe to probe (rescan in D0 or cold power cycle).

## Healthy-link verification (after a reboot with the box attached)

The inverse check — the disk enumerates (`/dev/nvmeXn1`, driver `nvme`; a
USB4-tunneled NVMe binds the nvme driver, unlike a UAS enclosure which is
`/dev/sdX` — `udevadm info --query=property | grep DEVPATH` shows the PCIe
path running through the USB4 root port and the ASMedia bridge). Then:

1. **Link**: `lspci -vv -s <nvme-endpoint> | grep LnkSta` (run with root;
   same for the sysfs reads below — dmesg may also need root here,
   kernel.dmesg_restrict) → healthy is `Speed 16GT/s, Width x4`. On the
   ASM2464PD box one of the two bridge ports may read 2.5 GT/s x1 — that
   port is not the data leg; judge by the endpoint and by throughput, not by
   every port in the chain.
2. **Stability**: AER counters must be zero — read
   `/sys/bus/pci/devices/<endpoint>/aer_dev_correctable` (`TOTAL_ERR_COR 0`)
   and `dmesg | grep -iE 'nvme|aer|reset|timeout'` clean since boot. A sticky
   `CorrErr+` bit in DevSta with zero counters is stale, not ongoing.
3. **Throughput**: write and read a large file on the MOUNTED filesystem with
   direct I/O — never a raw `/dev/nvmeXn` (see disk-health-check). A healthy
   USB4 40G box (ASM2464PD) gives ≈2.4 GB/s write, ≈3.0 GB/s read, 4K direct
   ≈0.3 GB/s. Sequential well under ~2 GB/s means link retrain, wrong port or
   cable — re-check step 1. A 2.5 GT/s x1 link state is a transient failure
   mode, not permanent: verify boot order, cold power-cycle the enclosure, and
   re-measure before blaming the kernel or the cable.
