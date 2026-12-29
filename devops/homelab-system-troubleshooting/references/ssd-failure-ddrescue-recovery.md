# SSD Failure — SMART Diagnosis and ddrescue Data Recovery

## Scenario

The Swarm manager node (raspberrypi5-2-manager, 192.168.0.105) has a
P3-1TB SSD (/dev/sda) that started producing I/O errors. Docker's
data-root was symlinked to /mnt/raid-ssd-pi-manager/docker on this SSD,
so Docker could not start, which took down the entire Swarm cluster
(and Seafile with it).

The node also has a healthy HDD RAID0 (md1, /dev/sdb + /dev/sdc, 1.8TB)
mounted at /mnt/raid-hdd-pi-manager.

## SMART Diagnosis

```bash
sudo smartctl -A /dev/sda | grep -E \
  'Media|Reallocated|Uncorrect|Pending|Offline_Uncorrectable|UDMA_CRC|Power_On|Temperature'
```

Key attributes on the failing SSD:
- Reallocated_Sector_Ct = 312 (sectors physically remapped)
- Reported_Uncorrect = 39 (uncorrectable read errors)
- Reallocated_Event_Count = 39
- UDMA_CRC_Error_Count = 39 (possible bad SATA cable)
- Power_On_Hours = 8116 (~338 days)

SMART overall status may still say "PASSED" even when the drive is
failing — always check individual attributes, not just the pass/fail
summary.

## Symptom: Superblock and Partition Table Unreadable

```bash
sudo blkid /dev/sda           # empty — can't read filesystem metadata
sudo fsck.ext4 -n /dev/sda    # fails — can't find superblock
sudo parted /dev/sda print    # fails — can't read partition table
sudo dd if=/dev/sda bs=512 count=1 2>&1  # I/O error on sector 0
```

When the first sectors of the disk are damaged, the partition table
and filesystem superblock are inaccessible. The disk appears in
`/dev` and `lspci`/`lsblk` but cannot be mounted or fsck'd.

## Probing Readable Sectors

Before launching a full ddrescue, probe individual sectors to find
where data is still readable:

```bash
# Test specific offsets (1KB sectors)
sudo dd if=/dev/sda bs=1024 count=1 skip=4096   2>&1  # readable but zeros
sudo dd if=/dev/sda bs=1024 count=1 skip=8192   2>&1  # readable but zeros
sudo dd if=/dev/sda bs=1024 count=1 skip=65536  2>&1  # readable but zeros
sudo dd if=/dev/sda bs=1024 count=1 skip=1048576 2>&1 # real data!
sudo dd if=/dev/sda bs=1024 count=1 skip=102400  2>&1 # I/O error
```

This tells you:
- Which areas of the disk still have readable data.
- Whether ddrescue will make progress or die immediately (if even
  sector 0 is unreadable, ddrescue may exit with 0 bytes recovered).

## ddrescue Imaging Procedure

### 1. Install ddrescue (Debian/Ubuntu)

```bash
sudo apt-get update -qq && sudo apt-get install -y -qq gddrescue
# Binary is /usr/bin/ddrescue (package name is gddrescue, not ddrescue)
```

### 2. Launch ddrescue to a healthy disk

Image the failing SSD to a file on the healthy HDD RAID0:

```bash
sudo nohup ddrescue -n -d /dev/sda \
  /mnt/raid-hdd-pi-manager/ssd-rescue.img \
  /mnt/raid-hdd-pi-manager/ssd-rescue.maplog \
  > /mnt/raid-hdd-pi-manager/ddrescue.log 2>&1 &
```

Flags:
- `-n` — no-retry first pass (skip bad sectors quickly, get as much
  data as possible on the first pass; run a second pass without `-n`
  afterwards to retry bad areas).
- `-d` — direct disk access (bypass kernel cache, useful for failing
  drives).
- The maplog file is essential — it tracks which sectors were
  rescued, which failed, and which are untried. Never delete it; it
  allows resuming and running additional passes.

### 3. Monitor progress

```bash
ps aux | grep ddrescue | grep -v grep
ls -lh /mnt/raid-hdd-pi-manager/ssd-rescue.img
tail -3 /mnt/raid-hdd-pi-manager/ddrescue.log
```

ddrescue log output:
```
pct rescued:    0.11%, read errors:         14, remaining time:     18h 33m
Copying non-tried blocks... Pass 1 (forwards)
```

### 4. Second pass (retry bad sectors)

After the first pass completes, run a second pass without `-n` to
retry the bad areas:

```bash
sudo ddrescue -d -r 3 /dev/sda \
  /mnt/raid-hdd-pi-manager/ssd-rescue.img \
  /mnt/raid-hdd-pi-manager/ssd-rescue.maplog
```

`-r 3` retries each bad sector up to 3 times.

### 5. Mount the recovered image

```bash
# Try to mount the image directly
sudo mount -o loop,ro /mnt/raid-hdd-pi-manager/ssd-rescue.img /mnt/recovery

# If the partition table is damaged, use losetup with offset
sudo losetup -f --show -P /mnt/raid-hdd-pi-manager/ssd-rescue.img
# Then mount the partition that appears (e.g. /dev/loop0p1)

# If the superblock is damaged, try alternate superblocks
sudo fsck.ext4 -b 32768 /mnt/raid-hdd-pi-manager/ssd-rescue.img
# Alternate superblock locations: 32768, 98304, 163840, 229376...
```

## Key Lessons

- **SMART "PASSED" is not reliable.** A drive with 312 reallocated
  sectors and 39 uncorrectable errors can still report PASSED. Check
  individual attributes.
- **UDMA_CRC_Error_Count > 0 often means a bad SATA cable.** If the
  count is increasing, replace the cable before concluding the drive
  is dead. But if reallocated sectors are also high, the drive itself
  is failing.
- **When the superblock is unreadable, ddrescue is the only option.**
  fsck and mount need the superblock; ddrescue works at the raw block
  level and doesn't need any filesystem metadata.
- **Probe before launching ddrescue.** If even sector 0 returns I/O
  error, ddrescue may produce 0 bytes and exit. Probing individual
  sectors tells you if there's anything to recover.
- **The maplog is the recovery state.** Never delete it between
  passes. It allows resuming and running additional retry passes.
- **Docker data-root on a failing SSD takes down the entire Swarm.**
  If Docker can't start, no Swarm services run. Consider keeping
  Docker data-root on the more reliable storage (HDD RAID or NAS)
  and using the SSD only for non-critical fast storage.

## Homelab Storage Layout (raspberrypi5-2-manager)

- /dev/sda: P3-1TB SSD (FAILING) — was Docker data-root
- /dev/sdb + /dev/sdc: HDD RAID0 (md1, 1.8TB) — healthy
- /mnt/raid-ssd-pi-manager: SSD mount point (broken)
- /mnt/raid-hdd-pi-manager: HDD RAID0 mount point (healthy)
- Docker data-root: /var/lib/docker -> /mnt/raid-ssd-pi-manager/docker
- GlusterFS brick: /mnt/raid-ssd-pi-manager/gluster_bricks/gv0/brick
  (also on this SSD — data may be recoverable from the ddrescue image
  or from the replica on raspberrypi5-1-nas)