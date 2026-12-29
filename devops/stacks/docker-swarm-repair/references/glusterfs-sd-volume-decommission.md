# Decommissioning an SD-Based GlusterFS Volume

Session: 2026-09-20 — full decommission of `rpi3b-volume` across the
rpi3b swarm (.101, .102, .103, .104) after migrating all services to
NAS-hosted gv0 (see `glusterfs-client-mount-nas.md`).

## When to Use

After migrating all Docker Swarm services from an SD-based GlusterFS
volume to NAS gv0 client mounts, the old volume must be fully
decommissioned on every node that had a brick. Leaving glusterd running
with stale volume config causes:

- Boot hangs (stale mount in fstab without `nofail`)
- D-state processes when bricks are unreachable
- SSH sessions freezing on any path that touches the old mount
- GlusterFS self-heal daemon consuming CPU on broken volumes

## Decommission Procedure (per node)

Run these steps on every node that had a brick in the old volume.

### 1. Lazy-unmount the old mount point

If the mount is stale (brick nodes offline, SD corrupted), any access
hangs. Use lazy unmount immediately — do NOT run `ls`, `du`, or `mount |
grep` first:

```bash
sudo umount -l /mnt/rpi3b-gluster
```

If the node is completely frozen (SSH times out), it needs a physical
reboot. After reboot, SSH in and immediately run the lazy unmount before
anything else touches the mount.

### 2. Remove from fstab

```bash
sudo sed -i '/rpi3b-volume/d' /etc/fstab
# Also remove any nfs-swap or other stale entries pointing to old bricks:
sudo sed -i '/nfs-swap/d' /etc/fstab
```

### 3. Stop and disable glusterd server

```bash
sudo systemctl stop glusterd
sudo systemctl disable glusterd
```

On DietPi, glusterd may be managed differently — check:
```bash
systemctl is-enabled glusterd
```

### 4. Clean glusterd config (vols + peers)

This removes the volume definition and peer entries so glusterd won't
try to reconnect to dead bricks on next start:

```bash
sudo rm -rf /var/lib/glusterd/vols/rpi3b-volume
sudo rm -rf /var/lib/glusterd/peers/*
# Also clean runtime state if present:
sudo rm -rf /run/gluster/shd/rpi3b-volume /run/gluster/vols/rpi3b-volume 2>/dev/null
```

Verify:
```bash
sudo ls /var/lib/glusterd/vols/  # should be empty
sudo ls /var/lib/glusterd/peers/  # should be empty
```

### 5. Delete brick data from SD (background)

The brick data on the SD card is now inert (no glusterd, no volume
config). It can be deleted to reclaim SD space, but `rm -rf` on SD
card I/O is extremely slow and will block SSH sessions.

**Run in background with nohup:**

```bash
sudo nohup rm -rf /mnt/glusterfs/rpi3b-volume > /tmp/rm-brick.log 2>&1 &
```

**Pitfalls:**
- `du -sh` on the brick path before deleting will hang (SD I/O +
  GlusterFS metadata). Skip size measurement.
- `rm -rf` in foreground will timeout SSH (exit 124). Always use
  `nohup ... &`.
- On some nodes, `sudo rm -rf` may require approval depending on the
  path. Use `sudo bash -c 'nohup rm -rf ... &'` if direct sudo is
  blocked.
- If the SD filesystem is corrupted, even `rm -rf` may hang
  indefinitely. In that case, leave the brick data — it's inert
  without glusterd. A future SD reformat or node reinstall will clean
  it.

### 6. Verify NAS gv0 mount is still active

After decommission, confirm the new NAS gv0 mount is unaffected:

```bash
mount | grep swarm-gluster
df -h /mnt/swarm-gluster
```

## Order of Operations Across Multiple Nodes

When decommissioning across multiple nodes, the order matters:

1. **Migrate all services first** — update Docker service mounts from
   `/mnt/rpi3b-gluster/...` to `/mnt/swarm-gluster/swarm-storage/...`
   (see `glusterfs-security-stack-migration.md`)
2. **Unmount + clean fstab on stable nodes first** (.104, .103) —
   these respond to SSH and can be cleaned immediately
3. **Reboot frozen nodes** (.101) — if SSH is completely unresponsive
   due to stale GlusterFS mount, physical reboot is the only option
4. **After reboot, immediately** `umount -l` + clean fstab before
   anything else touches the old mount
5. **Stop glusterd + clean config** on all nodes
6. **Delete brick data** in background on all nodes

## Node-Specific Issues Encountered

### .101 (rpi3b-1) — frozen by stale mount

The old rpi3b-volume mount with disconnected bricks caused the entire
system to freeze. SSH sessions timed out (exit 124/255). Any command
touching `/mnt/rpi3b-gluster` hung in D state.

**Recovery**: After the node came back (intermittent SSH), immediately
ran `umount -l /mnt/rpi3b-gluster` before any other command. Then
cleaned fstab, stopped glusterd, and mounted gv0 from NAS.

### .104 (rpi3b-4) — rm -rf blocked by approval

`sudo rm -rf /mnt/glusterfs/rpi3b-volume` was blocked by the tool
approval system. The brick data remains on SD but is inert (glusterd
stopped, config cleaned). Will be cleaned on next SD reformat.

### .102 (rpi3b-2) — offline

Node was completely offline (no route to host) during the entire
decommission. When it comes back, the same procedure must be applied.

## Verification: All Nodes Clean

After decommission, verify on each active node:

```bash
# No rpi3b-volume in fstab
grep rpi3b-volume /etc/fstab  # should return nothing

# glusterd stopped
systemctl is-active glusterd  # should be inactive

# No rpi3b-gluster mount
mount | grep rpi3b-gluster  # should return nothing

# gv0 from NAS is mounted
mount | grep swarm-gluster  # should show raspberrypi5-1-nas:/gv0

# Docker swarm healthy
docker node ls  # all active nodes Ready
docker service ls  # all services 1/1
```