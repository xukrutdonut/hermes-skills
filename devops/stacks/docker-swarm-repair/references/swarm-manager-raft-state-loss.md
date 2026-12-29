# Swarm Manager Raft State Loss After Data-Root Migration

Session: 2026-09-14. The 3-node Docker Swarm cluster was found broken:
manager node had Swarm inactive, both workers orphaned.

## Cluster topology

| Node | IP | Hostname | Role | Docker |
|------|-----|----------|------|--------|
| .105 | 192.168.0.105 | raspberrypi5-2-manager | Manager (was) | 29.7.2 |
| .193 | 192.168.0.193 | raspberrypi5-1-nas | Worker | 29.6.2 |
| .80 | 192.168.0.80 | raspberrypi5-4-hailo | Worker | — |

## Symptom

User asked to "revisa docker swarm" during a routine storage audit.
From .193 (worker): `docker node ls` → "This node is not a swarm
manager." From .105 (expected manager): same error, Swarm: inactive.

## Diagnostic pattern: check all 3 nodes in parallel

When the swarm appears broken, SSH into each node and check swarm state
simultaneously:

```bash
# On each node:
docker info 2>&1 | grep -A8 'Swarm'
```

Three possible states observed:
- **Manager**: `Swarm: inactive` — manager lost its raft state entirely.
- **Worker (pending)**: `Swarm: pending`, `Is Manager: false`, `Manager
  Addresses: 192.168.0.105:2377` — worker trying to reconnect to a
  manager that no longer has swarm active.
- **Worker (active but orphaned)**: `Swarm: active`, `Is Manager: false`
  — worker still thinks it's in a swarm but the manager is gone.

## Root cause

The manager's Docker data-root was migrated from `/mnt/raid0/docker` to
`/mnt/raid-hdd-pi-manager/docker` (the SSDs were split from RAID0 into
independent mounts: `/mnt/ssd-slow` and `/mnt/ssd-fast`). The
`/mnt/raid0` mountpoint no longer exists.

The swarm raft state lives at `<data-root>/swarm/`. The new
`/mnt/raid-hdd-pi-manager/docker/swarm/` directory exists but is EMPTY
(only `.` and `..`). The old `/mnt/raid0/docker/swarm/` also exists on
disk but is empty too — the raft data was lost during the migration.

```bash
# New data-root (configured in daemon.json)
sudo ls -la /mnt/raid-hdd-pi-manager/docker/swarm/
# total 8 — EMPTY

# Old data-root (mountpoint not mounted, but dir exists on root fs)
sudo ls -la /mnt/raid0/docker/swarm/
# total 8 — ALSO EMPTY

cat /etc/docker/daemon.json
# {"data-root": "/mnt/raid-hdd-pi-manager/docker", ...}
```

## Key indicators

1. `Swarm: inactive` on the manager (not `pending` or `error` — fully
   inactive means dockerd never initialized swarm).
2. Empty `<data-root>/swarm/` directory — no raft logs, no certificates,
   no join-token file.
3. Workers still reference the manager address in `docker info` output
   (`Manager Addresses: 192.168.0.105:2377`).
4. No `docker swarm inspect` available (command requires swarm to be
   active).
5. `.bash_history` shows `sudo docker swarm init` was run at some point
   (line 1411) — the swarm was originally initialized on this node.

## Recovery procedure (NOT YET EXECUTED in this session)

The user was asked whether to proceed. The recovery steps are:

1. **Workers leave the broken swarm** (on .193 and .80):
   ```bash
   docker swarm leave
   # May need --force if the node still thinks it's active
   ```

2. **Re-initialize swarm on the manager** (.105):
   ```bash
   docker swarm init --advertise-addr 192.168.0.105
   ```

3. **Get join tokens**:
   ```bash
   docker swarm join-token worker
   ```

4. **Workers re-join** (on .193 and .80):
   ```bash
   docker swarm join 192.168.0.105:2377 --token <token>
   ```

5. **Verify**:
   ```bash
   docker node ls  # all 3 nodes should show Ready
   ```

6. **Re-deploy stacks** — any previously deployed stacks will be gone
   since the raft state (which holds service definitions) was lost. Check
   `~/.bash_history` and the production directory
   (`~/produccion/swarm-stacks/`) for stack files to re-deploy with
   `docker stack deploy`.

## Pitfalls

- **Version mismatch**: .105 runs Docker 29.7.2, .193 runs 29.6.2. Minor
  version mismatch is generally fine for swarm, but worth noting.
- **GlusterFS dependency**: The swarm uses GlusterFS
  (`/mnt/swarm-gluster`) for shared storage. GlusterFS was healthy in
  this session (3 bricks online, 0 heal pending), so it survives swarm
  re-init. But services that depend on GlusterFS volumes may need the
  GlusterFS mount to be active before starting.
- **Join tokens are lost**: The old join tokens are gone with the raft
  state. New tokens must be generated after `swarm init`.
- **Stack definitions are lost**: Service/stack definitions live in the
  raft log. Without a backup of the raft state, all `docker stack
  deploy` commands must be re-run from the stack files in
  `~/produccion/swarm-stacks/`.
- **Arbiter brick**: GlusterFS uses .80 (raspberrypi5-4-hailo) as
  arbiter. If .80 leaves GlusterFS peer pool during swarm recovery,
  GlusterFS quorum could be affected. Check `gluster peer status`
  after swarm recovery.