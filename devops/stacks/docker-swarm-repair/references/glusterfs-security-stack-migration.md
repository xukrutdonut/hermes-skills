# GlusterFS Security-Stack Migration: rpi3b-gluster → NAS swarm-gluster

Session: 2026-09-19 — migrating 5 security-stack services from a
broken SD-based GlusterFS volume (rpi3b-volume) to the NAS-hosted
GlusterFS volume (swarm-gluster/gv0), and re-pinning them from
unstable rpi3b-1 (.101) to stable rpi3b-4 (.104).

## Problem

The rpi3b swarm's security-stack had 7 services. 2 were UP (using
local storage), 5 were DOWN because:

1. **GlusterFS rpi3b-volume is broken** — the 4-brick replicate
   volume (bricks on .101, .102, .103, .221) has all bricks offline
   or missing. Only brick .101 appears in `gluster volume status` and
   it's offline. The autofs mount `/mnt/rpi3b-gluster` on .101 is
   stale and hangs on access (D-state processes, SSH freezes).

2. **All 5 down services are pinned to rpi3b-1 (.101)** — the most
   unstable node (Pi 3B, 1GB RAM, 100Mbps Ethernet, kernel 6.18.39,
   mesh ingress broken, DNS issues, crashes under load).

## Service Status Before Migration

| Service | Status | Node | Storage | Data Size |
|---------|--------|------|--------|-----------|
| guacamole | UP | rpi3b-4 | /mnt/dietpi_userdata (local) | — |
| npm | UP | rpi3b-1 | /opt/npm_local (local) | — |
| adguardhome | DOWN | rpi3b-1 | /mnt/rpi3b-gluster (broken) | 4.3M |
| authelia | DOWN | rpi3b-1 | /mnt/rpi3b-gluster (broken) | 36K |
| crowdsec | DOWN | rpi3b-1 | /mnt/rpi3b-gluster (broken) | 8.9M |
| crowdsec-grafana | DOWN | rpi3b-1 | /mnt/rpi3b-gluster (broken) | 24M |
| registry | DOWN | rpi3b-1 | /mnt/rpi3b-gluster (broken) | 9.3G |

## Service Status After Migration

All 7 services verified UP (1/1 replicas):

| Service | After | Node | Storage |
|---------|-------|------|---------|
| guacamole | UP 1/1 | rpi3b-4 | /mnt/dietpi_userdata (local) |
| npm | UP 1/1 | rpi3b-1 | /opt/npm_local (local) |
| adguardhome | UP 1/1 | rpi3b-4 | /mnt/swarm-gluster |
| authelia | UP 1/1 | rpi3b-4 | /mnt/swarm-gluster |
| crowdsec | UP 1/1 | rpi3b-4 | /mnt/swarm-gluster |
| crowdsec-grafana | UP 1/1 | rpi3b-4 | /mnt/swarm-gluster |
| registry | UP 1/1 | rpi3b-4 | /mnt/swarm-gluster |

## Migration Method: docker service update (NOT stack deploy)

These services were created with `docker service create` -- there
was NO compose/stack file. Migration was done via `docker service
update` to change mounts and constraints in-place:

```bash
# For each service:
# 1. Swap mount source
docker service update <service> \
  --mount-rm /mnt/rpi3b-gluster/security-stack/<svc>/<dir> \
  --mount-add type=bind,source=/mnt/swarm-gluster/swarm-storage/<svc>/<dir>,target=/path/in/container

# 2. Swap placement constraint (rm old FIRST, then add new)
docker service update <service> \
  --constraint-rm 'node.hostname==rpi3b-1' \
  --constraint-add 'node.hostname==rpi3b-4'
```

**Pitfall**: `--constraint-rm` must come BEFORE `--constraint-add`.
Having both simultaneously makes the service unschedulable.

**Alternative**: If a stack file exists, `docker stack deploy -c
<stack> <name>` replaces the spec cleanly. But when services were
created with `docker service create`, you must use
`docker service update`.

Migration steps for each of the 5 down services:

1. **Copy data** from the last accessible GlusterFS brick (.221) to
   `/mnt/swarm-gluster/swarm-storage/<service>/`
2. **Update mounts** via `docker service update --mount-rm/--mount-add`
3. **Change placement constraint** (`--constraint-rm` first, then
   `--constraint-add`)
4. **For large images**: `docker pull` on target node first, then
   `docker service update --force`
5. **Verify**: `docker service ps`, HTTP check, logs

## Why rpi3b-4 (.104) as Target

- **Stable**: Leader of the rpi3b swarm, doesn't crash under load
- **swarm-gluster mounted**: NAS GlusterFS gv0 is mounted at
  `/mnt/swarm-gluster` (see `glusterfs-client-mount-nas.md`)
- **Kernel 6.18.50**: BBR available, newer than .101's 6.18.39
- **Guacamole already runs here**: services coexist with guacamole

## Data Copy Procedure

The brick data must be accessed from a node that can still reach
brick .221. The `cp -a` preserves permissions and timestamps:

```bash
# On a node with access to both the old brick and swarm-gluster:
sudo cp -a /mnt/glusterfs/rpi3b-volume/brick/security-stack/<service>/ \
           /mnt/swarm-gluster/swarm-storage/<service>/
```

**Pitfall**: GlusterFS data is root-owned. Use `sudo` for all cp and
ls operations on both source and target.

**Pitfall**: Large copies (registry: 9.3GB) take a long time over
100Mbps Ethernet. The registry copy took ~20+ minutes. Run in
background and poll for completion.

**Pitfall**: Multiple `cp -a` processes running on the same data
(corrupted/duplicate start) cause I/O contention and potential data
corruption. Check for duplicates before starting:
```bash
ps aux | grep "cp -a" | grep -v grep
# If more than one cp for the same source, kill the older one
```

**Pitfall**: `du -sh` on GlusterFS paths is extremely slow and will
timeout over SSH. Only run `du` on the target (swarm-gluster) side,
or skip size verification and rely on file count / key-file presence.

**Pitfall**: Large copies may appear to finish but only partially
complete if the SSH session or terminal timed out. For the
crowdsec-grafana data, the initial copy only got the `plugins/`
directory and missed `grafana.db`. Always verify the copy has key
files (database, config) before proceeding:
```bash
sudo ls -la /mnt/swarm-gluster/swarm-storage/<service>/
# Verify expected files (e.g. grafana.db, *.yml, *.json) are present
```

## Service-Specific Migration Issues

### AdGuardHome -- port conflict + corrupt leases

**Problem 1**: Published ports 67/udp and 68/udp (DHCP) conflict with
`dhclient` running on the host (rpi3b-4). The service enters a restart
loop because it cannot bind port 68.

**Fix**: Remove the DHCP published ports. The router handles DHCP;
AdGuardHome only needs DNS + admin:
```bash
docker service update <service> --publish-rm 67/udp --publish-rm 68/udp
```
If `--publish-rm` doesn't work (service in failed state), remove and
recreate the service without those ports.

**Problem 2**: `leases.json` in `work/data/` may be corrupt (truncated
JSON from the GlusterFS failure), causing AdGuardHome to crash on
startup.

**Fix**: Delete the corrupt file -- AdGuardHome recreates it fresh:
```bash
sudo rm /mnt/swarm-gluster/swarm-storage/adguardhome/work/data/leases.json
```

### Authelia -- auto-generated users_database.yml

**Problem**: When Authelia starts for the first time on the new
storage, it auto-generates `users_database.yml` with the default user
set to `disabled: true`. Login fails silently.

**Fix**: Set `disabled: false`:
```bash
sudo sed -i 's/disabled: true/disabled: false/' \
  /mnt/swarm-gluster/swarm-storage/authelia/users_database.yml
```

### crowdsec-grafana -- image not present on target node

**Problem**: The grafana image (`grafana/grafana-oss:latest`) is not
present on rpi3b-4. `docker service update` enters "Preparing" state
and hangs indefinitely waiting for the image pull, which may silently
fail or timeout on ARM SBCs.

**Fix**: Manually pull the image on the target node BEFORE running
`docker service update`, then force:
```bash
docker pull grafana/grafana-oss:latest
docker service update <service> --force
```

## Stack File Changes

For each service in `security-stack-rpi3b.yml`:

```yaml
# BEFORE
adguardhome:
  image: adguard/adguardhome:latest
  volumes:
    - /mnt/rpi3b-gluster/security-stack/adguardhome/work:/opt/adguardhome/work
    - /mnt/rpi3b-gluster/security-stack/adguardhome/conf:/opt/adguardhome/conf
  deploy:
    placement:
      constraints:
        - node.hostname == rpi3b-1

# AFTER
adguardhome:
  image: adguard/adguardhome:latest
  volumes:
    - /mnt/swarm-gluster/swarm-storage/adguardhome/work:/opt/adguardhome/work
    - /mnt/swarm-gluster/swarm-storage/adguardhome/conf:/opt/adguardhome/conf
  deploy:
    placement:
      constraints:
        - node.hostname == rpi3b-4
```

**Pitfall**: When changing placement constraints via
`docker service update`, use `--constraint-rm` to remove the old
constraint BEFORE adding the new one with `--constraint-add`. Having
both `node.hostname==rpi3b-1` and `node.hostname==rpi3b-4` makes the
service unschedulable. Alternatively, redeploy the whole stack with
`docker stack deploy` which replaces the spec entirely.

## Registry-Specific Notes

The registry (9.3GB) is the largest data set. The copy must preserve
the exact directory structure:

```
registry-data/
└── docker/
    └── registry/
        ├── v2/
        │   ├── blobs/         (layer data, SHA256 shards)
        │   └── repositories/  (manifests + tags)
        └── ...
```

The registry:2 container expects its data at `/var/lib/registry`
by default. The bind mount maps:
```
/mnt/swarm-gluster/swarm-storage/registry-data/docker/registry → /var/lib/registry
```

After migration, verify the registry serves images:
```bash
curl http://<registry-host>:5555/v2/_catalog
curl http://<registry-host>:5555/v2/<image>/tags/list
```

## Post-Migration Verification

For each service:

```bash
# 1. Service is running
docker service ps security-stack-rpi3b_<service> --no-trunc
# State: Running, Node: rpi3b-4

# 2. HTTP check (where applicable)
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' http://192.168.0.104:<port>/

# 3. Logs show no errors
docker service logs security-stack-rpi3b_<service> --tail 20

# 4. Data is accessible inside container
docker exec <container> ls -la /path/to/data
```

## General Pattern: GlusterFS-to-GlusterFS Service Migration

The general pattern for migrating any Docker Swarm service from one
shared storage backend to another:

1. Copy data: `sudo cp -a <old-source>/ <new-target>/`
2. Update mounts via `docker service update --mount-rm/--mount-add`
   (or edit stack file + `docker stack deploy` if compose exists)
3. Update placement constraint: `--constraint-rm` old, then
   `--constraint-add` new
4. For large images: `docker pull` on target node first, then
   `docker service update --force`
5. Verify: replicas 1/1, HTTP probe, logs, in-container data access
6. Clean up: unmount old GlusterFS, remove fstab entry, stop old
   GlusterFS volume

The same pattern applies for GlusterFS -> local bind mount (see
`glusterfs-postgresql-startup-fix.md` "NFS-to-Bind-Mount Migration"
section) and for NFS -> local bind mount.