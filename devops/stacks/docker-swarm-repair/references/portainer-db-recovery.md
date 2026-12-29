# Portainer DB Recovery and Data Migration

Session: 2026-09-21. Portainer server on rpi3b-1 (192.168.0.101) lost its
database when GlusterFS unmounted, and needed full recovery + data migration
to a new GlusterFS mount point.

## Problem

Portainer was running with a bind mount to `/mnt/rpi3b-gluster/portainer/data`.
This path was supposed to be a GlusterFS mount but GlusterFS had been
reconfigured to mount at `/mnt/swarm-gluster` instead. The old mount point
became a local empty directory. When Portainer restarted, it found no
`portainer.db` and created a fresh empty one, entering "initial setup" mode.

The logs showed:
```
failed opening store | error="open /data/portainer.db: input/output error"
```
(failed I/O because the GlusterFS backing was gone), followed by creation of
a new empty DB on the next restart.

## Recovery procedure

### 1. Locate the original DB in Docker volumes

The original DB (4MB, dated Aug 7) survived inside the Docker named volume
`portainer_data` at:
```
/var/lib/docker/volumes/portainer_data/_data/portainer.db
```
This volume was from the original Portainer deployment (before the bind mount
to GlusterFS was added). Docker never deletes named volumes, so the data
persisted even after the container was recreated.

```bash
sudo ls -la /var/lib/docker/volumes/portainer_data/_data/portainer.db
```

### 2. Stop Portainer and back up the empty DB

```bash
docker stop portainer
sudo cp /mnt/swarm-gluster/portainer/data/portainer.db \
       /mnt/swarm-gluster/portainer/data/portainer.db.empty-backup
```

### 3. Copy the original DB to the new bind mount location

```bash
sudo cp /var/lib/docker/volumes/portainer_data/_data/portainer.db \
        /mnt/swarm-gluster/portainer/data/portainer.db
```

### 4. Restart Portainer — it will migrate the DB

Portainer auto-migrates the DB schema on startup. In this case it migrated
v2.39.5 → v2.39.6 and recognized all 3 existing environments (IDs 3, 4, 6).

```bash
docker start portainer
# Verify
curl -sk https://localhost:9443/api/status
```

### 5. Reset admin password (if needed)

The recovered DB had the original password hash, but if the password is
unknown or has been changed, reset it via boltdb direct edit (see the
"Portainer admin password reset" section in
`references/portainer-agent-management.md`).

**Pitfall**: The password reset may not persist across Portainer restarts if
the `encryption_key` file is missing from the data directory. Portainer 2.39.x
logs "proceeding without encryption key" and may invalidate credentials on
post-init. If this happens, the most reliable fix is to delete the admin user
from the boltdb `users` bucket and let Portainer recreate it with
`--admin-password-file` on next startup (since `--admin-password-file` only
works when no admin user exists).

### 6. Recreate the Portainer container with the correct bind mount

If the container was originally created with the old bind mount path, it needs
to be recreated with the new path:

```bash
docker stop portainer
docker rm portainer
docker run -d \
  --name portainer \
  -p 9443:9443 -p 9000:9000 -p 8000:8000 \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v /mnt/swarm-gluster/portainer/data:/data \
  --restart=always \
  portainer/portainer-ce:2.39.6
```

### 7. Tag and push the image to the local registry

Save the Portainer image in the local registry for future deployments:

```bash
docker tag portainer/portainer-ce:2.39.6 192.168.0.101:5555/portainer-ce:2.39.6
docker tag portainer/portainer-ce:2.39.6 192.168.0.101:5555/portainer-ce:latest
docker push 192.168.0.101:5555/portainer-ce:2.39.6
docker push 192.168.0.101:5555/portainer-ce:latest

# Verify
curl -s http://192.168.0.101:5555/v2/portainer-ce/tags/list
# Should return: {"name":"portainer-ce","tags":["2.39.6","latest"]}
```

The registry at `192.168.0.101:5555` is HTTP (insecure) — the daemon.json
already has it in `insecure-registries`. Do NOT use
`raspberrypi5-1-nas:5555` as the registry address — that hostname resolves to
192.168.0.193 where no registry runs.

## Cleaning up obsolete GlusterFS directories

After migrating Portainer data to `/mnt/swarm-gluster`, the old
`/mnt/rpi3b-gluster` directory (now a local dir, not a GlusterFS mount) can be
deleted. Before deleting:

1. Verify no running containers or swarm services reference the old path:
   ```bash
   docker inspect --format '{{json .Mounts}}' $(docker ps -q) | grep rpi3b-gluster
   docker service inspect --format '{{json .Spec.TaskTemplate.ContainerSpec.Mounts}}' \
     $(docker service ls -q) | grep rpi3b-gluster
   ```

2. Verify fstab no longer references the old mount point.

3. Delete the directory:
   ```bash
   sudo rm -rf /mnt/rpi3b-gluster
   ```

4. Also check for other stale GlusterFS directories (e.g. `/mnt/glusterfs`)
   that may be empty leftover mount points from previous configurations.

## Diagnosing Portainer endpoints via API

To check which endpoints are up/down from the Portainer server host:

```bash
TOKEN=$(curl -sk -X POST https://localhost:9443/api/auth \
  -H "Content-Type: application/json" \
  -d '{"Username":"arkantu","Password":"akelarre"}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['jwt'])")

curl -sk https://localhost:9443/api/endpoints \
  -H "Authorization: Bearer $TOKEN" \
  | python3 -c "
import sys,json
data=json.load(sys.stdin)
for e in data:
    snap = e.get('Snapshots',[{}])[0] if e.get('Snapshots') else {}
    print(f'ID={e[\"Id\"]} Name={e[\"Name\"]} Status={e.get(\"Status\",1)} URL={e[\"URL\"]} TLS={e.get(\"TLS\",False)} Snap={\"yes\" if snap else \"no\"}')
"
```

Status 1 = up, 2 = down. A missing snapshot (`Snap=no`) means the agent is
reachable but Portainer hasn't collected Docker info yet — force a snapshot
with `POST /api/endpoints/<id>/snapshot`.

## Key takeaways

- Docker named volumes persist even after container recreation — always check
  `/var/lib/docker/volumes/<name>/_data/` for original data before assuming
  it's lost.
- Portainer auto-migrates DB schemas on startup — a v2.39.5 DB works fine on
  a v2.39.6 server.
- When GlusterFS mount points change, all containers with bind mounts to the
  old path must be recreated with the new path.
- The registry at `192.168.0.101:5555` is the correct registry for this
  homelab (swarm service `security-stack-rpi3b_registry`). Do NOT use
  `raspberrypi5-1-nas:5555`.