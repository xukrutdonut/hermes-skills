# GlusterFS Directory-Level DHT Split-Brain Fix

## Problem Class

An entire directory (not just individual files) becomes invisible or
inaccessible through the GlusterFS FUSE mount, even though:

- The directory exists on some or all bricks at the expected path
- Parent and sibling directories are accessible through FUSE
- All bricks are online (`gluster volume status` shows Online: Y)
- `gluster volume heal` reports no entries pending for that directory

This is distinct from per-file stale file handles (see
glusterfs-stale-file-handle-fix.md) and from peer rejection (see
glusterfs-peer-rejection-recovery.md). The root cause is a **DHT
(Distributed Hash Table) mismatch**: the directory's gfid differs between
replica pairs, and the DHT has mapped the directory name to a subvolume
(replica pair) where the directory was deleted or has a stale gfid.

## Root Cause

In a 2x2 distributed-replicate topology (bricks A/B = replica pair 1,
bricks C/D = replica pair 2), each directory is assigned to one subvolume
by the DHT based on a hash of the directory name. When split-brain occurs:

1. The directory exists on both replica pairs but with **different gfids**
   (different `.glusterfs` hardlink entries).
2. Previous repair attempts may have cleaned the directory from one replica
   pair (the "stale" one) but left it on the other.
3. The DHT hash maps the directory name to the replica pair where it was
   cleaned — so FUSE looks for it there, doesn't find it, and returns
   ENOENT or ESTALE.
4. The directory is visible on bricks in the other replica pair but
   invisible through FUSE because DHT never routes lookups there.

## Symptoms

```
# Directory exists on brick pair 1 (e.g. .101/.102):
$ sudo ls /mnt/glusterfs/volume/brick/path/to/schema/
total 4
-rw-r--r-- 1 root root 1024 ... schema_1.sql

# Directory does NOT exist on brick pair 2 (e.g. .103/.221):
$ sudo ls /mnt/glusterfs/volume/brick/path/to/schema/
ls: cannot access '.../schema/': No such file or directory

# FUSE mount: directory is invisible regardless of which pair has it:
$ ls /mnt/rpi3b-gluster/path/to/schema/
ls: cannot access '.../schema/': No such file or directory

# Heal info shows nothing pending:
$ sudo gluster volume heal <volume> info summary
# Number of entries: 0
```

The key diagnostic: the directory exists on bricks but is invisible through
FUSE. `heal info` shows nothing because GlusterFS doesn't know the
directory is missing from the DHT-assigned subvolume — it was manually
deleted, not lost through a heal-eligible failure.

## Fix Procedure: Clean All Bricks + Recreate via FUSE

The fix is counterintuitive: you must **delete the directory from ALL
bricks** (including the "good" replica pair that has the real content),
remount FUSE to flush the inode/DHT cache, then **recreate the directory
and its contents through the FUSE mount** so GlusterFS assigns a fresh,
consistent gfid and DHT routing.

### Step 1: Back up the directory contents

Copy the real files from the brick that has them to a temp location on
that node (NOT through FUSE):

```bash
# On the node that has the good copy (e.g. .101):
sudo cp -r /mnt/glusterfs/<volume>/brick/path/to/schema /tmp/schema_backup
# Also copy any other affected directories (e.g. lib/)
sudo cp -r /mnt/glusterfs/<volume>/brick/path/to/lib /tmp/lib_backup
```

### Step 2: Stop the affected service

Release all file handles so brick metadata can be modified:

```bash
docker service update --detach <service-name> --replicas 0
```

### Step 3: Delete the directory from ALL bricks

On each brick host, remove the directory and its `.glusterfs` gfid links:

```bash
for node in <brick-ip-1> <brick-ip-2> <brick-ip-3> <brick-ip-4>; do
    ssh arkantu@$node "
        sudo rm -rf /mnt/glusterfs/<volume>/brick/path/to/schema
        sudo rm -rf /mnt/glusterfs/<volume>/brick/path/to/lib
        # Also clean .glusterfs gfid links if they persist
        # (finding them requires getfattr on the parent dir, but
        #  rm -rf on the directory entry usually suffices)
    "
done
```

### Step 4: Remount FUSE to flush DHT/inode cache

This is critical. The FUSE client caches the DHT mapping and inode
attributes. Without a remount, the old stale mapping persists and the
recreated directory may still be invisible.

```bash
# On the node where you'll recreate (typically the service's pinned node):
sudo umount -l /mnt/<mount-point> || sudo umount /mnt/<mount-point>
sleep 3
sudo mount -a
sleep 5
```

If the mount is managed by autofs, use `sudo umount -l` (lazy unmount).

### Step 5: Recreate the directory via FUSE

Create the directory through the FUSE mount so GlusterFS assigns a new gfid
via the DHT to the correct subvolume:

```bash
mkdir -p /mnt/<mount-point>/path/to/schema
mkdir -p /mnt/<mount-point>/path/to/lib

# Copy the backed-up files into the FUSE-created directory:
cp /tmp/schema_backup/* /mnt/<mount-point>/path/to/schema/
cp /tmp/lib_backup/* /mnt/<mount-point>/path/to/lib/
```

### Step 6: Verify on FUSE and on all bricks

```bash
# FUSE mount (should list all files):
ls -la /mnt/<mount-point>/path/to/schema/

# On ALL bricks (DHT should replicate to the assigned pair, then
# replicate within the pair):
for node in <brick-ip-1> <brick-ip-2> <brick-ip-3> <brick-ip-4>; do
    ssh arkantu@$node "sudo ls -la /mnt/glusterfs/<volume>/brick/path/to/schema/"
done
```

The directory should appear on the DHT-assigned replica pair with real
content (not `T` sparse links). The other pair may not have it (DHT only
places directories on one subvolume) — this is normal.

### Step 7: Restart the service

```bash
docker service update --detach <service-name> --replicas 1
# Or with --force if replicas was already 1:
docker service update --detach <service-name> --force
```

Wait for the service to initialize (may take 3-5 minutes on GlusterFS due
to slow I/O), then verify:

```bash
docker service ps <service-name> --no-trunc | head -5
docker inspect <container-id> --format '{{.State.Health.Status}}'
docker logs <container-id> 2>&1 | tail -30
```

## When to Use This vs Other GlusterFS Fixes

- **This procedure**: An entire directory is invisible through FUSE but
  exists on some bricks. DHT maps the directory to a subvolume where it
  was deleted or has a stale gfid. The fix requires cleaning ALL bricks +
  FUSE remount + recreate via FUSE.
- **glusterfs-stale-file-handle-fix.md**: Individual files return "Stale
  file handle" but the directory is visible. Fix: remove the stale file
  from the affected brick, trigger heal.
- **glusterfs-peer-rejection-recovery.md**: Peers reject each other after
  reboot, volume metadata mismatches.
- **glusterfs-postgresql-startup-fix.md**: GlusterFS mounts fine but a
  bundled database fails to start due to lock/PID files.

## Pitfalls

- **Don't just clean the "stale" replica pair**: If the DHT maps the
  directory to the pair you cleaned, FUSE will never find it. You must
  clean ALL bricks and recreate via FUSE so DHT assigns the directory
  to the correct subvolume with a fresh gfid.
- **FUSE remount is mandatory**: Without remounting, the FUSE client
  caches the old DHT mapping and stale inodes. The recreated directory
  may still be invisible. Always `umount -l` + `mount -a` between
  cleaning bricks and recreating.
- **Don't recreate via brick paths**: Creating files directly on brick
  paths bypasses the FUSE/DHT layer and can create new gfid
  inconsistencies. Always recreate through the FUSE mount.
- **Verify heal after recreate**: Run `gluster volume heal <volume> full`
  after recreating to ensure the new directory replicates correctly
  within its replica pair.
- **Service may take long to initialize on GlusterFS**: Guacamole with
  embedded PostgreSQL on GlusterFS can take 3-5 minutes for the first
  boot. Wait for health status to transition from "starting" to "healthy"
  before declaring success.
- **Placement constraints + GlusterFS**: If a service is pinned to a
  specific node and GlusterFS has split-brain, the service may fail to
  start on that node even though it would work on another. Fix the
  GlusterFS issue first, then verify the service starts on the pinned
  node. Use `docker service update --constraint-add
  node.hostname==<target>` to pin the service.

## Session Context (Guacamole on rpi3b cluster, 2026-09-01)

- Cluster: 4x Raspberry Pi 3B (.101, .102, .103, .221) with GlusterFS
  2x2 distributed-replicate volume `rpi3b-volume`
- Service: `security-stack-rpi3b_guacamole` (flcontainers/guacamole with
  custom `:glusterfs-fix` image from previous PostgreSQL startup fix)
- Issue: After moving the service to .101 (placement constraint), the
  guacamole/schema/ and guacamole/lib/ directories were invisible through
  FUSE on .101 because DHT mapped them to the .103/.221 replica pair
  where they had been cleaned during a previous stale-file-handle repair.
- Fix: Cleaned schema/ and lib/ from all 4 bricks, remounted FUSE on
  .101, recreated both directories via FUSE with backed-up contents,
  restarted the service. Guacamole initialized successfully (PostgreSQL,
  Tomcat, guacd all RUNNING, health=healthy).
- Also fixed: image reference in stack file changed from
  192.168.0.105:5555 (unreachable rpi5 registry) to
  192.168.0.101:5555 (local rpi3b registry). Placement constraint
  `node.hostname==rpi3b-1` added to stack file for persistence.