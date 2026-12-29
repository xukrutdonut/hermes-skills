# SATA disk drops off the bus (PHY failures, link loss, HAT/power)

## Symptom chain

    ata1: SError: { BadCRC Dispar Handshk PHYInt CommWake 10B8B LinkSeq }
    ata1: hard resetting link / limiting SATA link speed to 3.0 Gbps
    sd 0:0:0:0: [sda] device offline error, dev sda
    EXT4-fs error: Remounting filesystem read-only
    EXT4-fs warning: journal aborted
    sd 0:0:0:0: [sda] Stopping disk
    -> block device disappears from lsblk

Later, on every recovery attempt:

    ata6: softreset failed (1st FIS failed)
    ata6: reset failed, giving up

`SError { BadCRC ... Dispar ... PHYInt ... }` is a **PHY / link-layer** failure:
cable, connector, or power. It is not a filesystem or software problem.

Stale-mount tell: `df -h /mnt/x` still returns a value (cached statfs) while any
read gives `Input/output error`. Also `AHCI controller unavailable!` with
registers reading `0xffffffff` means the controller chip itself is wedged.

## Recovery ladder (cheap -> expensive)

1. Verify the link is really dead, not just the mount:
   `timeout 30 dd if=/dev/sdb of=/dev/null bs=1M count=100`. `0 bytes copied`
   plus `hostbyte=0x04` in dmesg = dead link.
2. PCI re-enumerate the controller:
   `echo 1 > /sys/bus/pci/devices/<bdf>/remove; sleep 2; echo 1 > /sys/bus/pci/rescan`
   Recovered the disk once in this session, but it died again within ~2 minutes
   under I/O (an `e2fsck`). **Treat as temporary, not as the fix.**
3. Function-level reset (if `/sys/bus/pci/devices/<bdf>/reset` exists):
   `echo 1 > .../reset`, then rescan the SCSI hosts:
   `for h in /sys/class/scsi_host/host*; do echo "- - -" > $h/scan; done`
4. Driver rebind: `echo <bdf> > /sys/bus/pci/drivers/ahci/unbind` then `bind`.
   `Controller reset failed (0xffffffff)` = chip wedged, go to step 5.
5. **Reboot the node.** This re-initialises the PCIe root complex and, on a
   SATA HAT whose drives are fed from the board's 5V rail, power-cycles the SSD.
   This is what actually worked: after reboot the disk re-linked at 6.0 Gbps and
   ext4 mounted with only a journal replay, no errors.
   - Before rebooting, make sure the fstab entries carry `nofail`, otherwise a
     disk that does not come back can block boot.
6. If a reboot does not bring it back -> physical: reseat the SATA data cable and
   connector, and check power. A HAT fed from a shared Molex/ATX rail that sags
   under GPU load produces exactly these BadCRC/PHYInt errors. That is the real
   fix; there is no reliable software one.

Never run `e2fsck` on a device that is not linked - you get
`Input/output error while trying to re-open <mount>`.

Unmounting a dead FS: `umount -l /mnt/x` (lazy), then `umount -f` if it lingers.

## Controller-level drop: all disks on the HAT vanish at once

Different failure from the single-disk PHY case above, and a different recovery:

    ata3.00: detaching (SCSI 2:0:0:0)
    ahci 0001:01:00.0: AHCI controller unavailable!      (repeats)
    sd 3:0:0:0: [sdb] UNKNOWN(0x2003) ... Sense Key : 0xb
    -> ls /dev/sd* : no matches; lsblk shows only mmcblk0 + zram

Every member of the array disappears together, so `mdadm --detail /dev/md0` reads
`State : broken, FAILED` with the stale kernel names (`active raid0 sda[1] sdb[0]`)
and the fs that was mounted there hangs in `emergency_ro` while `df` keeps printing
cached numbers. Seen on the JMicron JMB58x (`197b:0585`, BDF `0001:01:00.0`) of Pi 5
SATA HATs, and it hit two nodes an hour apart - once one node reports it, check
`ls /dev/sd*` and `cat /proc/mdstat` on every node with that HAT before declaring
the outage over.

Order that worked:

1. `echo 1 > /sys/bus/pci/devices/<bdf>/remove; sleep 2; echo 1 > /sys/bus/pci/rescan`
   re-enumerates the controller and the disks come back under **new** names
   (`sda/sdb` -> `sdc/sdd`). Temporary: it does not restore the array and does not
   survive I/O.
2. Do not fight `mdadm --stop` / `--assemble` in place. Any zombie consumer still
   holding the dead fs makes it answer `Cannot get exclusive access to /dev/md0`, and
   `--assemble` then refuses with `Found some drive for an array that is already
   active`. `umount -l` detaches the mount but does not release the block device while
   container processes still have it as cwd - find them with
   `for p in <pid>; do cat /proc/$p/cgroup; done` (a `docker-<id>.scope` is an orphan
   of the dead dockerd and is safe to kill).
3. **Reboot.** With an `ARRAY` line keyed by UUID in `/etc/mdadm/mdadm.conf` the array
   assembles no matter what the devices are named, and fstab's fsck pass replays the
   journal: it came back as `md0 : active raid0 sda[0] sdb[1]`, mounted rw, 1.5 TB
   intact. This is recovery, not repair - never `mdadm --create` over a broken array
   whose members are still readable.

On a brick/data-root node the reboot also revives dockerd and the brick, but clients
keep stale mounts - fix them as described under Downstream consequences.

## Downstream consequences to check

- **GlusterFS**: from a node holding bricks, `gluster volume status <vol>` and
  `gluster volume heal <vol> info`. A *replica 2 + arbiter* volume stays readable
  (and writable) with one data brick lost - which is why an app on another node
  could still read the mount during the outage - but redundancy is gone. After
  the brick is back, `status` should show `Online: Y` + `Connected: Y` and heal
  info should list 0 entries.
- Clients keep a dead fuse mount (`Transport endpoint is not connected`) after the brick
  node returns, even with every brick `Online: Y`: on each client
  `umount -l <mount>; sleep 2; mount -a` (`ls <mount>/<known dir>` must work), then
  `docker service update --force` every swarm service whose bind mount lives under it -
  the container resolved the path at start and keeps the dead namespace. That is how a
  gluster-backed registry stuck on `/v2/` -> 503 `health check failed` was brought back.
- **Docker on the affected node**: if `data-root` is on the failed disk
  (`docker info | grep 'Docker Root'`), dockerd keeps listing containers from
  memory while every storage operation fails. Rebooting with the disk restored
  recovers it cleanly.
- **NCQ-off udev rule**: check it actually matches the failing device. A rule
  scoped to `ATTR{rotational}=="1"` silently excludes SSDs. Broaden to:
  `ACTION=="add|change", KERNEL=="sd[a-z]", ATTR{device/queue_depth}="1"`
  then `udevadm control --reload`. Pitfall: a heredoc inside a double-quoted
  `ssh "cat > file <<EOF ..."` writes literal backslashes before quotes into the
  file. Write the rule locally and `scp` it, then verify with
  `grep -c '\\' <file>` (expect 0).

## When there is no remote path

A node that does not answer at L2 (`ping` fails, `ip neigh show <ip>` = FAILED)
is powered off or hung at the NIC. Do not loop on software recovery attempts -
report it as requiring a physical power cycle.