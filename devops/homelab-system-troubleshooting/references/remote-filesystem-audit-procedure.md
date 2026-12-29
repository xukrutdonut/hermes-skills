# Remote Filesystem Audit Procedure

Session: 2026-09-20. Full filesystem audit of raspberrypi5-1-nas
(192.168.0.193) via SSH. Covers the systematic procedure, commands,
common findings, and timeout workarounds for large directory trees.

## Audit Procedure (SSH to remote node)

Run these in batched parallel calls where possible. All sudo commands
use `echo <pass> | sudo -S` pattern (password from memory/user profile).

### 1. System overview
```bash
hostname && uname -a && uptime
df -h
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT,MODEL
free -h
```

### 2. RAID status
```bash
cat /proc/mdstat
# Shows array names, members, level, chunk size, status
```

### 3. SMART health (all disks)
```bash
# Per disk — repeat for each /dev/sdX
sudo smartctl -a /dev/sda | grep -iE 'model|health|reallocated|pending|offline|temperature|power_on|error'
```
Key attributes to check:
- Reallocated_Sector_Ct (5): must be 0
- Current_Pending_Sector (197): must be 0
- Offline_Uncorrectable (198): must be 0
- Temperature_Celsius (194): <50C for SSDs, <55C for HDDs
- Power_On_Hours (9): estimate wear
- Overall health: PASSED

### 4. ext4 filesystem state
```bash
sudo tune2fs -l /dev/md0 | grep -iE 'mount count|max mount|last|check|state|error'
sudo dumpe2fs -h /dev/md0 | grep -iE 'fs state|error|mount count|last checked|check interval'
```
Critical checks:
- Filesystem state: must be "clean"
- Maximum mount count: -1 means NO automatic fsck (common misconfiguration)
- Check interval: 0 means NO time-based fsck
- Last checked: if >6 months, recommend offline fsck

### 5. Inode usage
```bash
df -i /dev/md0 /dev/mapper/vg1-Espacio--Servidor /dev/mmcblk0p2
```
IUse% >80% is dangerous even with free space — filesystem operations fail.

### 6. LVM status (if applicable)
```bash
sudo lvs -o lv_name,lv_size,lv_attr,data_percent
sudo vgs
sudo pvs
```

### 7. Disk usage breakdown
```bash
# Per top-level directory (avoids full-tree timeout)
sudo find /mnt/raid-ssd-pi-nas -maxdepth 1 -type d -exec du -sh {} \; | sort -rh | head -15
```

### 8. GlusterFS health (if present)
```bash
sudo gluster volume info
sudo gluster volume status
# Check: all bricks Online, self-heal daemons running, no active tasks
```

### 9. Docker storage
```bash
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Size}}'
docker system df
# Reclaimable volumes = orphaned volumes not used by any container
```

### 10. System errors
```bash
sudo journalctl -p err -b --no-pager | tail -30
# Filter out known noise (e.g. rpi-monitor.service spam)
sudo journalctl -p err -b --no-pager | grep -v 'rpi-monitor' | tail -30
```

### 11. fstab review
```bash
sudo cat /etc/fstab
# Check for: stale entries, missing nofail, bind mount redundancy
```

## Timeout Workaround for Large Directory Trees

`du -sh` on large HDD directories (multi-TB) can exceed SSH command
timeouts (120s+). Strategy:

1. Use `find -maxdepth 1 -type d -exec du -sh {} \;` instead of
   `du -sh --max-depth=1` — sometimes faster due to different traversal.
2. Run `du` on individual subdirectories in parallel SSH calls rather
   than the entire tree at once.
3. For very large dirs (swarm-storage with millions of small files),
   accept that du will timeout — estimate from `df` usage instead.
4. Use `ls -la` to enumerate contents when du is impractical.

## Common Findings in Homelab NAS Audits

### Missing script for systemd service (HIGH)
A systemd service with `Restart=always` pointing to a non-existent
ExecStart script generates an error every RestartSec seconds, spamming
the journal with thousands of entries. Fix:
```bash
sudo systemctl disable --now <service>.service
# Or create the missing script
```

### No automatic fsck (MEDIUM)
ext4 filesystems with `Maximum mount count: -1` and `Check interval: 0`
never run automatic fsck. After months/years of mounts without a check,
latent corruption can accumulate. Fix:
```bash
sudo tune2fs -c 30 -i 30d /dev/md0
# Or trigger on next boot:
sudo touch /forcefsck
```

### Bind mount redundancy (LOW)
Mounting the same LV/device twice (direct mount + bind mount) wastes
mount points and confuses monitoring. Remove the bind entry from fstab
if both paths serve the same purpose.

### Docker orphaned volumes (LOW)
`docker system df` showing 100% reclaimable volumes means orphaned
volumes from removed containers. Clean with:
```bash
docker volume prune  # review before confirming
```

### NetworkManager veth errors (COSMETIC)
`error reading net:/sys/class/net/vethXXX/dev_id: Invalid argument`
is a known Docker + NetworkManager interaction on RPi. No data impact.
Can be suppressed in rsyslog if journal noise is a concern.

## raspberrypi5-1-nas Specific Layout (as of 2026-09-20)

```
SD:  mmcblk0p2  119GB ext4  / (16G used, 15%)
SSD: md0        1.9T  ext4  /mnt/raid-ssd-pi-nas (35G used, 2%)
     = sda + sdb (2x P3-1TB, RAID0)
HDD: md126→LVM  7.2T  ext4  /mnt/raid-hdd-pi-nas (3.9T used, 54%)
     = sdc3 + sdd3 (2x WDC WD40EFPX 4TB, RAID0)
     LV: vg1/Espacio-Servidor
     Also bind-mounted at /mnt/Espacio-Servidor
Gluster: localhost:/gv0 → /mnt/swarm-gluster (938G, 25G used)
     Replicate 1x(2+1): nas + manager + hailo(arbiter)
```

HDD top dirs: backup_storage1tb 947G, Backups 364G, retroarch 293G,
gluster_bricks 129G, GoogleFotosTakeout 82G, Software 58G.

Known issue: rpi-monitor.service broken (missing /home/arkantu/rpi_monitor.sh).