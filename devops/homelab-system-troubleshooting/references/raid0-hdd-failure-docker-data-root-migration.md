# RAID0 HDD Failure, Docker Data-Root Migration, and Disk Repurposing

Session: 2026-09-14. The RPi5 manager node (192.168.0.105) lost its
HDD RAID0 (md1) after one disk (sdd) disappeared. This required
relocating Docker data, cleaning stale config, re-initializing Swarm,
and repurposing the remaining HDD.

## Disk layout timeline

### Before failure (inherited from prior sessions)
```
sda = P3-1TB SSD ...838 (DEGRADED)  /mnt/ssd-slow   (891G)
sdb = P3-1TB SSD ...888 (HEALTHY)   /mnt/ssd-fast    (891G)
sdc+sdd = HDD ST1000DM003 x2
md1 = RAID0 sdc+sdd, 1.8T, /mnt/raid-hdd-pi-manager (docker data)
/var/lib/docker      -> /mnt/raid-hdd-pi-manager/docker (symlink)
/var/lib/containerd  -> /mnt/raid-hdd-pi-manager/containerd (symlink)
```

### After this session
```
sda = P3-1TB SSD ...888 (HEALTHY)   /mnt/ssd-fast    (938G, ext4)
sdb = HDD ST1000DM003 (standalone)  /mnt/hdd-1tb     (916G, ext4, empty)
(ssd-slow ...838 physically removed by user)
NO md1 — RAID0 permanently lost
Docker data-root: /mnt/ssd-fast/docker (daemon.json)
containerd: /var/lib/containerd (fresh local dir, no symlink)
Swarm: re-initialized, Leader only
```

## RAID0 (md1) Permanent Failure — Single-Disk Stripe

md1 was a 2-disk RAID0 (striped, no redundancy). When sdd disappeared,
the array could not be assembled. RAID0 has no fault tolerance —
losing one disk loses ALL data on the array.

```bash
sudo mdadm --detail /dev/md1
# State: FAILED, Total Devices: 1, Active Devices: 0
# Only sdc present, sdd missing

sudo mdadm --examine /dev/sdc
# Magic : a92b4efc etc — has md superblock
# Array Role: Active device 0
# This is a RAID0 member whose partner is gone
```

**Verdict**: RAID0 data is permanently lost. No recovery without the
missing disk. Do NOT attempt `mdadm --run` on a degraded RAID0 — it
will corrupt the filesystem.

### Key lesson: never use RAID0 for data you can't lose

RAID0 is for performance, not reliability. Docker container data,
configs, and state on a RAID0 array means a single disk failure
destroys everything. Use RAID1 (mirror) or RAID5/6 for data that
matters, or keep backups.

## Docker Data-Root Migration

After md1 was lost, Docker's data-root (/mnt/raid-hdd-pi-manager/docker)
was on a dead mountpoint. Docker had to be reconfigured to use a
new location on ssd-fast.

### Step 1: Stop Docker and containerd

```bash
sudo systemctl stop docker.socket docker.service containerd.service
```

### Step 2: Configure new data-root

```bash
# /etc/docker/daemon.json
{
  "data-root": "/mnt/ssd-fast/docker"
}
```

### Step 3: Fix broken containerd symlink

The old setup had `/var/lib/containerd` as a symlink to
`/mnt/raid-hdd-pi-manager/containerd` — a target on md1 that no
longer exists. This broken symlink prevented containerd from starting
with error `mkdir /var/lib/containerd: file exists`.

```bash
# Remove the broken symlink
sudo rm /var/lib/containerd
# Let containerd recreate a fresh local directory
sudo mkdir -p /var/lib/containerd
```

### Step 4: Start Docker

```bash
sudo systemctl start containerd.service docker.service
docker info | grep "Docker Root Dir"
# Docker Root Dir: /mnt/ssd-fast/docker
```

### Pitfall: broken symlinks to dead mountpoints

When a mountpoint disappears (RAID failure, disk removal), any
symlinks pointing to paths under that mountpoint become broken. Docker
and containerd will fail to start with confusing errors like
`mkdir: file exists` (because the symlink itself "exists" but its
target doesn't). Always check for symlinks in /var/lib/ that point to
external mountpoints after a storage failure.

## Stale Config Cleanup

### fstab

Remove entries for dead mounts to prevent boot delays and mount errors:

```bash
# Back up first
sudo cp /etc/fstab /etc/fstab.bak.20260914

# Remove md1 entry (UUID=217ef28b-...)
# Remove ssd-slow entry (UUID=1537d096-...) — disk was removed
# Edit /etc/fstab to delete these lines
```

### mdadm.conf

Remove the ARRAY line for the dead RAID:

```bash
sudo cp /etc/mdadm/mdadm.conf /etc/mdadm/mdadm.conf.bak.20260914
# Remove: ARRAY /dev/md1 metadata=1.2 UUID=290b7f3d:...
sudo update-initramfs -u
```

**Pitfall**: Stale mdadm.conf ARRAY entries cause boot delays
(up to 90s per missing array) while mdadm tries to assemble arrays
from missing disks. Always clean mdadm.conf after removing a RAID.

## Disk Identification by Serial for Physical Removal

When the user needs to physically remove a disk, identify it by
serial number (not device name — names shift when disks are removed):

```bash
lsblk -o NAME,SIZE,MODEL,SERIAL,TYPE,MOUNTPOINT
# sda  891G  P3 1TB  0029623046838  disk  /mnt/ssd-slow   ← REMOVE
# sdb  891G  P3 1TB  0029623046888  disk  /mnt/ssd-fast
# sdc  931G  ST1000DM003  —          disk                   ← HDD

# Map to ATA port for physical identification
ls -la /dev/disk/by-id/ | grep ata
# ata1 -> serial ...838 (ssd-slow, port 1 of JMB58x controller)
# ata2 -> serial ...888 (ssd-fast, port 2)
# ata3 -> ST1000DM003 (HDD, port 3)
```

Tell the user: "Remove the disk with serial ending in 838, connected
to port 1 of the JMB58x SATA controller."

### Post-removal device name shift

After physically removing a disk and rebooting, device names shift:

```
BEFORE removal:              AFTER removal + reboot:
sda = SSD ...838 (ssd-slow)  (removed)
sdb = SSD ...888 (ssd-fast)  sda = SSD ...888 (ssd-fast) ← was sdb
sdc = HDD ST1000DM003        sdb = HDD ST1000DM003       ← was sdc
```

Always re-identify disks by serial after hardware changes. Do NOT
assume device names persist across disk removals.

## JMB58x SATA Controller Reliability Issue

During this session, sdb (ssd-fast, on ata2 of the JMB58x controller)
temporarily dropped off the bus:

```
ata2: SATA link down
sdb: device offline error
EXT4-fs (sdb1): shut down requested
```

The disk recovered after a reboot. This may indicate a JMB58x
controller reliability issue (a known problem with these PCIe-to-SATA
controllers) or a loose cable. If disks on a JMB58x controller
intermittently drop, consider:
- Checking SATA cables (replace if possible)
- Moving disks to native SATA ports
- Replacing the JMB58x controller with a more reliable model

**Warning**: When a disk drops mid-operation, immediately stop all
writes to it and warn the user not to touch hardware until the system
is rebooted. Continuing operations on a disk that went offline can
corrupt the filesystem.

## Repurposing Remaining HDD: Superblock Cleanup + Format

The remaining HDD (sdb after reboot, formerly sdc) had a residual md1
RAID superblock. Before formatting, clean it:

```bash
# Stop md1 if auto-assembled (degraded)
sudo mdadm --stop /dev/md1 2>/dev/null

# Zero the RAID superblock
sudo mdadm --zero-superblock /dev/sdb

# Verify it's clean
sudo mdadm --examine /dev/sdb
# "No md superblock detected"

# Create partition and format
sudo sgdisk -Z /dev/sdb          # wipe all partition tables
sudo sgdisk -n 1:0:0 /dev/sdb    # single partition
sudo mkfs.ext4 -L hdd-1tb /dev/sdb1

# Mount and add to fstab
sudo mkdir -p /mnt/hdd-1tb
sudo mount /dev/sdb1 /mnt/hdd-1tb
UUID=$(sudo blkid /dev/sdb1 -s UUID -o value)
echo "UUID=$UUID /mnt/hdd-1tb ext4 defaults,nofail,x-systemd.device-timeout=10 0 2" | sudo tee -a /etc/fstab
```

## Recovering Config Data from SD Card

Some Docker config data (nginx-proxy-manager, portainer) survived on
the SD card from an earlier backup (August 9). These were moved to
ssd-fast for safekeeping:

```
/mnt/ssd-fast/raid-hdd-pi-manager/docker-cfg/nginx-proxy-manager/
  → NPM config + letsencrypt certs
/mnt/ssd-fast/raid-hdd-pi-manager/swarm-data/portainer/
  → portainer.db, .key, .pub, certs
```

These configs can be used to redeploy services. Full container data
(volumes, images) was lost with md1.

## Conky Config Adaptation

After disk layout changes, conky configs that reference old device
names (sda, sdb, sdc) need updating. Device names shift when disks
are removed. In this session, conky was NOT installed on the manager
node — check which node actually runs conky before attempting to
adapt it.