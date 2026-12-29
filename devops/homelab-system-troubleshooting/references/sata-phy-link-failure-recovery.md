# SATA drive drops off the bus (PHY/link failure) — recovery ladder

Symptom, seen on an RPi5 + Penta SATA HAT (ahci/JMicron behind the BCM2712 PCIe):

- kernel: `SError { BadCRC Dispar Handshk PHYInt CommWake 10B8B LinkSeq }`
  (sometimes with `link is slow to respond`, `COMWAKE`, `link reset failed`)
- then `ataN: softreset failed (1st FIS failed)` / `reset failed, giving up`
- the drive vanishes from `lsblk`, or stays listed with the correct size while
  every read returns `blk_update_request: I/O error ... hostbyte=0x04`
  (`DID_ERROR`), and the filesystem goes read-only after `Aborting journal`.
- `dd` against the device yields 0 bytes; `e2fsck` dies with
  `Unable to re-open ... I/O error`.

Read the error class before acting: `BadCRC` / `Dispar` / `PHYInt` is the SATA
**PHY and link layer** — cabling, connector, or power. It is NOT a filesystem,
fstab, mount, or service-config problem, so nothing above the block layer will
fix it.

## Recovery ladder — cheapest first, verify after each step

1. **SCSI host rescan** — `echo "- - -" > /sys/class/scsi_host/hostN/scan`
   (loop over `/sys/class/scsi_host/host*`; note host/ata numbering shifts after
   a controller re-registration, so never hardcode `ata1`).
2. **AHCI unbind/bind** —
   `echo <pci> > /sys/bus/pci/drivers/ahci/unbind` then `... /bind`
3. **PCI remove + rescan** —
   `echo 1 > /sys/bus/pci/devices/<pci>/remove; sleep 3; echo 1 > /sys/bus/pci/rescan`
4. **PCI function-level reset** — `echo 1 > /sys/bus/pci/devices/<pci>/reset`
   (only if the `reset` attribute exists) then rescan the hosts.
5. **Reboot the host** — the only step that re-initialises the entire PCIe root
   complex + HAT and re-trains the PHY from scratch.

Observed behaviour: steps 1–4 re-attach the drive *sometimes* — worth doing
because it costs nothing and your real goal is a window to read the data — but
when the link died with PHY errors it drops again within minutes under real I/O
(a multi-minute `e2fsck` is enough to kill it), after which it refuses to link at
all. **Treat rescan/FLR as a data-grab window, not as a repair. A soft reboot is
not the durable fix either (next subsection).**

### A warm reboot can take the WHOLE HAT down, healthy disks included

On the BCM2712 Pi5 the `reboot` meant to re-train the PHY can come back with the
PCIe link to the HAT never trained. Signature at boot:

```
brcm-pcie 1000110000.pcie: link down
```

`lsblk` then shows only `mmcblk0` — **every** disk of that HAT is gone, not just
the one that dropped. Rebinding the platform driver is not a workaround:

```bash
# both writes fail with "echo: I/O error" because there is nothing on the link
sudo sh -c 'echo 1000110000.pcie > /sys/bus/platform/drivers/brcm-pcie/unbind'
sudo sh -c 'echo 1000110000.pcie > /sys/bus/platform/drivers/brcm-pcie/bind'
```

Only a physical power cycle (and often a HAT/cable reseat) re-establishes it.
The real danger is collateral damage: rebooting to recover one offline disk of a
multi-disk HAT also removes the healthy ones — a gluster brick, a docker
`data-root`, a live dataset — and the node stays crippled until someone walks to
it.

Rule: **when only one disk of a multi-disk HAT has dropped, do not `reboot` as a
first move** — schedule a physical power cycle and say so before touching it.
Verify a reboot actually worked with `lsblk -o NAME,SIZE,TRAN | grep -c '^sd'`
(`0` = the HAT did not link at all, not "the disks are fine").

Success signal after the reboot: `dmesg | grep -i "SATA link up"` shows a real
negotiated speed, `EXT4-fs ... mounted filesystem ... r/w` with no errors (the
journal replay is enough — no manual fsck needed), and the mount is back.

### When the whole controller is already gone, the reboot IS the recovery

The "do not reboot" rule above protects healthy siblings that a bad warm boot could take
down. Check which case you are in before applying it:

- **One disk missing, siblings `Online`** -> schedule the power cycle, do not reboot.
- **`ls /dev/sd*` empty AND `AHCI controller unavailable!` repeating** -> every disk of the
  HAT is already off the bus, so there is nothing left to protect: remove+rescan the PCI
  device to get a read window, then reboot. That reboot came back with
  `md0 : active raid0 sda[0] sdb[1]` mounted rw and 1.5 TB intact (journal replay only) —
  because `/etc/mdadm/mdadm.conf` keys the `ARRAY` by UUID, the members reassemble even
  though they re-enumerate as `sdc/sdd`. Never `mdadm --create` over a broken array whose
  members still carry superblocks.

Sequence, the zombies that block `mdadm --stop`, and the client-side cleanup:
`references/sata-disk-drops-off-bus.md` -> "Controller-level drop".

## Harden so the next drop is less likely / less damaging

- **Do not accept "NCQ off" as a fix without measuring both halves.** The
  classic mitigation is `/etc/udev/rules.d/90-sata-hdd-ncq.rules` keyed on all
  SSDs (an `ATTR{rotational}=="1"` key silently excludes them, and on these
  HATs it is the SSD that dies):

  ```
  ACTION=="add|change", KERNEL=="sd[a-z]", ATTR{device/queue_depth}="1"
  ```

  then `udevadm control --reload; udevadm trigger --subsystem-match=block`.

  What it costs, measured on a Pi5 + JMicron JMB585 HAT (two P3-1TB SATA SSDs):

  | test (fio, direct, 15 s) | queue_depth=1 (NCQ off) | queue_depth=32 (NCQ on) |
  |---|---|---|
  | 4K random read QD32 | 4.3 k IOPS / 17 MiB/s | 27.4 k IOPS / 107 MiB/s |
  | 1M sequential read | 342 MiB/s | 352 MiB/s |
  | 1M sequential write | 400 MiB/s | 400 MiB/s |

  **6x the random IOPS, zero cost in sequential** — and NCQ only matters when
  there is a queue, which is exactly rocksdb/annonars, gluster metadata and
  docker. Meanwhile the disks kept dropping off the bus *with NCQ already off*,
  so the mitigation was buying nothing. Rule: measure the drop rate with and
  without it before keeping a 6x performance tax; if drops happen either way,
  put NCQ back (or leave it at 32) and chase power/cabling.

  Reproduce the A/B in-place, no reboot: `echo 32 >
  /sys/block/sdX/device/queue_depth`, run fio, then restore `1`. fio needs
  root (raw device + root-owned mountpoint), and `--direct=1` on the raw disk.
- **Know the controller's ceiling before blaming a disk.** `lspci -vv -s
  <sata-bridge>` here reports a JMB585 behind **PCIe Gen2 x1** (5 GT/s, one
  lane ≈ 500 MB/s) shared by *both* SSDs: individual sequential reads land at
  ~345 MB/s and writes ~400 MB/s, so two busy disks split that budget. A read
  number below the write number is that shared link, not a dying drive.
  Check `link_power_management_policy` too — `max_performance` on every
  `/sys/class/scsi_host/host*` rules LPM out as the suspect.
- Make the fstab entries `nofail` so a missing disk cannot block boot while the
  hardware is being sorted out.
- When writing that rule file over SSH, do not let the local shell eat the quotes
  — write it locally and `scp` it, then verify with
  `grep -c '\\' /etc/udev/rules.d/90-sata-hdd-ncq.rules` (must be 0).

## After the disk is back, re-check every layer above it

- GlusterFS: brick `Online: Y`, all `Connected`, and
  `gluster volume heal <vol> info` reporting **0 entries**. A replica 2 + arbiter
  volume keeps serving through a single brick loss, so check explicitly — the
  volume being usable does not mean it healed.
- Docker: `data-root` on that disk back and containers up; services frozen at 0/N
  will NOT self-recover (see the swarm-repair skill).
- Apps holding SQLite/POSIX-locked files across the outage may have corruption
  even after the disk returns — verify the data, not just the mount.

## Root cause to chase physically

PHY-level errors on a HAT-fed drive almost always mean a marginal SATA
cable/connector or a sagging shared power rail (drives and other loads fed from
the same PSU/Molex). Software buys time and protects the data; the actual fix is
reseating the cable and checking the power feed.
