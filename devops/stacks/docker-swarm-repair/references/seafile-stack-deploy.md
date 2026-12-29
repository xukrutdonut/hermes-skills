# Seafile Stack Deployment and Bind-Mount Repair

Session: 2026-09-14. Deploying a Seafile Docker Swarm stack on a new manager
node (192.168.0.105) after the original host (rpi3b-1/.101) became unresponsive.
Covers: locating stack files, correcting stale bind-mount paths, waiting for
image pulls from a slow registry, and verifying a freshly started Seafile
container from the inside.

## Locating the Stack File

The systemd service `seafile-stack.service` pointed to
`WorkingDirectory=/mnt/raid-hdd-pi-manager/docker-cfg/seafile` with
`ExecStart=/usr/bin/docker stack deploy -c seafile-stack.yml seafile`. That
directory did NOT contain the stack file — it only had `nginx-proxy-manager/`.
The actual stack file was elsewhere:

```bash
# The systemd unit file reveals the intended stack name and deploy command,
# but the WorkingDirectory may be stale. Search the production directory:
find /home/arkantu/produccion -maxdepth 5 -iname "*seafile*" -name "*.yml"
# -> /home/arkantu/produccion/swarm-stacks/seafile-stack.yml
```

**Lesson**: When a systemd docker-stack service is inactive and its
WorkingDirectory is empty/stale, the stack file may have been moved. Search
`/home/arkantu/produccion/swarm-stacks/` (the canonical stack-config
directory in this homelab) or broader `/home/arkantu/produccion/`.

## Correcting Stale Bind-Mount Paths

The stack file had a MariaDB bind mount pointing to a local SSD path that
didn't exist on .105:

```yaml
# BROKEN — path doesn't exist on .105
volumes:
  - type: bind
    source: /mnt/raid-hdd-pi-manager/docker-cfg/seafile/db
    target: /var/lib/mysql
```

The actual MariaDB data files were on NFS at
`/mnt/raid-hdd-pi-nas/swarm-storage/seafile/db/` (containing `ccnet_db/`,
`seafile_db/`, `seahub_db/`, and MariaDB system tables).

Symptom: `docker service ps seafile_seafile-db` showed repeated `Rejected`
tasks with error:
```
"invalid mount config for type \"bind\": bind source path does not exist:
 /mnt/raid-hdd-pi-manager/docker-cfg/seafile/db"
```

Fix: `sed` the stack file in place, then redeploy:

```bash
sed -i 's|/mnt/raid-hdd-pi-manager/docker-cfg/seafile/db|/mnt/raid-hdd-pi-nas/swarm-storage/seafile/db|' \
  /home/arkantu/produccion/swarm-stacks/seafile-stack.yml
cd /home/arkantu/produccion/swarm-stacks && docker stack deploy -c seafile-stack.yml seafile
```

**Lesson**: When migrating a stack to a new node, verify ALL bind-mount
source paths exist on the target node. Data may have moved to NFS or a
different local mount. The `docker service ps` error message names the
exact missing path.

## Image Pull from Slow Registry — "Preparing" State

After `docker stack deploy`, services showed `0/1` replicas with tasks in
`Preparing` state for several minutes. This is normal: Swarm is pulling
images from the private registry (192.168.0.101:5555). On a Pi 5 pulling
a 1.97GB Seafile image + 432MB MariaDB from a Pi 3B registry, this took
~3-4 minutes.

```bash
docker service ps seafile_seafile --no-trunc
# CURRENT STATE: Preparing 25 seconds ago  -> still pulling
# CURRENT STATE: Preparing about a minute ago -> still pulling
# Eventually: CURRENT STATE: Running / Starting
```

Do NOT assume the service is broken during "Preparing". Wait and poll
`docker service ls` until replicas reach `1/1`. Verify the registry is
reachable first:

```bash
curl -sS --max-time 8 http://192.168.0.101:5555/v2/<image>/tags/list
```

## Verifying a Freshly Started Seafile Container

### Container startup takes time

After images are pulled and containers start, Seafile's internal services
(seafile-controller, seaf-server, gunicorn/seahub, seafdav) take ~2 minutes
to initialize. The nginx inside the container starts early but seahub
isn't ready yet. HTTP requests to the published port (8300) will time out
until initialization completes.

The startup log sequence to watch for:
```
Nginx ready
waiting for mysql server to be ready: ...   # seahub waiting for MariaDB
Starting seafile server, please wait ...
Seafile server started
Starting seahub at port 8000 ...
Seahub is started
Done.
```

Only after "Done." does the service respond to HTTP.

### Resolving the right container ID

`docker ps --filter ancestor=<image>` did NOT match the seafile container
because the image reference includes a digest (`@sha256:...`). Use
`docker ps --format` and identify by image name substring:

```bash
docker ps --format '{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Ports}}'
# 4998dc1fa70e  seafile_seafile.1.ivkciejs...  192.168.0.101:5555/seafile-mc:latest@sha256:...  80/tcp
```

**Pitfall**: The first `docker ps -q --filter "name=seafile_seafile"`
matched the DB container (seafile_seafile-**db**), not the app container.
Always check the image column or use a more specific filter.

### Verifying from inside when curl/ss are missing

The Seafile container (based on phusion/baseimage) has `wget` but NOT
`curl` or `ss`. Use `wget` for HTTP checks and `ps aux` for process/listen
verification:

```bash
docker exec <cid> wget -qO- --timeout=5 http://localhost:80/ | head -5
# -> "<!DOCTYPE html><html lang="en"><head><title>Log In - Private Seafile</title>"

docker exec <cid> ps aux | grep -E 'nginx|gunicorn|seaf-server|seafile-controller'
# All processes running = healthy
```

### Verifying from the host via published port

```bash
curl -sS -o /dev/null -w "HTTP %{http_code} | time %{time_total}s\n" \
  --max-time 10 http://127.0.0.1:8300/
# HTTP 302 | time 0.010754s  (redirect to login page — healthy)
```

HTTP 302 is the expected healthy response (redirect to `/accounts/login/`).
A timeout means the container is still initializing or seahub failed to start.

## Seafile Stack Architecture (this homelab)

```
seafile-stack.yml (3 services):
├── seafile-db         MariaDB 10.11
│   bind: /mnt/raid-hdd-pi-nas/swarm-storage/seafile/db -> /var/lib/mysql
│   network: seafile-net
├── seafile-memcached  memcached:1.6-alpine
│   network: seafile-net
└── seafile            seafile-mc:latest (Seafile 11.0.13)
    env: DB_HOST=seafile-db, SEAFILE_SERVER_HOSTNAME=seafile.serviciosylaboratoriodomestico.site
    volume: seafile-data -> /shared (bind to /mnt/raid-hdd-pi-nas/swarm-storage/seafile/data)
    ports: 8300->80 (nginx), 8301->8080 (seafdav), 8302->8082 (fileserver)
    network: seafile-net + ingress
```

Domain: `seafile.serviciosylaboratoriodomestico.site`
NPM on .105 has NO proxy host for this domain — Seafile is accessible via
IP:8300 directly but NOT via the domain name. Configuring the NPM proxy host
is a pending task.

## systemd Service for Auto-Start

The stack has a systemd unit at `/etc/systemd/system/seafile-stack.service`:

```ini
[Unit]
Description=Seafile Docker Stack
After=docker.service
Requires=docker.service
PartOf=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/home/arkantu/produccion/swarm-stacks
EnvironmentFile=/path/to/.env
ExecStart=/usr/bin/docker stack deploy -c seafile-stack.yml seafile
ExecStop=/usr/bin/docker stack rm seafile

[Install]
WantedBy=multi-user.target
```

Note: The service was `disabled` and `inactive`. To enable auto-start on boot:
`sudo systemctl enable seafile-stack.service`. The WorkingDirectory in the
unit file should match where the actual stack file lives.