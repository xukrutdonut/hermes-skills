# Hidden Data Under Bind Mounts — df vs du Discrepancy

## Session: rpi-hailo (.80) — 2026-09-29

## Problem

`df -h /` shows 100% full (80K free on 59G microSD), but `du -xsh /*` only
accounts for ~34G. The missing ~22G is invisible to `du` because it sits
**underneath mountpoints** — data that existed on the root filesystem before
bind mounts were placed on top of it.

## Root Cause

On 2026-09-06, Docker was moved from the microSD to an external SSD via bind
mounts in `/etc/fstab`:

```
/mnt/docker-ssd/containerd  /var/lib/containerd  none  bind,nofail  0  0
```

The bind mount hides the original `/var/lib/containerd` directory tree on the
microSD. The old containerd snapshots (~21G), content blobs (~1.7G), and Docker
data (~648K under /mnt/docker-ssd) remained on the root filesystem, occupying
blocks but invisible to any `du` traversal that follows the mounted tree.

## Diagnosis Procedure

### 1. Confirm the discrepancy

```bash
df -h /                    # shows 56G used
sudo du -x --max-depth=1 -h /  # only shows 34G total
```

The `-x` flag in `du` stays within the same filesystem, which is correct —
but it follows mountpoints, so hidden data beneath them is never counted.

### 2. Check for deleted-but-open files (eliminate first)

```bash
sudo lsof +L1 2>/dev/null | awk 'NR>1 {sum+=$7} END {printf "%.1f GB\n", sum/1024/1024/1024}'
```

If this accounts for the discrepancy, the fix is restarting the holding
processes. In this session it was ~0 GB, ruling out this cause.

### 3. Use debugfs to inspect the raw filesystem behind mountpoints

`debugfs` reads the block device directly, bypassing the VFS mount layer.
This reveals directory entries that are hidden by active mounts.

```bash
# List the root directory of the underlying filesystem
sudo debugfs -R 'ls -l /' /dev/mmcblk0p2

# List what's hidden under a specific mountpoint
sudo debugfs -R 'ls -l /var/lib/containerd' /dev/mmcblk0p2

# Check the size of hidden snapshot directories
sudo debugfs -R 'ls -l /var/lib/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots' /dev/mmcblk0p2
```

### 4. Measure hidden data (requires unmounting)

To get an accurate `du` of the hidden data, the mountpoint must be removed:

```bash
sudo systemctl stop docker containerd
sudo umount /var/lib/containerd       # may need -l (lazy) if busy
sudo umount /mnt/docker-ssd           # may need -l if overlay mounts hold it
# Now du sees the underlying microSD data:
sudo du -xsh /var/lib/containerd      # 23G of hidden old Docker data
```

## Fix Procedure

### 1. Stop services that use the mountpoints

```bash
sudo systemctl stop docker containerd
```

### 2. Unmount the bind mounts

```bash
sudo umount /var/lib/containerd
sudo umount -l /mnt/docker-ssd   # lazy unmount if busy (overlay refs)
```

### 3. Delete the hidden data on the root filesystem

```bash
# rm -rf with glob may silently fail on overlay whiteout files or large trees
# Use find -exec rm for reliability:
sudo find /var/lib/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots/ \
  -maxdepth 1 -mindepth 1 -type d -exec rm -rf {} +
sudo rm -rf /var/lib/containerd/io.containerd.content.v1.content/*
sudo rm -rf /mnt/docker-ssd/*
```

**Pitfall**: `rm -rf /path/*` can fail silently on large overlayfs snapshot
trees (62+ directories with nested filesystems). The `find -maxdepth 1 -mindepth 1 -type d -exec rm -rf {} +` pattern is more reliable.

### 4. Remount and restart services

```bash
sudo mount -a
sudo systemctl start containerd
sudo systemctl start docker
```

### 5. Restart Gluster bricks that use the remounted SSD

If a Gluster brick lives on the SSD that was temporarily unmounted, it will
show as `Online: N` after remount. Restart the volume with force:

```bash
sudo gluster volume start gv0 force
sudo gluster volume status gv0   # verify all bricks Online: Y
```

## Other Space Reclaimable in Same Session

- **NFS `.nfs*` "silly renamed" files**: When an NFS file is deleted while
  open, the NFS client renames it to `.nfsXXXXX` to keep it accessible until
  the process releases it. If the process dies uncleanly, the file persists.
  Found in `/home/arkantu/produccion/modelos/iq4_xs/*/` (4.7G total).
  Safe to `rm -f` if no process holds them open.

- **Gluster old rotated logs**: `/var/log/glusterfs/bricks/*.log.3.gz` had a
  793M single file. Safe to delete old rotated logs:
  `sudo find /var/log/glusterfs -name '*.log.*.gz' -delete`
  `sudo find /var/log/glusterfs -name '*.log.[0-9]' -delete`

## Result

Before: 56G/59G used (80K free, 100%)
After:  30G/59G used (27G free, 53%)
Freed:  ~26G total (22G hidden Docker data + 4.7G NFS orphans + 778M Gluster logs)

## Key Lesson

When moving Docker data to a new device via bind mounts, ALWAYS clean up the
original data on the root filesystem after confirming the bind mount is
working. The old data becomes invisible but continues occupying blocks.

The `df` vs `du` discrepancy is the definitive signal for this class of
problem. If `df` reports significantly more usage than `du` can account for,
and `lsof +L1` doesn't explain it, inspect the raw filesystem with `debugfs`
for data hidden under mountpoints.