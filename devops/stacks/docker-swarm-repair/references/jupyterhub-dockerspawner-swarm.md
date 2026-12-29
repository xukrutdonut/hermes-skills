# JupyterHub DockerSpawner on Docker Swarm

Session: 2026-09-19 — deploying JupyterHub + JupyterLab for an IA
neuropediatras course on rpi5-manager (.105, Debian 13 trixie,
ARM64, Docker Swarm manager).

## Architecture

```
rpi5-manager (.105)
  └─ Docker Swarm service: virtualization-stack_jupyterhub
       ├─ Image: jupyterhub-custom:latest (custom build)
       ├─ Port: 8001 (host) → 8000 (container)
       ├─ Volume: docker.sock → /var/run/docker.sock
       └─ Volume: /mnt/ssd-fast/.../jupyterhub/data → /data
           └─ DockerSpawner spawns per-user containers:
                └─ jupyter/scipy-notebook:latest (ARM64)
```

JupyterHub runs as a Swarm service. DockerSpawner uses the mounted
Docker socket to spawn per-user JupyterLab containers as standalone
Docker containers (NOT Swarm services). This works on a Swarm
manager — DockerSpawner talks to the local Docker daemon directly.

## Why a Custom Image Is Needed

The base `jupyterhub/jupyterhub:latest` image does NOT include:
- `dockerspawner` (needed to spawn per-user containers)
- `jupyterhub-dummyauthenticator` (needed for simple any-user/pass
  auth, useful for courses/workshops)

These must be pip-installed on top of the base image.

## Custom Dockerfile

```dockerfile
# Dockerfile.jupyterhub
FROM jupyterhub/jupyterhub:latest

# Install DockerSpawner + DummyAuthenticator
RUN pip install --no-cache-dir \
    dockerspawner \
    jupyterhub-dummyauthenticator

# Copy config
COPY jupyterhub_config.py /srv/jupyterhub/jupyterhub_config.py

CMD ["jupyterhub", "-f", "/srv/jupyterhub/jupyterhub_config.py"]
```

Build on the target node (ARM64):
```bash
docker build -t jupyterhub-custom:latest -f Dockerfile.jupyterhub .
```

**Pitfall**: Build on the target node (or use buildx with
`--platform linux/arm64`) to avoid architecture mismatch. The
jupyterhub base image is multi-arch but pip packages must match.

## jupyterhub_config.py

```python
# jupyterhub_config.py — DockerSpawner for course/workshop deployment

import os

c = get_config()  # noqa

# --- Authentication ---
# DummyAuthenticator: accepts any username + any password.
# For production, replace with e.g. FirstUseAuthenticator or LDAP.
c.JupyterHub.authenticator_class = 'dummyauthenticator.DummyAuthenticator'

# --- Spawner: DockerSpawner ---
c.JupyterHub.spawner_class = 'dockerspawner.DockerSpawner'

# Per-user container image
c.DockerSpawner.image = 'jupyter/scipy-notebook:latest'

# Docker socket (mounted into JupyterHub container)
c.DockerSpawner.docker_host = 'unix://var/run/docker.sock'

# Network for spawned containers
c.DockerSpawner.network_name = 'bridge'

# Per-user workspace: bind mount from host
c.DockerSpawner.volumes = {
    'jupyterhub-user-{username}': '/home/jovyan/work'
}

# Container lifecycle
c.DockerSpawner.remove = True  # remove container on stop
c.DockerSpawner.start_timeout = 120  # ARM64 pulls are slow

# Resources
c.DockerSpawner.mem_limit = '4G'
c.DockerSpawner.cpu_limit = 2.0

# --- Database ---
# CRITICAL: use absolute path (4 slashes) — see pitfall below
c.JupyterHub.db_url = 'sqlite:////data/jupyterhub.sqlite'

# --- Network ---
c.JupyterHub.ip = '0.0.0.0'
c.JupyterHub.port = 8000

# --- Logging ---
c.JupyterHub.log_level = 'INFO'
```

## docker-compose.yml (Swarm Stack)

```yaml
version: "3.8"

services:
  jupyterhub:
    image: jupyterhub-custom:latest
    ports:
      - "8001:8000"
    volumes:
      - /mnt/ssd-fast/virtualization-stack/jupyterhub/data:/data
      - /var/run/docker.sock:/var/run/docker.sock
    deploy:
      replicas: 1
      placement:
        constraints:
          - node.hostname == raspberrypi5-2-manager
    environment:
      - DOCKER_HOST=unix://var/run/docker.sock

networks:
  default:
    driver: overlay
    attachable: true   # REQUIRED for DockerSpawner standalone containers
```

**Pitfall**: The Docker socket mount is `/var/run/docker.sock:/var/run/docker.sock`
(not `unix://...` — that's the Python docker-py format, not the
compose volume format).

## Deploy

```bash
# Create directories on target node
ssh arkantu@192.168.0.105 "sudo mkdir -p /mnt/ssd-fast/virtualization-stack/jupyterhub/{data,work,custom}"

# Copy config files (use cat|ssh pipe — scp may fail without sftp-server)
cat jupyterhub_config.py | ssh arkantu@192.168.0.105 'cat > /mnt/ssd-fast/virtualization-stack/jupyterhub_config.py'
cat docker-compose.yml | ssh arkantu@192.168.0.105 'cat > /mnt/ssd-fast/virtualization-stack/docker-compose.yml'
cat Dockerfile.jupyterhub | ssh arkantu@192.168.0.105 'cat > /mnt/ssd-fast/virtualization-stack/Dockerfile.jupyterhub'

# Build custom image on the target node
ssh arkantu@192.168.0.105 "cd /mnt/ssd-fast/virtualization-stack && docker build -t jupyterhub-custom:latest -f Dockerfile.jupyterhub ."

# Deploy as Swarm stack
ssh arkantu@192.168.0.105 "docker stack deploy -c /mnt/ssd-fast/virtualization-stack/docker-compose.yml virtualization-stack"
```

## Critical Pitfall: sqlite db_url Path (4 Slashes)

The base jupyterhub image sets `WORKDIR /srv/jupyterhub`. If the
db_url is `sqlite:///data/jupyterhub.sqlite` (3 slashes), Python's
sqlite3 interprets `data/jupyterhub.sqlite` as a **relative path**
from the working directory (`/srv/jupyterhub/data/jupyterhub.sqlite`).
But the data directory is mounted at `/data` (absolute), so the
database file is created at `/srv/jupyterhub/data/` which doesn't
exist — startup fails with:

```
sqlite3.OperationalError: unable to open database file
```

**Fix**: Use 4 slashes for an absolute path: `sqlite:////data/jupyterhub.sqlite`

The 4-slash form means: `sqlite://` (protocol) + `/data/jupyterhub.sqlite`
(absolute path). The 3-slash form means: `sqlite://` (protocol) + `data/...`
(relative path).

This is a general SQLAlchemy/sqlite URL pitfall, not specific to
JupyterHub.

## Docker CLI vs docker-py Inside the Container

The jupyterhub base image does NOT include the `docker` CLI. `docker
exec <container> docker ps` fails with "executable file not found".
This is NOT an error — DockerSpawner uses the Python `docker` SDK
(docker-py), not the CLI. Verify with:

```bash
docker exec <container> python3 -c "import docker; c=docker.from_env(); print(len(c.containers.list()))"
# Should print the number of running containers
```

If docker-py can see containers, DockerSpawner will work.

## Verification

```bash
# Service running
docker service ls | grep jupyterhub
# 1/1 replicas

# HTTP check (302 = redirect to login page = healthy)
curl -sS -o /dev/null -w 'HTTP %{http_code} -> %{redirect_url}\n' http://192.168.0.105:8001/
# HTTP 302 -> /hub/login

# Login POST returns 403 via curl (CSRF/XSRF protection — expected)
# Login from a real browser works with any user/pass (DummyAuthenticator)
```

**Pitfall**: `curl -X POST` to the login endpoint returns 403 because
of CSRF protection (missing XSRF token). This is expected — test login
from a real browser, not curl.

## Pre-pulling Singleuser Images

Pull the singleuser image (`jupyter/scipy-notebook:latest`) on the
target node BEFORE users log in. First login triggers DockerSpawner
to pull the image (~898MB ARM64), which can take 5-10 minutes on a
RPi5. Pre-pulling eliminates this delay:

```bash
ssh arkantu@192.168.0.105 "docker pull jupyter/scipy-notebook:latest"
```

## Critical: Overlay Network Must Be Attachable

DockerSpawner spawns per-user containers as **standalone Docker
containers** (via `docker run`), not Swarm services. These containers
must attach to the same network as the JupyterHub container so the
hub can reach the notebook's API.

When JupyterHub runs in a Swarm stack, `docker stack deploy` creates
an **overlay network** named `<stackname>_default` by default. Overlay
networks are NOT attachable by standalone containers unless explicitly
declared `attachable: true`.

**Symptom**: Spawn fails immediately with:

```
Spawn failed: 500 Server Error: Internal Server Error
("failed to set up container networking: Could not attach to network
virtualization-stack_default: rpc error: code = PermissionDenied
desc = network virtualization-stack_default not manually attachable")
```

**Fix**: Add `attachable: true` to the stack's default network in
`docker-compose.yml` (see the compose example above). Then redeploy:
remove the stack, delete the old non-attachable network, and redeploy
so the network is recreated with the correct flag:

```bash
ssh arkantu@192.168.0.105 "
  docker stack rm virtualization-stack
  sleep 5
  docker network rm virtualization-stack_default 2>/dev/null
  docker stack deploy -c /mnt/ssd-fast/virtualization-stack/docker-compose.yml virtualization-stack
"
```

**Verify** the network is attachable:

```bash
docker network inspect virtualization-stack_default \
  --format '{{.Attachable}}'
# Should print: true
```

The `network_name` in `jupyterhub_config.py` must match this network:

```python
c.DockerSpawner.network_name = 'virtualization-stack_default'
```

## Spawn Timeout: Notebook Never Responds

Even after the network is fixed, the spawned container may start but
the notebook server may not respond within the default timeout
(30 seconds). The error looks like:

```
Spawn failed: Server at http://10.0.x.x:8888/user/<username>/api
didn't respond in 30 seconds
```

Two separate timeouts control this:

- `c.DockerSpawner.start_timeout` — how long DockerSpawner waits for
  the container to **start** (pull + create + run). Default 30s.
- `c.JupyterHub.http_timeout` — how long JupyterHub waits for the
  notebook server to **respond to HTTP polls** after the container
  is running. Default 30s.

On ARM64 with slow I/O, the notebook server (jupyter/scipy-notebook)
can take 15-30s to initialize even after the container is "running".
Increase BOTH:

```python
c.DockerSpawner.start_timeout = 120
c.JupyterHub.http_timeout = 120
```

### Debugging Spawn Failures: remove = False

When a spawn fails, DockerSpawner removes the container if
`remove = True` (the default for clean deployments). This makes it
impossible to inspect the failed container's logs.

**Debugging pattern**: Temporarily set `remove = False` so the
failed container stays around for inspection:

```python
c.DockerSpawner.remove = False  # debug: keep failed containers
```

After the failed spawn, inspect the leftover container:

```bash
# Find the leftover container (named jupyter-<username>)
docker ps -a --filter name=jupyter- --format '{{.ID}} {{.Names}} {{.Status}}'

# Check its logs
docker logs <container-id>

# Check its IP on the overlay network
docker inspect <container-id> \
  --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'

# Test connectivity from the JupyterHub container
docker exec <jupyterhub-container> \
  python3 -c "import urllib.request; \
  r=urllib.request.urlopen('http://<notebook-ip>:8888',timeout=5); \
  print(r.status)"
```

### Quick Sanity Test: Manual Container on Same Network

Spawn a test container manually on the same network to verify the
image and network work independently of JupyterHub:

```bash
docker run -d --name test-jupyter \
  --network virtualization-stack_default \
  jupyter/scipy-notebook:latest

sleep 15
docker logs test-jupyter 2>&1 | tail -5
docker inspect test-jupyter \
  --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'
# Should show a 10.0.x.x IP and "Jupyter Server is running at..."
docker rm -f test-jupyter
```

If the manual container works but JupyterHub spawn doesn't, the
problem is in the JupyterHub config (timeout, network name, or
environment variables), not the image or network.

### Config Changes Require Service Restart

`jupyterhub_config.py` is baked into the container at build time
(or bind-mounted). If it's baked in, editing it inside the running
container with `sed` works but requires a service restart:

```bash
# Edit config inside the container
docker exec <jupyterhub-container> \
  sed -i 's/c.DockerSpawner.remove = True/c.DockerSpawner.remove = False/' \
  /srv/jupyterhub/jupyterhub_config.py

# Add timeout settings after the log_level line
docker exec <jupyterhub-container> \
  sed -i "/c.JupyterHub.log_level = 'INFO'/a c.JupyterHub.http_timeout = 120\nc.DockerSpawner.start_timeout = 120" \
  /srv/jupyterhub/jupyterhub_config.py

# Restart the service to pick up changes
docker service update --force virtualization-stack_jupyterhub
```

If the config is bind-mounted from the host (recommended for
production), edit the host file and restart — no rebuild needed.

## Config Warnings: volume_driver

`DockerSpawner.volume_driver` is NOT a recognized config option in
recent dockerspawner versions. The warning:

```
Config option `volume_driver` not recognized by `DockerSpawner`.
Did you mean `volumes`?
```

This is harmless — DockerSpawner uses the `local` driver by default.
Remove the line to clean up the warning. Volume driver is now
specified per-volume in the `volumes` dict if needed.

## DummyAuthenticator with Shared Password

For course/workshop deployments, `DummyAuthenticator` can be
configured with a shared password (all users use the same password,
but each gets their own username and workspace):

```python
from jupyterhub.auth import DummyAuthenticator
c.JupyterHub.authenticator_class = DummyAuthenticator
c.DummyAuthenticator.password = 'neuro2026'  # shared course password

c.Authenticator.admin_users = {'arkantu', 'profesor'}
```

Without `c.DummyAuthenticator.password`, the authenticator accepts
any password. With it, all users must enter the same password.
Users are created on-the-fly when they log in with a new username.

**Note**: `DummyAuthenticator` is deprecated in JupyterHub 5.x in
favor of `FirstUseAuthenticator`. For new deployments, consider
switching to `firstuseauthenticator.FirstUseAuthenticator`.