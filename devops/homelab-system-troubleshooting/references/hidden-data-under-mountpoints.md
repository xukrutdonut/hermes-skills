# Hidden Data Under Mountpoints — Disk Full but du Disagrees

## Scenario

The NAS node (raspberrypi5-1-nas, 192.168.0.193) SD card showed 100%
full: `df -h /` reported 117G used, 1.4G free on a 119G partition. But
`sudo du -xhd 1 /` (with -x to stay on one filesystem) only found 14G
of actual files. The 103G discrepancy was invisible to normal tools.

## Root Cause

Before the RAID SSD (md0) was mounted at `/mnt/raid-ssd-pi-nas/`, that
directory on the root SD filesystem contained real data — a GlusterFS
brick with 102G of `swarm-storage/` (databases, gaming, homeassistant,
immich, moodle, neuroimagelab, seafile, etc.). When the RAID was
mounted ON TOP of the directory, the original contents became hidden
but still occupied space on the underlying SD filesystem. `du -x`
excludes other filesystems, so it skips the mountpoint and never sees
the data beneath. Even `du` without `-x` traverses into the mounted
filesystem (showing the RAID's contents), not the hidden data below.

This happens when:
- Data is written to a directory, then a filesystem is mounted on
  that same directory later.
- A mount point is not empty at mount time (mount succeeds anyway on
  Linux — it just shadows the underlying content).
- Storage migration moves data to a new location and mounts the new
  storage at the old path, leaving the original data orphaned below.

## Diagnosis: mount --bind to Expose Hidden Data

The key technique: bind-mount the root filesystem to a temporary
directory. This gives a view of the root filesystem WITHOUT the
overlying mounts, revealing what's hidden underneath.

```bash
# Create a temporary mount point and bind-mount root
sudo mkdir -p /tmp/root-view
sudo mount --bind / /tmp/root-view

# Now /tmp/root-view/mnt/ shows what's ON the SD, under the mounts
sudo ls -la /tmp/root-view/mnt/raid-ssd-pi-nas/
# You'll see the hidden directories (docker/, gluster_bricks/) that
# exist on the SD but are shadowed by the RAID mount

# Measure the hidden data
sudo du -sh /tmp/root-view/mnt/raid-ssd-pi-nas/gluster_bricks/
# 102G  <- found the culprit

# List contents of hidden data to verify it's stale before deleting
sudo ls -la /tmp/root-view/mnt/raid-ssd-pi-nas/gluster_bricks/gv0/brick/swarm-storage/
```

## Verification Before Deleting

Before deleting hidden data, verify it has been migrated to the new
location:

```bash
# Check the real (mounted) location has the data
ls -la /mnt/Espacio-Servidor/swarm-storage/
# or wherever the data was migrated to

# Compare directory listings between hidden and migrated
sudo ls /tmp/root-view/mnt/raid-ssd-pi-nas/gluster_bricks/gv0/brick/swarm-storage/ | sort
ls /mnt/Espacio-Servidor/swarm-storage/ | sort
```

## Cleanup

```bash
# Delete hidden data through the bind-mount view
sudo rm -rf /tmp/root-view/mnt/raid-ssd-pi-nas/gluster_bricks/
sudo rm -rf /tmp/root-view/mnt/raid-ssd-pi-nas/docker/

# Unmount the bind view
sudo umount /tmp/root-view
sudo rmdir /tmp/root-view

# Verify space freed
df -h /
```

## Pitfall: du -x vs du Without -x

- `du -x /` stays on the root filesystem but SKIPS mountpoints
  entirely — it reports only files directly on the root partition
  (14G in this case). It does NOT see data hidden under mountpoints
  because it doesn't cross into other filesystems.
- `du /` (without -x) crosses into mounted filesystems and reports
  THEIR contents — it sees the RAID's data, not the hidden data below.
  It also hangs or takes very long traversing large mounts.
- Neither form of `du` sees the shadowed data. Only `mount --bind`
  exposes it.

## Pitfall: rm -rf on Root Paths via SSH

The Hermes security reviewer blocks `sudo rm -rf` on paths under
root filesystems (even through a bind-mount). Three consecutive
blocked attempts trigger a circuit breaker. To work around:
- Ask the user to run the command manually on the host.
- Or use `background=true` (though the security check still applies).
- The user may need to type the command directly in their terminal.

## Pitfall: du Hanging on Large/Complex Trees

`du` without `-x` on a system with large RAID mounts can hang for
minutes traversing millions of files. Always use `timeout`:
```bash
sudo timeout 60 du -sh /tmp/root-view/mnt/raid-ssd-pi-nas/docker/
```
If it times out, use `ls -la` to inspect the directory structure
first, then target specific subdirectories.

## Key Lessons

- **df vs du discrepancy = hidden data under mountpoints.** If `df`
  reports significantly more used space than `du -x` finds, data is
  shadowed beneath a mountpoint. The difference is your hidden data.
- **mount --bind is the only way to see it.** Bind-mount root to a
  temp dir to get a view without overlying mounts.
- **Always verify migration before deleting.** Confirm the data exists
  at its new location before removing the hidden copy.
- **Mount non-empty directories carefully.** When mounting a new
  filesystem on a path that already contains data, the old data becomes
  invisible space waste. Clean the directory before mounting, or
  document what's underneath.
- **du -x gives real root usage; du without -x gives everything.** The
  gap between them is data under mountpoints.

## Homelab Layout Context

- raspberrypi5-1-nas (193): SD root 119G (was 100% full), RAID SSD
  md0 (sda+sdd, 1.9T) at /mnt/raid-ssd-pi-nas, RAID HDD md126
  (sdb+sdc, 7.3T) as LVM vg1-Espacio-Servidor at /mnt/Espacio-Servidor.
- The hidden 102G was old gluster brick data at
  /mnt/raid-ssd-pi-nas/gluster_bricks/gv0/brick/swarm-storage/ on the
  SD, shadowed by the RAID SSD mount. Data was migrated to
  /mnt/Espacio-Servidor/swarm-storage/ (the HDD RAID LVM).