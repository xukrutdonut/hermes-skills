# GlusterFS Stale File Handle Fix (Corrupt gfid Link)

## Problem Class

A GlusterFS FUSE mount returns `Stale file handle` (ESTALE) on specific files
even though:
- The GlusterFS volume is mounted and accessible
- `ls` on the parent directory lists the file
- Other files in the same directory are readable
- All bricks are online (`gluster volume status` shows all bricks Online: Y)

This is NOT peer rejection (see glusterfs-peer-rejection-recovery.md) and NOT
a startup lock issue (see glusterfs-postgresql-startup-fix.md). It is a
per-file gfid metadata corruption on one brick.

## Root Cause

GlusterFS stores each file's metadata as an extended attribute (`trusted.gfid`)
on the brick, and maintains a parallel directory tree under `.glusterfs/`
where each file is a hardlink named by its gfid UUID. When a file's gfid
becomes inconsistent between replica bricks (e.g. after a split-brain), one
brick may have a "sparse GFID link" — a 0-byte file with type `T` (thin/hardlink
to `.glusterfs`) instead of real content.

The FUSE client receives conflicting gfid responses from the replica set and
returns ESTALE to the caller. The file is visible in directory listings
(because the directory entry exists) but any `stat()`, `open()`, or `cat()`
fails with "Stale file handle."

## Symptoms

```
$ ls /mnt/glusterfs/path/to/file.conf
ls: cannot access '/mnt/glusterfs/path/to/file.conf': Stale file handle

$ ls /mnt/glusterfs/path/to/   # parent dir lists the file
file.conf  other.conf  ...

# On the affected brick, the file is a 0-byte sparse link (type T):
$ sudo ls -la /mnt/glusterfs/volume/brick/path/to/file.conf
---------T 2 root root 0 Aug  9 08:59 .../file.conf

# On a good brick, the file has real content:
$ sudo ls -la /mnt/glusterfs/volume/brick/path/to/file.conf
-rwxrwxrwx 2 root root 1528 Aug 20 17:38 .../file.conf
```

The `T` file type flag (where `rwx` permissions normally appear) indicates a
thin/gfid hardlink — the file has no data, only a `.glusterfs` hardlink entry.

## Diagnosis

### 1. Confirm which bricks have the good copy vs the stale copy

SSH to each brick host and check the file directly on the brick path (NOT
through the FUSE mount):

```bash
# On each brick host:
sudo ls -la /mnt/glusterfs/<volume>/brick/<path/to/file>
sudo cat /mnt/glusterfs/<volume>/brick/<path/to/file> | head -5
```

A good brick shows real content and normal permissions (`-rwxrwxrwx`).
A stale brick shows `---------T` and 0 bytes.

### 2. Check split-brain status

```bash
sudo gluster volume heal <volume> info summary
sudo gluster volume heal <volume> info split-brain
```

If there are many files in split-brain, the stale file handle is one symptom
of a broader split-brain condition. The fix below resolves individual files;
for mass split-brain see the bulk procedure at the end.

### 3. Get the gfid of the stale file

```bash
sudo getfattr -n trusted.gfid /mnt/glusterfs/<volume>/brick/<path/to/file>
# Output: trusted.gfid=0s<base64-value>

# Convert base64 to UUID format:
python3 -c "
import base64
raw = base64.b64decode('<base64-value>')
h = raw.hex()
print(f'{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}')
"
```

Note: the UUID conversion from raw bytes may produce a non-standard UUID
(the hex may be 32+ chars). Use the first 36 characters in the standard
`xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx` format. If the `.glusterfs` link
doesn't exist at the computed path, the gfid link is already gone — just
remove the stale file entry and trigger heal.

## Fix Procedure (Single File)

### Step 1: Stop the affected service

Release file handles so the brick metadata can be modified:

```bash
docker service update --detach <service-name> --replicas 0
```

### Step 2: Remove the stale file from the affected brick

On the brick host that has the `---------T` copy:

```bash
sudo rm -f /mnt/glusterfs/<volume>/brick/<path/to/file>
```

### Step 3: Remove the .glusterfs gfid hardlink

```bash
# Compute the .glusterfs path from the gfid UUID:
GFID=<uuid-from-step-3-above>
GFID_SHORT1=$(echo $GFID | cut -c1-2)
GFID_SHORT2=$(echo $GFID | cut -c3-4)
GLUSTERFS_LINK="/mnt/glusterfs/<volume>/brick/.glusterfs/${GFID_SHORT1}/${GFID_SHORT2}/${GFID}"

sudo rm -f "$GLUSTERFS_LINK"
```

If the `.glusterfs` link doesn't exist (already cleaned), skip this step.

### Step 4: Trigger full heal

```bash
sudo gluster volume heal <volume> full
```

Wait 10-15 seconds, then verify the file was recreated from the good brick:

```bash
# On the FUSE mount (should now be readable):
ls -la /mnt/glusterfs/<volume>/<path/to/file>
cat /mnt/glusterfs/<volume>/<path/to/file> | head -5

# On the previously-stale brick (should now have real content):
sudo ls -la /mnt/glusterfs/<volume>/brick/<path/to/file>
```

If the file reappears as a 0-byte `T` link, the gfid is still in the
directory's xattr index. Remount the FUSE client to flush the inode cache:

```bash
sudo umount /mnt/<mount-point> || sudo umount -l /mnt/<mount-point>
sudo mount -a
sleep 3
```

Then trigger heal again. The file should now heal correctly from the good
brick.

### Step 5: Restart the service

```bash
docker service update --detach <service-name> --replicas 1
```

Verify the service starts cleanly and the file is accessible from inside
the container.

## Bulk Stale File Handle Resolution

When dozens or hundreds of files have stale handles (mass split-brain):

### 1. Set favorite-child-policy to resolve split-brain automatically

```bash
sudo gluster volume set <volume> cluster.favorite-child-policy mtime
# Options: size, mtime, ctime, majority, none
# mtime picks the brick with the latest modification time (usually the good copy)
```

### 2. Trigger full heal

```bash
sudo gluster volume heal <volume> full
```

### 3. For files that remain stale (gfid link corruption)

Use a script to find all stale files in a directory, remove them from the
affected brick, and trigger heal:

```bash
#!/bin/bash
BRICK="/mnt/glusterfs/<volume>/brick"
TARGET_DIR="/mnt/<mount-point>/<subdir>"

STALE_FILES=()
while IFS= read -r f; do
    if ! ls -la "$f" 2>/dev/null >/dev/null; then
        STALE_FILES+=("$f")
    fi
done < <(find "$TARGET_DIR" -type f 2>/dev/null)

echo "Found ${#STALE_FILES[@]} stale files"

for f in "${STALE_FILES[@]}"; do
    REL="${f#/mnt/<mount-point>}"
    sudo rm -f "$BRICK/$REL"
    # Also remove .glusterfs gfid link if needed (see single-file procedure)
done

sudo gluster volume heal <volume> full
```

### 4. Check heal progress

```bash
sudo gluster volume heal <volume> info summary
# Watch "Number of entries in split-brain" decrease
```

## Pitfalls

- **`gluster volume heal ... split-brain source-brick` fails on stale files**:
  The command requires a valid file path, but the stale file handle causes
  `Lookup failed on <path>: Stale file handle`. You must remove the stale
  entry from the brick directly and let heal recreate it.
- **File reappears as stale after removal**: The FUSE client has the stale
  gfid cached in its inode table. Remount the FUSE mount to flush the cache,
  then heal again.
- **`.glusterfs` path computation**: The gfid UUID is split into first 2
  chars / next 2 chars / full UUID. If the gfid has an odd hex conversion
  (more than 36 chars), the `.glusterfs` link may not exist — the corruption
  already removed it. Just delete the stale file entry.
- **Split-brain count may not decrease immediately**: After setting
  `favorite-child-policy`, the heal daemon processes entries asynchronously.
  Wait several minutes and re-check `heal info summary`.
- **GlusterFS 2x2 distributed-replicate topology**: With 4 bricks in 2
  replica pairs, split-brain can occur in one pair while the other is healthy.
  The stale file may only affect one of the two replica pairs, so the file
  is accessible through one pair but not the other — FUSE returns ESTALE
  because it gets conflicting responses.
- **autofs mounts**: If the GlusterFS mount is managed by autofs
  (`systemd-1 on /mnt/... type autofs`), `umount` may fail. Use
  `sudo umount -l` (lazy unmount) followed by `sudo mount -a`.

## When to Use This vs Other GlusterFS Fixes

- **This procedure**: Specific files return "Stale file handle" through FUSE
  mount, caused by corrupt gfid links on one brick (often after split-brain).
- **glusterfs-peer-rejection-recovery.md**: Peers reject each other after
  reboot, volume metadata checksums mismatch, volume needs full recreation.
- **glusterfs-postgresql-startup-fix.md**: GlusterFS mounts fine but a
  bundled database (PostgreSQL/MySQL) fails to start due to lock files or
  stale PID files on the mount.