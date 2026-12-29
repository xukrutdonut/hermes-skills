# Swarm-Wide Storage Audit and Tiered Storage Planning

Session: 2026-09-29 — RPi5 swarm (.105 manager, .193 NAS, .80 hailo).
User requested extending NFS-to-GlusterFS migration analysis to ALL
containers/stacks in the swarm, not just Seafile.

## When to Use

- User asks to "reconfigure all containers" or "audit all stacks" for
  storage placement.
- Migrating from NFS-based bind mounts to local SSD / GlusterFS / HDD.
- Planning tiered storage: SSD for DBs/caches, GlusterFS for replicated
  data, HDD for bulk storage.
- Need to inventory all volumes, bind mounts, and compose files across
  all swarm nodes.

## Audit Procedure

### Step 1: Inventory all swarm services and their task placement

```bash
ssh arkantu@<manager-ip> "
  echo '=== STACKS ==='; docker stack ls;
  echo '=== SERVICES ==='; docker service ls --format 'table {{.Name}}\t{{.Replicas}}\t{{.Image}}';
"
```

Then for each service, get task placement and mounts:

```bash
ssh arkantu@<manager-ip> "
  docker service inspect <service> --format '{{json .Spec.TaskTemplate.ContainerSpec.Mounts}}' | python3 -m json.tool;
  docker service ps <service> --no-trunc --format 'table {{.Node}}\t{{.CurrentState}}\t{{.Error}}';
"
```

### Step 2: Inventory all Docker volumes on each node

```bash
for ip in <manager-ip> <nas-ip> <worker-ip>; do
  ssh arkantu@$ip "
    echo '=== VOLUMES ===';
    docker volume ls --format '{{.Name}}';
    echo '=== VOLUME DETAILS ===';
    for v in \$(docker volume ls --format '{{.Name}}'); do
      docker volume inspect \$v --format 'MP={{.Mountpoint}} Driver={{.Driver}}' 2>&1;
    done
  "
done
```

### Step 3: Inventory all bind mounts and NFS dependencies

Check fstab and active mounts on each node:

```bash
for ip in <manager-ip> <nas-ip> <worker-ip>; do
  ssh arkantu@$ip "
    echo '=== FSTAB ==='; cat /etc/fstab | grep -v '^#' | grep -v '^$';
    echo '=== NFS MOUNTS ==='; mount | grep nfs;
    echo '=== GLUSTER MOUNTS ==='; mount | grep gluster;
    echo '=== ALL /mnt MOUNTS ==='; mount | grep '/mnt/' | grep -v 'overlay\|containerd\|shm';
  "
done
```

### Step 4: Locate all compose/stack files

```bash
ssh arkantu@<manager-ip> "find /home/arkantu -maxdepth 4 -name 'docker-compose*' -o -name '*-stack.yml' 2>/dev/null"
# Also check production stack directories:
ssh arkantu@<manager-ip> "ls -la /home/arkantu/produccion/swarm-stacks/ 2>/dev/null"
```

Copy all compose files to local workspace for offline analysis:

```bash
# On the manager node, create a tarball of all stack files
ssh arkantu@<manager-ip> "tar czf /tmp/stacks.tar.gz /home/arkantu/produccion/swarm-stacks/*.yml 2>/dev/null"
scp arkantu@<manager-ip>:/tmp/stacks.tar.gz /tmp/
tar xzf /tmp/stacks.tar.gz -C /tmp/stacks/
```

### Step 5: Parse compose files for volume/mount types

For each compose file, classify every volume as one of:
- **named volume** (Docker-managed, lives under docker data-root)
- **bind mount to local SSD** (e.g. `/mnt/ssd-fast/...`)
- **bind mount to NFS** (e.g. `/mnt/raid-hdd-pi-nas/...` via autofs/NFS)
- **bind mount to GlusterFS** (e.g. `/mnt/swarm-gluster/...`)
- **bind mount to SD card** (e.g. `/home/arkantu/...` on root fs)

```python
import yaml
with open(compose_file) as f:
    doc = yaml.safe_load(f)
for svc_name, svc in doc.get('services', {}).items():
    for vol in svc.get('volumes', []):
        if isinstance(vol, dict):
            src = vol.get('source', '')
            vol_type = vol.get('type', 'volume')
        else:
            parts = vol.split(':')
            src = parts[0]
            vol_type = 'bind' if len(parts) > 1 and '/' in parts[0] else 'volume'
        # Classify...
```

### Step 6: Map storage topology per node

Build a table:

| Node | IP | Docker root | SSD path | SSD free | HDD path | HDD free | Gluster mount | NFS mounts |
|------|-----|-------------|----------|----------|----------|----------|---------------|------------|

And GlusterFS volume details:

```bash
ssh arkantu@<manager-ip> "sudo gluster volume info; sudo gluster volume status"
```

### Step 7: Check for orphaned volumes and duplicate mounts

```bash
# Count volumes per node
ssh arkantu@$ip "docker volume ls --format '{{.Name}}' | wc -l"
# Check for duplicate mount points (same device mounted twice)
ssh arkantu@$ip "mount | grep '/mnt/' | awk '{print \$3}' | sort | uniq -d"
```

Pitfall: `/mnt/raid-hdd-pi-nas` and `/mnt/Espacio-Servidor` on .193 may be
the same LVM device mounted twice — a bind mount that creates a redundant
path. Check with `findmnt -n -o SOURCE /mnt/raid-hdd-pi-nas` and compare.

### Step 8: Classify workloads by IO profile

For each service component, determine:

| IO Type | Description | Best Storage Tier |
|---------|-------------|-------------------|
| Transactional | Random R/W, low latency (DBs) | SSD local |
| Replicated data | File storage needing HA | GlusterFS |
| Bulk storage | Large files, photos, videos | HDD local |
| Cache/ephemeral | RAM or small fast storage | SSD local or RAM |
| Logs | Sequential write | SSD local (cheap) |

### Step 9: Check node labels (needed for placement constraints)

```bash
ssh arkantu@<manager-ip> "
  docker node ls --format '{{.ID}}' | \
  xargs -I{} docker node inspect {} --format '{{.Description.Hostname}}: {{json .Spec.Labels}}'
"
```

If labels are empty, set them before deploying storage-tiered stacks:

```bash
docker node update --label-add storage=ssd <manager-node>
docker node update --label-add storage=ssd <nas-node>
docker node update --label-add storage=hdd <nas-node>
docker node update --label-add role=nas <nas-node>
docker node update --label-add role=manager <manager-node>
docker node update --label-add role=hailo <hailo-node>
```

## Tiered Storage Strategy

### Tier 1: SSD Local (fast, no network dependency)
- MariaDB/PostgreSQL databases
- Redis/memcached (if persisted)
- Application configs
- Logs
- Docker data-root (container layers, named volumes)

### Tier 2: GlusterFS (replicated, FUSE failover)
- Seafile file storage
- Shared application data needing HA
- Any data that should survive a node failure

### Tier 3: HDD Local (.193, bulk storage without NFS)
- Photo/video uploads (Immich, Nextcloud)
- Downloads (JDownloader)
- Backups
- Game servers (large assets)

### Tier 4: HDD Local (.105, manager personal data)
- Manager-specific data not needing replication

## Common Pitfalls During Audit

- **`du -sh` on HDD/NFS paths times out over SSH**: Large HDD directories
  (4T+ used) cause `du` to take minutes. Run `du --max-depth=1` in
  background (`timeout 120 ssh ... "sudo du -sh --max-depth=1 /path/ &"`)
  or skip size verification and use `df` for filesystem-level totals.

- **`docker ps --filter name=<stack>` returns exit 1**: When no containers
  match the filter (the service runs on a different node), Docker returns
  exit 1. This is not an error — it means the service is scheduled
  elsewhere. Check `docker service ps <service>` for the actual node.

- **NFS autofs mounts invisible to `mount | grep nfs`**: autofs mounts
  may not appear in `mount` output until accessed. Check
  `ls /mnt/raid-hdd-pi-nas/` to trigger automount, then re-check
  `mount`.

- **Compose files reference inconsistent paths**: Some stacks use NFS
  paths, others GlusterFS, others local SSD — even within the same
  stack. Each volume must be individually classified; don't assume
  consistency.

- **Background `du` via SSH**: `ssh node "du -sh /path/ &"` does NOT
  work reliably — the SSH session may close before `du` finishes,
  killing the background process. Use `nohup`:
  `ssh node "nohup du -sh /path/ > /tmp/du-result.txt 2>&1 &"`
  then retrieve the result later.

## Output: Storage Reconfiguration Plan

The audit produces:
1. A table of all services with current storage and recommended tier
2. A phased execution plan (fix Gluster mount → set labels → migrate
   per-service → cleanup NFS → cleanup orphans)
3. Updated compose files with consistent path conventions

Example plan structure:
- Phase 0: Fix GlusterFS auto-mount (systemd drop-in for glusterd dependency)
- Phase 1: Set node labels for placement constraints
- Phase 2: Migrate critical services (DBs to SSD, data to Gluster)
- Phase 3: Move standalone containers off SD card
- Phase 4: Remove NFS mounts from fstab
- Phase 5: Update all compose files with consistent paths
- Phase 6: Remove NFS exports
- Phase 7: Clean orphaned volumes