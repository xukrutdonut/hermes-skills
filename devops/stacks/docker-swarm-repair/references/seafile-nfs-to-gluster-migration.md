# Seafile NFS-to-GlusterFS Migration

## Context

Seafile on the RPi5 Docker Swarm (.105 manager, .193 NAS, .80 hailo) was
running with NFS bind mounts to .193 for both its database and file storage.
A transient NFS blip on 2026-09-29 caused all three Seafile containers to
fail with "no such device" / "invalid mount config" errors. The Swarm
itself was fine (all 3 nodes Ready/Active), but the NFS dependency made
Seafile fragile.

## Diagnostic Transcript

### Symptom: Seafile containers failing to start

```
docker service ps seafile_seafile --no-trunc
# Error: "failed to mount local volume: no such device"
# Error: "invalid mount config: no such device"
```

### Root cause discovery: GlusterFS mount not active on .105

```bash
# .105 had a fstab entry for GlusterFS but the mount was NOT active:
mount | grep swarm-gluster     # empty output - NOT mounted
stat /mnt/swarm-gluster        # Device: 179,2 (mmcblk0p2 = root filesystem!)
df -h /mnt/swarm-gluster       # 57G (SD card size, not 938G Gluster volume)
ls /mnt/swarm-gluster/swarm-storage/  # empty - it's just a local dir
```

The fstab entry existed but the systemd mount unit
`mnt-swarm\x2dgluster.mount` was not being triggered on boot. The
`/mnt/swarm-gluster` path was an empty directory on the root filesystem,
not the Gluster FUSE mount. This meant services couldn't use GlusterFS even
though the volume was healthy and `glusterd` was running.

### Fix: Manual remount

```bash
sudo mount -t glusterfs localhost:/gv0 /mnt/swarm-gluster
ls /mnt/swarm-gluster/swarm-storage/  # now shows content
```

### Prevention: systemd drop-in for glusterd dependency

```bash
sudo mkdir -p /etc/systemd/system/mnt-swarm\\x2dgluster.mount.d
cat << 'EOF' | sudo tee /etc/systemd/system/mnt-swarm\\x2dgluster.mount.d/10-wait-glusterd.conf
[Unit]
After=glusterd.service
Requires=glusterd.service
EOF
sudo systemctl daemon-reload
```

## Storage Topology Map (RPi5 Swarm)

### .105 (manager/Leader, where services run)
- SSD-fast sda1: 938G ext4 — Docker data-root (`/mnt/ssd-fast/docker`), Gluster brick
- SSD-slow sdb: 916G ext4 — secondary storage
- RAID HDD: 1.8T (`/mnt/raid-hdd-pi-manager`) — manager local HDD
- Gluster mount: `/mnt/swarm-gluster` (when mounted correctly)
- NFS mount: `/mnt/raid-hdd-pi-nas` (from .193, uses x-systemd.automount)

### .193 (NAS)
- RAID-SSD md0: 1.9T (`/mnt/raid-ssd-pi-nas`) — Gluster brick, 29G used
- HDD LVM: 7.2T (`/mnt/raid-hdd-pi-nas`) — bulk NFS export, 4T used (55%)
- Exports NFS to .105 for swarm-storage/

### .80 (hailo)
- SSD sda: 220G — Gluster arbiter brick + Docker data-root

### GlusterFS volume gv0
- Type: Replicate 2+1 (arbiter)
- Bricks: .105:/mnt/ssd-fast (data), .193:/mnt/raid-ssd-pi-nas (data), .80:/mnt/docker-ssd (arbiter)
- Logical size: 938G, 37G used, 863G free
- All 3 peers Online, self-heal OK

## Seafile Component IO Analysis

| Component          | IO Profile           | Latency Sensitive? | Size (current) | Needs Replication? |
|--------------------|----------------------|--------------------|-----------------|---------------------|
| MariaDB (seafile-db) | Random R/W, transactional | YES (very)     | ~389M           | No (single instance) |
| seafile-data/storage | Sequential R/W, large files | Moderate    | ~12M (grows)    | Yes (HA)            |
| seahub-data/thumbnail | Random R/W, small files | Yes           | Small           | No (regenerable)    |
| seafile-data/httptemp | Random R/W, temporary | Yes             | Small           | No (ephemeral)      |
| Logs               | Sequential write     | No                 | Small           | No (ephemeral)      |
| Memcached          | RAM only             | N/A                | 0               | No                  |

## Recommended Architecture

### Before (NFS-based, fragile)
```
.105 (seafile containers)
  ├── seafile      --bind--> /mnt/raid-hdd-pi-nas/swarm-storage/seafile/data  (NFS from .193)
  ├── seafile-db   --bind--> /mnt/raid-hdd-pi-nas/swarm-storage/seafile/db    (NFS from .193)
  └── seafile-memcached (RAM only)
```
Problem: NFS blip -> bind mount source disappears -> Docker "no such device" -> container fails

### After (tiered storage, resilient)
```
.105 (seafile containers)
  ├── seafile      --bind--> /mnt/swarm-gluster/swarm-storage/seafile/data    (GlusterFS, FUSE failover)
  ├── seafile-db   --volume-> /mnt/ssd-fast/docker/volumes/seafile-db/_data   (local SSD, no network)
  └── seafile-memcached (RAM only)
```
Benefits:
- DB on local SSD: no network latency for transactions, no NFS dependency
- File storage on GlusterFS: replicated to .105+.193, FUSE-level failover if .193 down
- Thumbnails/httptemp/logs: local SSD (ephemeral, fast, no replication needed)
- Zero NFS dependencies for Seafile

## Migration Procedure

1. Stop Seafile services: `docker service update --replicas 0 seafile_seafile seafile_seafile-db`
2. Verify GlusterFS is mounted on .105: `mount | grep swarm-gluster`
3. Sync DB from NFS to local SSD:
   ```bash
   rsync -a /mnt/raid-hdd-pi-nas/swarm-storage/seafile/db/ \
            /mnt/ssd-fast/docker/volumes/seafile-db/_data/
   ```
4. Sync file data from NFS to GlusterFS:
   ```bash
   rsync -a /mnt/raid-hdd-pi-nas/swarm-storage/seafile/data/ \
            /mnt/swarm-gluster/swarm-storage/seafile/data/
   ```
5. Update docker-compose/stack file:
   - seafile-db: change bind mount source from NFS path to local SSD docker volume
   - seafile: change bind mount source from NFS path to GlusterFS path
6. Redeploy: `docker stack deploy -c <stack-file> seafile`
7. Verify:
   - HTTP: `curl -sS -o /dev/null -w '%{http_code}' http://localhost:8300/`
   - DB: `docker exec <db-container> mysql -u seafile -p<pass> -e 'SHOW DATABASES;'`
   - File upload test via web UI
8. Keep NFS copy as backup for 1 week; then remove NFS bind mounts from fstab

## Data State at Time of Diagnosis (2026-09-29)

- NFS path (active, in use): `/mnt/raid-hdd-pi-nas/swarm-storage/seafile/data/seafile/seafile-data/` — current data, updated today
- Gluster path (stale, from partial migration): `/mnt/swarm-gluster/swarm-storage/seafile/data/seafile/seafile-data/` — data from Aug/Sep 1, not current
- The Gluster copy was a partial migration that was never completed, which is why Seafile was still running on NFS