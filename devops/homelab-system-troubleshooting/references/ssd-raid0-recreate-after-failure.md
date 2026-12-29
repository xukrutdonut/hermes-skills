# SSD RAID0 Recreate After Failure — QLC NAND Degradation

## Scenario (continuation of ssd-failure-ddrescue-recovery.md)

The ddrescue of the failing P3-1TB SSD (sda) on the Swarm manager
(192.168.0.105) completed at 92.6% (883.3G rescued, 69.5G pending,
1.1G errors). The user then physically moved both SSDs to direct
SATA ports (no cables), which changed device assignments. The task
became: rescan, identify new disk positions, recreate the RAID0,
and format.

## SMART Re-diagnosis: It Was NOT the Cable

After the physical reconnection, SMART on sda showed:

```
5   Reallocated_Sector_Ct    37832 (0 16)
175 Program_Fail_Count_Chip  135801
181 Program_Fail_Cnt_Total   9006
187 Reported_Uncorrect       135801
199 UDMA_CRC_Error_Count     135801
174 Unexpected_Power_Loss    185
232 Available_Reservd_Space  94
250 Read_Error_Retry_Rate    12397
```

### Critical Finding: ID 199 Mirrors ID 175 on Phison Controllers

The earlier diagnosis attributed the high UDMA_CRC_Error_Count
(165K→135K) to a bad SATA cable. This was WRONG. On Crucial P3 SSDs
(which use Phison S11 controllers and QLC NAND), SMART attribute
ID 199 (UDMA_CRC_Error_Count) can MIRROR the internal Program_Fail
count (ID 175), not just cable CRC errors. The identical values
(135801 on both 175, 187, and 199) confirmed this.

The real cause: **185 unexpected power losses** (ID 174) degraded
the QLC NAND cells. QLC (4 bits/cell) is the most fragile NAND type,
very sensitive to power interruptions. Each power loss can corrupt
in-flight writes and damage cells. The 37832 reallocated sectors and
135801 program failures are physical NAND damage, not cable issues.

### How to Tell Cable vs NAND Damage

| Signal | Cable (ID 199) | NAND (ID 175=199) |
|--------|----------------|-------------------|
| ID 199 increasing alone | Yes | No |
| ID 175 = ID 199 | No | Yes (Phison mirror) |
| ID 174 (power loss) high | Maybe | Often |
| Reallocated sectors growing | Maybe | Yes |
| Speed after cable swap | Recovers | Stays slow |
| Read_Error_Retry_Rate high | Maybe | Yes (ID 250) |

**Pitfall**: Changing the SATA cable when ID 199 is mirroring ID 175
wastes time and does not fix the problem. Always compare ID 175 and
ID 199 values — if they match, it's NAND failure, not cable.

## Speed Impact of NAND Degradation

Benchmark after direct SATA connection (no cable):

```
sda (damaged QLC):  write 68.5 MB/s, read 38.0 MB/s
sdb (healthy QLC):  write 396 MB/s,  read 359 MB/s
```

The 5-10x speed difference is caused by the controller doing
constant read-retry and error correction on damaged cells (ID 250
Read_Error_Retry_Rate = 12397). In a RAID0, the array speed is
limited by the slowest disk.

## Device Name Changes After Physical Reconnection

When disks are moved to different SATA ports, Linux device names
change. After moving both SSDs:

```
BEFORE:                    AFTER:
sda = SSD 0029623046838    sda = SSD 0029623046838 (ata1)
sdb = HDD ST1000DM003      sdb = SSD 0029623046888 (ata2) ← was sdd
sdc = HDD ST1000DM003      sdc = HDD ST1000DM003      ← was sdb
sdd = SSD 0029623046888    sdd = HDD ST1000DM003      ← was sdc
```

**Always identify disks by serial number, not device name.** Device
names are assigned by port order and change when disks are moved.

```bash
# Rescan SCSI bus after physical changes
echo "- - -" | sudo tee /sys/class/scsi_host/host*/scan

# Identify by serial
lsblk -o NAME,SIZE,MODEL,SERIAL,TYPE
```

## RAID0 Recreate Procedure

### 1. Stop old md0 and clean up

```bash
sudo mdadm --stop /dev/md0 2>/dev/null
sudo mdadm --zero-superblock /dev/sda
sudo mdadm --zero-superblock /dev/sdb
sudo sgdisk -Z /dev/sda   # destroy GPT
sudo sgdisk -Z /dev/sdb   # destroy GPT
```

### 2. Verify disks are clean

```bash
sudo mdadm --examine /dev/sda  # "No md superblock detected"
sudo mdadm --examine /dev/sdb  # "No md superblock detected"
```

### 3. Quick write/read test before creating RAID

```bash
sudo dd if=/dev/zero of=/dev/sda bs=1M count=1000 oflag=direct
sudo dd if=/dev/sda of=/dev/null bs=1M count=1000 iflag=direct
# Compare speed between disks — a 5x+ difference means one disk
# is degraded and will bottleneck the RAID0
```

### 4. Create RAID0

```bash
sudo mdadm --create /dev/md0 --level=0 --raid-devices=2 /dev/sda /dev/sdb
```

### 5. Format and mount

```bash
sudo mkfs.ext4 -L raid-ssd /dev/md0
sudo mkdir -p /mnt/raid-ssd-pi-manager
sudo mount /dev/md0 /mnt/raid-ssd-pi-manager
```

### 6. Update fstab and mdadm.conf

```bash
# Get UUID
UUID=$(sudo blkid /dev/md0 -s UUID -o value)
echo "UUID=$UUID /mnt/raid-ssd-pi-manager ext4 defaults,nofail,x-systemd.device-timeout=10 0 2" | sudo tee -a /etc/fstab

# Get mdadm UUID
MD_UUID=$(sudo mdadm --detail /dev/md0 | grep UUID | head -1 | awk '{print $3}')
echo "ARRAY /dev/md0 metadata=1.2 UUID=$MD_UUID" | sudo tee -a /etc/mdadm/mdadm.conf
sudo update-initramfs -u
```

### 7. Remove old fstab entries

Remove any old fstab entries for the previous md0 UUID and for any
temporary mounts (e.g. /mnt/datos if a disk was accidentally
formatted as a standalone partition).

## Pitfall: Accidental Partition Format During Reconnection

When disks are physically moved, one SSD (sdb, formerly sdd) was
accidentally formatted as a standalone ext4 partition ("datos")
mounted at /mnt/datos. This destroyed its md0 superblock. The
filesystem was created at the time of reconnection (check with
`tune2fs -l /dev/sdb1 | grep "Filesystem created"`).

If the RAID0 was empty (data already migrated to md1), this is not
a data loss event. Simply unmount the partition, remove the fstab
entry, wipe the superblock, and proceed with RAID recreate.

## Pitfall: md1 Not Mounted After Reboot = Docker Fails

After the disk reconnection and reboot, md1 (HDD RAID0) was active
but NOT mounted. Docker's data-root symlinks pointed to
/mnt/raid-hdd-pi-manager/docker, but without md1 mounted, that path
was an empty directory on the SD card root.

```bash
# Check if md1 is mounted
mount | grep md1

# Mount if not
sudo mount /dev/md1 /mnt/raid-hdd-pi-manager

# Ensure fstab has the entry (not commented out)
grep raid-hdd /etc/fstab
# If commented, uncomment:
sudo sed -i 's/^#UUID=<md1-uuid>/UUID=<md1-uuid>/' /etc/fstab
```

## Secure Erase: Results in ssd-secure-erase-and-independent-disks.md

A SECURE ERASE was executed on sda. Results were marginal (+30% read,
38->49 MB/s) and the user decided to use SSDs independently instead
of recreating the RAID0. See
`references/ssd-secure-erase-and-independent-disks.md` for the full
procedure, measured results, and the independent-disk setup.

## Can NAND Damage Be Repaired?

No. Physical NAND cell degradation from power losses is permanent.
The reallocated sectors (ID 5) and program failures (ID 175) are
wear that cannot be undone. A secure erase may improve speed by
resetting the controller's error-correction state, but the damaged
cells remain damaged.

**Recommendation**: If a QLC SSD shows high Program_Fail_Count and
Unexpected_Power_Loss, plan to replace it. QLC has lower endurance
than TLC/MLC and is more vulnerable to power loss damage. Consider:
- UPS to prevent unexpected power losses
- TLC or MLC SSDs for critical RAID members
- Using the degraded SSD only for non-critical, non-RAID storage

## Homelab Storage Layout (updated)

```
raspberrypi5-2-manager (192.168.0.105):
  sda = P3-1TB SSD 0029623046838 (DEGRADED, 37832 reallocated, QLC)
  sdb = P3-1TB SSD 0029623046888 (HEALTHY)
  md0 = RAID0 sda+sdb, 1.9T, /mnt/raid-ssd-pi-manager (fresh, empty)
  sdc+sdd = HDD ST1000DM003 x2
  md1 = RAID0 sdc+sdd, 1.8T, /mnt/raid-hdd-pi-manager (docker data)
  /var/lib/docker -> /mnt/raid-hdd-pi-manager/docker (symlink)
  /var/lib/containerd -> /mnt/raid-hdd-pi-manager/containerd (symlink)
  Docker: running, Swarm active (manager Leader + NAS node)
  ddrescue image: /mnt/raid-hdd-pi-manager/ssd-rescue.img (883.3G)
```