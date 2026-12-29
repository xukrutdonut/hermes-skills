# SSD Secure Erase and Independent Disks — QLC NAND Degradation

## Scenario (continuation of ssd-raid0-recreate-after-failure.md)

After the RAID0 was initially recreated with sda+sdb, a SECURE ERASE
of sda was attempted to recover speed. The results were marginal,
and the user decided to use the SSDs independently instead of RAID0.

## Secure Erase: Executed and Measured (Marginal Improvement)

### Procedure

```bash
# 1. Stop the RAID
sudo umount /mnt/raid-ssd-pi-manager
sudo mdadm --stop /dev/md0

# 2. Check if SSD is frozen (must be "not frozen")
sudo hdparm -I /dev/sda | grep -i frozen

# 3. Set a temporary security password
sudo hdparm --user-master u --security-set-pass password /dev/sda

# 4. Issue secure erase (can take 30-60 min on QLC)
sudo hdparm --user-master u --security-erase password /dev/sda
```

If the SSD is frozen, a system sleep/resume or hot-plug cycle
unfreezes it. On the RPi5 with direct SATA, it was already not
frozen.

### Results

```
BEFORE secure erase:  write 68.5 MB/s, read 38.0 MB/s
AFTER secure erase:   write 81.6 MB/s, read 49.3 MB/s
  Improvement:        +19% write, +30% read
```

SMART counters did NOT decrease (they are cumulative):
- Reallocated_Sector_Ct stayed at 37832
- Program_Fail_Count_Chip stayed at 135801
- Read_Error_Retry_Rate went from 12397 to 12401 (still increasing)

### Verdict

Secure erase provides marginal improvement (~30% on read) but
does NOT restore the SSD to healthy speeds. The damaged NAND
cells remain damaged. The SSD went from 38 to 49 MB/s read --
still 8x slower than the healthy sibling (359 MB/s).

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

## Decision: Independent SSDs Instead of RAID0

After measuring sda's speed post-secure-erase (49 MB/s read vs sdb's
359 MB/s), the user decided NOT to recreate the RAID0. In a RAID0,
the array speed is limited by the slowest disk -- the entire 1.9T
array would run at ~50-80 MB/s instead of sdb's native 400 MB/s.

Instead, both SSDs were formatted as independent disks:

```bash
# Wipe RAID metadata
sudo mdadm --stop /dev/md0
sudo mdadm --zero-superblock /dev/sda /dev/sdb
sudo sgdisk -Z /dev/sda /dev/sdb

# Create single partitions
sudo sgdisk -n 1:0:0 /dev/sda
sudo sgdisk -n 1:0:0 /dev/sdb

# Format with descriptive labels
sudo mkfs.ext4 -L ssd-slow /dev/sda1   # degraded disk
sudo mkfs.ext4 -L ssd-fast /dev/sdb1   # healthy disk

# Mount
sudo mkdir -p /mnt/ssd-slow /mnt/ssd-fast
sudo mount /dev/sda1 /mnt/ssd-slow
sudo mount /dev/sdb1 /mnt/ssd-fast

# fstab entries (use nofail for resilience)
echo "UUID=$(sudo blkid /dev/sda1 -s UUID -o value) /mnt/ssd-slow ext4 defaults,nofail,x-systemd.device-timeout=10 0 2" | sudo tee -a /etc/fstab
echo "UUID=$(sudo blkid /dev/sdb1 -s UUID -o value) /mnt/ssd-fast ext4 defaults,nofail,x-systemd.device-timeout=10 0 2" | sudo tee -a /etc/fstab

# Clean up old RAID config
sudo sed -i '/raid-ssd-pi-manager/d' /etc/fstab
sudo sed -i '/md\/0/d' /etc/mdadm/mdadm.conf
sudo update-initramfs -u
```

### When to Choose Independent Disks Over RAID0 Recreate

- One disk is 5x+ slower than the other (RAID0 would bottleneck)
- The degraded disk still has usable capacity (~891G)
- You need the fast disk at full speed for active workloads
- The slow disk can serve as bulk/cold storage or backup target

## Homelab Storage Layout (final, 2026-09-10)

```
raspberrypi5-2-manager (192.168.0.105):
  sda = P3-1TB SSD 0029623046838 (DEGRADED, QLC, ~50-80 MB/s)
       /mnt/ssd-slow, 891G, ext4 label=ssd-slow
  sdb = P3-1TB SSD 0029623046888 (HEALTHY, ~400 MB/s)
       /mnt/ssd-fast, 891G, ext4 label=ssd-fast
  NO md0 -- SSDs are independent (RAID0 removed)
  sdc+sdd = HDD ST1000DM003 x2
  md1 = RAID0 sdc+sdd, 1.8T, /mnt/raid-hdd-pi-manager (docker data)
  /var/lib/docker -> /mnt/raid-hdd-pi-manager/docker (symlink)
  /var/lib/containerd -> /mnt/raid-hdd-pi-manager/containerd (symlink)
  Docker: running, Swarm active (manager Leader + NAS node)
  ddrescue image: /mnt/raid-hdd-pi-manager/ssd-rescue.img (883.3G)
```