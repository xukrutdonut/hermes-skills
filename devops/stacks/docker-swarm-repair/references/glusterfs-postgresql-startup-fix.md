# GlusterFS PostgreSQL Startup Fix (Guacamole Pattern)

## Problem Class

Container images that bundle an embedded database (PostgreSQL, MySQL, etc.)
and manage it via a startup script + supervisord can fail to start the
database when the data directory lives on GlusterFS. The failure pattern is:

1. `startup.sh` launches the database temporarily for initialization/migration
2. `startup.sh` sends a graceful stop (`pg_ctl -m fast -w stop`)
3. The stop **times out** on GlusterFS (fsync/lock semantics differ) and the
   database process survives
4. `startup.sh` proceeds to launch `supervisord`, which starts a new database
   process
5. The new process hits **FATAL: pre-existing shared memory block still in
   use** (or a stale `postmaster.pid` lock file) and exits immediately
6. The service appears "Up" but the database is dead; manual intervention
   required

## Symptoms

- Container status: `Up (health: starting)` indefinitely, or `Up` but
  database-dependent features fail
- `docker logs` shows the startup sequence freezing at "Preparing Config
  Folder" or similar, then advancing slowly (GlusterFS I/O)
- Supervisor logs (`/var/log/supervisor/postgres_error.log` inside container)
  show: `FATAL: pre-existing shared memory block (key NNN, ID 0) is still in
  use`
- `ps aux` inside the container shows no postgres processes, or a postgres
  process that exits immediately
- User workaround: manually running `su postgres -c "pg_ctl -D <data> start"`
  inside the container works, but it breaks on every restart

## Fix: Dockerfile Overlay with Patched Startup Scripts

The reliable fix is building a custom image that overlays patched startup
scripts on top of the original image. Do NOT try `docker exec` + `tee` to
patch a running container and then `docker commit` — the scripts written via
`docker exec` may not be persisted correctly in the commit, and the resulting
image can still contain the original unpatched scripts.

### Step 1: Extract and understand the original scripts

```bash
# Find the container's startup script and supervisor config
docker exec <container> cat /startup.sh
docker exec <container> cat /usr/local/bin/_startup.sh
docker exec <container> cat /etc/supervisord.conf
docker exec <container> cat /scripts/postgres/wrapper_supervisor.sh
```

### Step 2: Create patched scripts

**startup.sh** — after the `pg_ctl stop` attempt, ALWAYS clean up residual
processes and shared memory, not just when `postmaster.pid` exists:

```sh
# Stop postgres gracefully (may fail on GlusterFS)
gosu postgres /bin/sh -c 'pg_ctl -D "$PGDATA" -m fast -w stop' 2>/dev/null

# ALWAYS clean up — the stop may have failed silently
kill $PG_PID 2>/dev/null || true
sleep 1
pkill -u postgres -f "postgres" 2>/dev/null || true
sleep 2

# Remove stale lock file
rm -f "$PGDATA/postmaster.pid" 2>/dev/null || true

# Clean up shared memory segments (PostgreSQL IPC)
ipcrm -a 2>/dev/null || true

exec /usr/bin/supervisord -c /etc/supervisord.conf
```

**wrapper_supervisor.sh** — remove stale pid before launching:

```sh
# Remove stale postmaster.pid if it exists
if [ -f "$PGDATA/postmaster.pid" ]; then
  rm -f "$PGDATA/postmaster.pid" 2>/dev/null || true
fi
postgres
```

### Step 3: Build the overlay image on the target node

Build on the node where the service runs (not on a remote build server) to
avoid registry push latency and architecture mismatches:

```bash
mkdir -p /tmp/guac-build
# Write patched scripts and Dockerfile (use base64 over SSH if remote)
cat > /tmp/guac-build/Dockerfile <<'EOF'
FROM flcontainers/guacamole:latest
COPY startup.sh /startup.sh
COPY wrapper_supervisor.sh /scripts/postgres/wrapper_supervisor.sh
RUN chmod +x /startup.sh /scripts/postgres/wrapper_supervisor.sh
EOF

docker build -t flcontainers/guacamole:glusterfs-fix /tmp/guac-build/
```

### Step 4: Update the stack file and redeploy

```yaml
# In the stack file
guacamole:
  image: flcontainers/guacamole:glusterfs-fix
```

```bash
# Deploy (on the node where the service runs)
docker stack deploy -c /path/to/stack.yml security-stack-rpi3b
```

If the service is standalone (not in swarm), use `docker service update`:

```bash
docker service update --force --image flcontainers/guacamole:glusterfs-fix \
  security-stack-rpi3b_guacamole
```

Note: `docker service update` may hang for several minutes on ARM64 SBCs.
Run it in the background (`&`) and poll with `docker ps`.

### Step 5: Verify

Wait 3-5 minutes (startup on GlusterFS is slow), then check:

```bash
# Container health
docker ps --format "{{.Names}}|{{.Status}}" | grep guacamole

# Postgres processes running under supervisord
docker exec <container> ps aux | grep postgres
# Should show: postgres, checkpointer, background writer, walwriter,
# autovacuum launcher, stats collector, logical replication launcher

# Supervisor logs show RUNNING, not exited
docker exec <container> cat /var/log/supervisor/postgres.log
# Look for: "success: postgresql entered RUNNING state"

# No FATAL in error log
docker exec <container> cat /var/log/supervisor/postgres_error.log
# Should NOT contain: "pre-existing shared memory block"
```

**Critical test**: Restart the service (`docker service update --force`)
and confirm PostgreSQL comes back WITHOUT manual intervention. The startup
log should show:
- "Cleaning up residual postgres processes..."
- "Cleanup complete, starting supervisord..."
- "postgresql entered RUNNING state"

## Why docker commit Fails for Script Patches

`docker commit` captures the filesystem state at commit time, but:

1. Files written via `docker exec -i tee <file>` may not be flushed or may
   be written to the container's writable layer at a different path than
   expected
2. The committed image's config (Entrypoint, Cmd, Env) is inherited from
   the original image, not the running container's modifications
3. The commit captures ALL filesystem changes (including log files, temp
   files, database state), making the image dirty and potentially breaking
   the startup sequence on a fresh start

Using a Dockerfile overlay is clean: only the scripts change, the base
image is untouched, and the build is reproducible.

## NFS-to-Bind-Mount Migration (Homer Pattern)

When a stack uses NFS volumes for config data but the NFS server is down or
unreliable, migrate to local bind mounts on the swarm node:

1. Copy config data from the NFS server to the target node:
   ```bash
   rsync -avz arkantu@<nfs-server>:/mnt/.../homer-casa/assets/ \
     /mnt/raid-ssd-pi-manager/swarm-storage/homer-casa/
   ```

2. Restore from backup if the primary config was corrupted during the failed
   NFS read (I/O errors during rsync):
   ```bash
   cp config.yml.backup config.yml
   ```

3. Update the stack file to use bind mounts instead of NFS volumes:
   ```yaml
   # Before (NFS)
   volumes:
     homer-data:
     driver: local
     driver_opts:
       type: nfs
       device: ":/path/on/nfs"
       o: addr=192.168.0.193,rw

   # After (bind mount)
   volumes:
     - /mnt/raid-ssd-pi-manager/swarm-storage/homer-casa:/www/assets
   ```

4. Deploy and verify:
   ```bash
   docker stack deploy -c /path/to/homer-stack.yml homer-casa
   curl -s -o /dev/null -w "%{http_code}" http://<manager-ip>:<port>/
   # Should return 200
   ```