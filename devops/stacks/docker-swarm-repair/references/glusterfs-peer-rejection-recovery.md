# GlusterFS Peer Rejection Recovery (cksum mismatch after reboot)

## Symptoms

- `gluster peer status` shows peers as "Peer Rejected"
- `gluster volume status` fails or shows bricks offline
- Swarm services with GlusterFS mounts fail to start or lose data access
- Logs show: `Brick <host>:<path> - brick failed: peer rejected`

## Root Cause

After a hard reboot or improper shutdown, GlusterFS volume metadata (xattrs, `.glusterfs/` directory, `info/` files) can become inconsistent between nodes. The `glusterd` daemon on each node computes a checksum of the volume info files; if they don't match, peers reject each other.

This is NOT a data loss event — the actual file data in the bricks is intact. Only the GlusterFS metadata layer is corrupted.

## Recovery Procedure

### 1. Stop glusterd on ALL nodes

```bash
# On each node (manager first, then workers):
sudo systemctl stop glusterd
```

### 2. Clean peer files and volume config on ALL nodes

```bash
# Remove stale peer state
sudo rm -rf /var/lib/glusterd/peers/*
sudo rm -rf /var/lib/glusterd/vols/*

# If a volume was previously created, its info dir may persist:
sudo rm -rf /var/lib/glusterd/info/vols/*  # if exists
```

### 3. Clean brick xattrs and metadata

On each brick path (e.g. `/mnt/swarm-gluster/swarm-storage`):

```bash
# Remove GlusterFS extended attributes from the brick root
sudo setfattr -x trusted.gfid /mnt/swarm-gluster/swarm-storage 2>/dev/null || true
sudo setfattr -x trusted.glusterfs.volume-id /mnt/swarm-gluster/swarm-storage 2>/dev/null || true
sudo setfattr -x trusted.glusterfs.mdata /mnt/swarm-gluster/swarm-storage 2>/dev/null || true

# Move the .glusterfs metadata directory aside (do NOT delete — backup)
sudo mv /mnt/swarm-gluster/swarm-storage/.glusterfs /mnt/swarm-gluster/swarm-storage/.glusterfs.old
```

**Pitfall**: If xattrs refuse to be removed with `setfattr -x`, the brick may need to be unmounted and remounted first. Check with `getfattr -d -m trusted /mnt/swarm-gluster/swarm-storage`.

### 4. Start glusterd and re-peer

```bash
# Start glusterd on all nodes
sudo systemctl start glusterd

# From the manager node, probe each peer:
sudo gluster peer probe <worker1-hostname-or-ip>
sudo gluster peer probe <worker2-hostname-or-ip>

# Verify all peers are Connected:
sudo gluster peer status
```

### 5. Recreate the volume

```bash
# Create the volume with the same topology (replica, arbiter, etc.)
# Example: replica 2 arbiter 1
sudo gluster volume create gv0 \
  replica 2 arbiter 1 \
  <manager-host>:/mnt/swarm-gluster/swarm-storage \
  <worker1-host>:/mnt/swarm-gluster/swarm-storage \
  <worker2-host>:/mnt/swarm-gluster/swarm-storage/arbiter \
  force

sudo gluster volume start gv0

# Verify all bricks are online:
sudo gluster volume status
```

### 6. Apply performance options

```bash
sudo gluster volume set gv0 performance.cache-size 256MB
sudo gluster volume set gv0 performance.read-ahead-page-count 4
sudo gluster volume set gv0 performance.io-thread-count 8
sudo gluster volume set gv0 performance.write-behind-window-size 1MB
sudo gluster volume set gv0 performance.stat-prefetch on
sudo gluster volume set gv0 performance.quick-read on
sudo gluster volume set gv0 performance.readdir-ahead on
sudo gluster volume set gv0 cluster.lookup-optimize on
sudo gluster volume set gv0 cluster.readdir-optimize on
```

### 7. Mount on all nodes and update fstab

```bash
# Mount:
sudo mount -t glusterfs <manager-host>:/gv0 /mnt/swarm-gluster

# fstab entry (add to /etc/fstab on each node):
<manager-host>:/gv0  /mnt/swarm-gluster  glusterfs  defaults,_netdev,noatime  0  0
```

### 8. Trigger self-heal and verify data

```bash
# Trigger self-heal
sudo gluster volume heal gv0 full

# Monitor heal progress:
sudo gluster volume heal gv0 info

# Verify the data is accessible:
ls -la /mnt/swarm-gluster/swarm-storage/
```

## Pitfalls

- **Do NOT delete `.glusterfs/` without backing it up**: If something goes wrong, you need it to recover. Rename to `.glusterfs.old` instead.
- **Arbiter brick must be a separate path**: The arbiter brick stores only metadata (hashes), not data. It can be on a smaller partition but must be a distinct directory.
- **Peer probe order matters**: Start glusterd on the target node BEFORE probing it. The probe will hang if glusterd isn't running on the target.
- **Hostname resolution**: `gluster peer probe` uses the hostname you give it. If you probe by IP but the node reports by hostname, peer status will show two entries (one by IP, one by hostname). Always use consistent hostname resolution (check `/etc/hosts` on all nodes).
- **Mount point must exist before fstab**: Ensure `/mnt/swarm-gluster` exists on all nodes before rebooting, or the mount will fail and services won't start.

## When to Use This vs Other GlusterFS Fixes

- **This procedure**: Peers reject each other after reboot, metadata checksums mismatch, volume needs to be recreated from scratch.
- **glusterfs-postgresql-startup-fix.md**: GlusterFS mounts but a service (PostgreSQL) fails to start due to lock files or stale PID files left on the mount.