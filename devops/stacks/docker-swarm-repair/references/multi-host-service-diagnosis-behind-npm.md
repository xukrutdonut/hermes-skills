# Multi-Host Service Diagnosis Behind Nginx Proxy Manager

Session: 2026-09-14. Checking whether Seafile was "up" in a homelab where
services are spread across multiple hosts and fronted by Nginx Proxy Manager
(NPM) reverse proxies.

## The Problem

User asked "is Seafile up on 192.168.0.105?" The answer required tracing the
service across three hosts because NPM on .105 obscures where the actual
backend runs.

## Homelab Topology (as discovered)

- **192.168.0.105** (raspberrypi5-2-manager): NPM (docker-compose-app-1,
  ports 80/81/443) + Portainer Agent. Fast SSH. No Seafile container.
- **192.168.0.101** (rpi3b-1): NPM (ports 80/81/443) + Seafile (port 8000).
  Extremely slow SSH (Pi 3B — `docker ps` timed out at 60s).
- **192.168.0.193** (Pi NAS): NFS server. Exports
  `/mnt/raid-hdd-pi-nas` to .105. Seafile data lives at
  `/mnt/raid-hdd-pi-nas/swarm-storage/seafile/` (db/, data/, db-recovered/).

## Diagnostic Technique: Probe via Jump Host

When the target host (.101) is too slow for SSH but a fast host (.105) is
available on the same LAN, SSH into the fast host and curl the slow host's
service ports from there:

```bash
# SSH into the fast intermediate host
sshpass -p 'akelarre' ssh -o PreferredAuthentications=password \
  arkantu@192.168.0.105 '
  # Probe the slow host's service from here
  curl -sS -o /dev/null -w "HTTP %{http_code} time=%{time_total}s\n" \
    --max-time 15 http://192.168.0.101:8000/
'
```

**Why this works**: LAN latency between .105 and .101 is <1ms, so the curl
timeout reflects the service's responsiveness, not network latency. SSH into
.101 itself times out because the Pi 3B can't handle the SSH handshake +
docker CLI under its existing load.

## Key Findings

### Port open != service responding

Python socket connect to .101:8000 succeeded (port OPEN), but curl to
http://192.168.0.101:8000/ timed out after 15s with 0 bytes received. The
TCP listener was alive but the application (Seafile seahub) was not
responding to HTTP requests. This is a "service is hanging" condition —
the container may be running but the process inside is stuck.

### Seafile architecture in this homelab

- Seafile data (MariaDB databases, seafile config, logs) is on NFS:
  `/mnt/raid-hdd-pi-nas/swarm-storage/seafile/`
- The Seafile container runs on .101 (rpi3b-1), not on .105
- Both .105 and .101 run NPM, but neither has a proxy host configured for
  Seafile (NPM returns "Default Site" for all host headers tested)
- Port 8082 (Seafile fileserver) was Connection refused on .101
- Port 8000 (seahub) was open but not responding to HTTP

### NPM SQLite inspection without sqlite3 in the container

The NPM container doesn't have `sqlite3` installed. Copy the DB out and
inspect on the host:

```bash
docker cp docker-compose-app-1:/data/database.sqlite /tmp/npm_db.sqlite
# If sqlite3 is available on the host:
sqlite3 /tmp/npm_db.sqlite 'SELECT domain_names, forward_host, forward_port FROM proxy_host;'
# If not, use strings + grep:
strings /tmp/npm_db.sqlite | grep -iE '\.(local|net|org|com|es|io)' | head -30
```

In this session, the NPM on .105 had NO proxy hosts configured (empty
proxy_host table), confirming Seafile was not proxied through .105.

### NFS share inspection reveals service architecture

When a service container is not running on the expected host, check NFS
mounts for its data directory — this reveals where the service was
originally deployed:

```bash
# On .105, the NFS share from .193 is mounted at /mnt/raid-hdd-pi-nas
ls /mnt/raid-hdd-pi-nas/swarm-storage/seafile/
# -> data/ db/ db-recovered/
ls /mnt/raid-hdd-pi-nas/swarm-storage/seafile/db/
# -> ccnet_db/ seafile_db/ seahub_db/ mysql/ (MariaDB data files)
```

The presence of `db-recovered/` alongside `db/` suggests a past database
recovery operation.

## SSH Access Patterns

- **192.168.0.105** (raspberrypi5-2-manager): `sshpass -p 'akelarre' ssh
  -o PreferredAuthentications=password arkantu@192.168.0.105`. Fast, reliable.
- **192.168.0.101** (rpi3b-1): SSH is extremely slow. `arkantu` user with
  password `akelarre` works for auth but `docker ps` takes >60s. The `pi`
  user does not accept this password. Use .105 as a jump host for HTTP
  probes instead of SSHing into .101 directly.

## Port Scan Quick Reference (homelab)

```bash
# From .105, scan .101's common service ports
python3 -c "
import socket
for port in [80, 443, 81, 8000, 8082, 9000, 9443]:
    s = socket.socket(); s.settimeout(3)
    try: s.connect(('192.168.0.101', port)); print(f'{port}: OPEN')
    except Exception as e: print(f'{port}: {e}')
    s.close()
"
```

| Port | .105 | .101 | Service |
|------|------|------|---------|
| 80   | OPEN (NPM) | OPEN (NPM) | Nginx Proxy Manager |
| 81   | OPEN (NPM admin) | OPEN (NPM admin) | NPM admin panel |
| 443  | OPEN (NPM) | OPEN (not responding TLS) | NPM HTTPS |
| 8000 | closed | OPEN (not responding HTTP) | Seafile seahub |
| 8082 | closed | closed | Seafile fileserver |
| 9001 | OPEN (Portainer agent) | ? | Portainer agent |