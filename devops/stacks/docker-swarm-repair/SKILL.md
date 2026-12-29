---
name: docker-swarm-repair
description: Repair broken Docker Swarm services via SSH.
version: 1.1.0
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [docker, swarm, ssh, troubleshooting, repair, moodle]
    category: devops
    requires_toolsets: [terminal]
environments:
  - docker-swarm
---

# Docker Swarm Repair

Diagnose and repair services running in a Docker Swarm cluster, typically accessed via SSH from a local machine. Covers the full path from "service is broken" to "service is verified working." Also covers cluster-level state loss (manager inactive, workers orphaned).

For account recovery in an application hosted by Swarm, identify the active task/container and the proxy's actual upstream before changing account state. Treat generic login errors as ambiguous: inspect live account status and configured password policy, avoid repeated credential guesses, and never report access restored merely because a database update succeeded. Follow the OpenProject-specific recovery and verification workflow in `references/openproject-account-recovery.md`.

## When to Use

Use this skill when:

- **A swarm cluster reports no leader and `docker service`/`docker node` commands fail with "The swarm does not have a leader. It's possible that too few managers are online."** (see **Swarm Quorum Loss** below).
- A node shows `Down`/`Unreachable` and you must classify dead-host vs network fault, check quorum impact, and avoid "fixing" expected degradation before attempting recovery (see **Node Down: dead host vs network fault** below).
- A worker node's storage dropped or its docker store corrupted (crash-loop on `chmod <dataroot>: input/output error`, pulls failing with `AlreadyExists` snapshot / `missing parent` / `blob not found`, or a service stuck at 0/1 pinned to the node) — see `references/worker-node-recovery.md` for remount, registry-auth login, store reset and orphan-process cleanup.
- A Docker Swarm service is unhealthy, in a restart loop, returning 5xx errors, or stuck in a redirect loop.
- You need to SSH into a swarm manager node and operate on services via `docker service` / `docker stack` commands.
- A service's bind mount is missing files or has corrupted content.
- A multi-container stack has one container working and another broken with the same image (the "diff against a working sibling" pattern).
- Portainer agents are disconnected, need recreation, or show "Agent already paired with another Portainer instance." Also when deploying a Portainer agent on a Swarm node (requires overlay network, not `docker run` — see Pitfalls).
- You need to reset the Portainer admin password by editing the boltdb directly (the `--admin-password-file` flag only works on first init).
- Guacamole rejects a correct username/password: the in-memory auth-failure tracker has blocked the client IP — restart the service to clear it, and verify the account in PostgreSQL before suspecting lost config. See `references/guacamole-admin.md`.
- You need to check whether a service is "up" across a multi-host homelab where NPM reverse proxies obscure which host runs the backend (see "Multi-Host Service Diagnosis Behind NPM" below).
- You need to deploy Apache Guacamole 1.6.0 (official image) on ARM64 Swarm — JDK21 Temurin crash workaround, NPM proxy with WebSocket tunnel, SSL diagnosis for "unexpected token is not valid JSON" error (see `references/guacamole-arm64-jdk17-build.md`).
- You need to deploy or optimize a VirtualBox headless VM with Guacamole RDP access — VRDE configuration, RDP connection
- You need to rename a swarm service — Docker has no rename, so the old service is removed and recreated under the new name (see "Renaming a Service" below).
- You need to deploy a brand-new simple service stack on the swarm: pick a free port, create a root-owned data dir with sudo + chown to the container UID, deploy from /tmp if the target path is not user-writable, verify with `docker stack ps` + HTTP check parameters, systemd auto-start, or performance tuning (see `references/virtualbox-guacamole-rdp-vm.md`).
- You need to deploy or repair JupyterHub with DockerSpawner on a Swarm cluster — overlay network attachability, spawn timeouts, DummyAuthenticator config, custom image builds (see `references/jupyterhub-dockerspawner-swarm.md`).
- You need to write a systematic health-check script for the homelab (check-all.sh pattern) — multi-host SSH checks, Docker Swarm state, systemd services, production stack reconciliation (see `references/homelab-health-check-script.md`).

## Prerequisites

- SSH access to a swarm manager node (key-based, non-interactive).
- The user `arkantu@<manager-ip>` pattern or equivalent. Check `~/.ssh/config` and `known_hosts` for the target host.
- Docker CLI on the remote node with swarm manager privileges.
- **File transfer to the DietPi nodes**: they run without sftp-server, so `scp`/`sftp`
  fail — push files with `ssh arkantu@<node> 'cat > /path/file' < localfile` and verify
  with `md5sum` on both sides; back up the target first (`cp -a file file.bak-<tag>`).

## Procedure

### 1. Orient: swarm state

SSH into the manager node and get the full picture in one call:

```bash
ssh arkantu@<manager-ip> "
  echo '=== NODES ==='; docker node ls;
  echo '=== SERVICES ==='; docker service ls;
  echo '=== STACKS ==='; docker stack ls;
"
```

If any of these returns **"The swarm does not have a leader... too few managers are online"**, the cluster has lost Raft quorum — no read command will work until it is restored. Jump to **Swarm Quorum Loss** below; do NOT try to debug a specific service or an app-level symptom (including a login/auth failure in Authelia/NPM or any swarm-hosted app) until quorum is fixed, because the reported symptom is usually a downstream effect of the cluster itself being down.

If the node you reached is a **worker** it answers "This node is not a swarm manager" for `docker node ls`, even when the swarm is healthy. Reach a manager directly.

Identify the broken service by name. Look for:
- Replica count != desired (e.g., `0/1` means the task keeps failing).
- No error in `docker service ls` but service returns errors — the task may be "Running" but the app inside is broken.

### 2. Inspect the service

```bash
ssh arkantu@<manager-ip> "
  docker service inspect <service-name> --format '{{json .Spec}}' | python3 -m json.tool;
  docker service ps <service-name> --no-trunc;
  docker service logs <service-name> --tail 50;
"
```

Key things to extract from the inspect:
- **Image** and its registry — note if it's a private registry.
- **Environment variables** — DB host, DB name, credentials.
- **Bind mounts** — source path on host, target path in container.
- **Placement constraints** — which node the task runs on.
- **Networks and aliases.**

From `docker service ps`:
- Current state (Running / Shutdown / Failed).
- Which node the task is scheduled on.
- Previous task failures (shutdown history).

From `docker service logs`:
- Look for redirect loops, PHP errors, missing-file errors, connection refusals.
- A redirect loop between `/install.php` and `/admin/index.php` in Moodle means the database has no tables.

### 3. Get the container ID

```bash
CONTAINER_ID=$(ssh arkantu@<manager-ip> "docker ps --filter name=<service-name> --format '{{.ID}}'")
```

Swarm task containers have long names like `<stack>_<service>.1.<task-id>`. The `--filter name=<service-name>` matches the substring.

### 4. Inspect inside the container

```bash
ssh arkantu@<manager-ip> "docker exec $CONTAINER_ID ls -la /path/to/bind/target/"
ssh arkantu@<manager-ip> "docker exec $CONTAINER_ID env | grep -i <keyword>"
ssh arkantu@<manager-ip> "docker exec $CONTAINER_ID cat /path/to/config/file"
```

If bind mounts are involved, also inspect the source on the host (may need `sudo`):

```bash
ssh arkantu@<manager-ip> "sudo ls -la /mnt/.../bind/source/"
ssh arkantu@<manager-ip> "sudo cat /mnt/.../bind/source/config.php"
```

### 5. The "diff against a working sibling" pattern

When two services run the same image but one is broken, diff their filesystems to find missing or corrupted files. This is the single most powerful technique in this skill.

```bash
ssh arkantu@<manager-ip> "
  NEURO=\$(docker ps --filter name=<working-service> --format '{{.ID}}')
  BROKEN=<broken-container-id>
  diff <(docker exec \$BROKEN find /var/www/html -type f | sort) \
       <(docker exec \$NEURO find /var/www/html -type f | sort) | grep '^>'
"
```

The `grep '^>'` shows files present in the working container but missing in the broken one. Focus on:
- `config.php` files (often excluded during `rsync`/`cp` to protect the main config, but this also excludes core code files named `config.php`).
- Any file count mismatch in directories that should be identical.

### 6. Repair missing files

Copy missing files from the working container to the broken service's bind mount:

```bash
ssh arkantu@<manager-ip> "
  WORKING=\$(docker ps --filter name=<working-service> --format '{{.ID}}')
  BIND_PATH=/mnt/.../broken-bind-mount/path
  docker cp \$WORKING:/path/in/container/file /tmp/temp_copy
  sudo mkdir -p \$BIND_PATH/$(dirname <relative-path>)
  sudo cp /tmp/temp_copy \$BIND_PATH/<relative-path>
  sudo chown www-data:www-data \$BIND_PATH/<relative-path>
  rm /tmp/temp_copy
"
```

For multiple files, loop over the list. After copying, verify they're visible inside the container:

```bash
ssh arkantu@<manager-ip> "docker exec $CONTAINER_ID ls -la /path/to/copied/file"
```

### 7. Database repair

If the app's database exists but is empty (common with Moodle, WordPress, etc.):

1. Check if the DB exists and has tables:
   ```bash
   ssh arkantu@<manager-ip> "
     docker exec \$(docker ps --filter name=<db-service> --format '{{.ID}}') \
       mysql -u <user> -p<pass> -e 'SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=\"<dbname>\";'
   "
   ```

2. Run the app's CLI installer to populate the database. For Moodle:
   ```bash
   ssh arkantu@<manager-ip> "
     docker exec $CONTAINER_ID php /var/www/html/admin/cli/install_database.php \
       --adminuser=admin --adminpass='<password>' --adminemail=admin@<domain> --agree-license
   "
   ```

3. Verify table count after installation.

### 8. Verify the repair

```bash
# HTTP test from inside the container
ssh arkantu@<manager-ip> "
  docker exec $CONTAINER_ID curl -sS -o /dev/null -w 'HTTP %{http_code} -> %{redirect_url}\n' http://localhost/
"

# HTTP test from the manager node via published port
ssh arkantu@<manager-ip> "
  curl -sS -o /dev/null -w 'HTTP %{http_code} -> %{redirect_url}\n' http://localhost:<published-port>/
"

# Check recent logs for normal behavior (no more error loops)
ssh arkantu@<manager-ip> "docker service logs <service-name> --tail 20"
```

A healthy Moodle instance returns `HTTP 303 -> https://<domain>/login/index.php` (redirect to login). The install loop (`/install.php` <-> `/admin/index.php`) should be gone.

## Swarm Quorum Loss

> Detalle completo en `references/swarm-quorum-loss.md` (movido 2026-12-18, aligerado).
>
> Symptom: `docker service ls`, `docker node ls`, `docker stack ls` all fail on the manager with:

## Node Down: dead host vs network fault

When `docker node ls` shows a node `Down`/`Unreachable`, classify before acting:

- **TCP "connection refused" on every port = kernel alive, userspace dead** (the host answers
  with RST); **timeout = host or network gone**. A node that pings with wild LAN RTT swings
  (100 ms+ where <2 ms is normal) and refuses every port is severely degraded (SD-card I/O
  stall, brownout) — no remote recovery exists; physical power cycle, then check PSU/
  undervoltage, SD card and thermals. Nodes often die under load (a big git clone, an image
  pull), so a failure coinciding with heavy activity is not necessarily caused by it.
- **Quorum safety first**: `docker node ls --format '{{.Hostname}} {{.ManagerStatus}}'` from a
  surviving manager — with 3 managers, Leader + one Reachable = quorum alive; the swarm keeps
  scheduling, only a second manager loss breaks it.
- **Global-mode services legitimately show one replica short** (e.g. `portainer-agent 4/3`
  across 4 nodes) — that is the down node's replica, not a stack failure; don't "fix" it.
- `docker service ls` Go templates have no `.State` field — use `{{.Name}} {{.Replicas}}` and
  compare a/b counts to find degraded services.

## Device Access in Swarm Mode (Critical Limitation)

**Docker Swarm (`docker stack deploy` / `docker service create`) **cannot** pass**
Detalle completo en `references/device-access-swarm.md`.

## Multi-Host Service Diagnosis Behind NPM

**In a homelab with multiple hosts and Nginx Proxy Manager (NPM) reverse**
Detalle completo en `references/multi-host-diagnosis-npm.md`.

## NPM Fresh Instance: Manual Proxy Host Without API

When NPM's SQLite DB is fresh (`Current database version: none`) the REST
API initial-user endpoint may return 404 and default credentials may not
work. Configure proxy hosts by writing nginx `.conf` files directly into
`/data/nginx/proxy_host/` inside the container and reloading nginx.

Key patterns:
- **proxy_pass must use the host LAN IP** (`http://192.168.0.104:8083`),
  not `127.0.0.1` -- NPM and the backend run in separate containers.
  `127.0.0.1` from inside NPM refers to NPM's own loopback -> 502.
- **Self-signed cert generation inside NPM**: When Let's Encrypt originals
  are on an unreachable node and HTTP-01 is impossible, generate a cert
  with `openssl req -x509` directly in `/etc/letsencrypt/live/npm-1/`
  inside the container. Browser warning but functional for HTTPS.
- **WebSocket support**: Add `map $http_upgrade $connection_upgrade` at the
  top of the proxy host conf. Critical for Guacamole tunnels.
- **curl SNI**: Use `--resolve <domain>:443:127.0.0.1`, not
  `-H "Host: <domain>"` -- curl sets SNI from the URL hostname, not the
  Host header.
- **Heredoc $ expansion**: Nginx `$variables` get expanded by bash
  heredocs. Use `<<'EOF'` (single-quoted delimiter) or write via Python.

See `references/npm-manual-proxy-host-setup.md` for full self-signed cert
generation, complete proxy host conf template, mesh ingress diagnosis,
Guacamole GlusterFS to local storage migration procedure, post-reboot
Postgres WAL recovery in bundled guacamole images, and router port
forwarding as the final external access blocker.

## Mesh Ingress Broken on a Swarm Node

A swarm node may have no ingress routing mesh -- the `ingress` overlay
sandbox container is absent (`docker ps -a | grep ingress` returns
nothing) and no IPVS rules exist. Published ports do not listen on that
node even if services are scheduled there. `curl` to published ports
returns 000 (connection refused). The node can still run containers and
serve via `host` mode ports.

This typically happens after `docker swarm init --force-new-cluster` or
when a node has been unstable. A reboot or `docker swarm leave` + `join`
may restore the mesh. Workaround: run NPM on a node where the mesh works
and update the router to forward to that node's IP, or use
`--publish mode=host` to bypass the mesh entirely.

See `references/npm-manual-proxy-host-setup.md` -> "Mesh Ingress Broken"
section for diagnosis commands and workarounds.

## MCP-backed services: hangs with no errors

A Swarm service that prints its first N task starts and then goes silent (no WARN, no CPU, no downstream LLM connections) is often blocked INSIDE a shared MCP client over `/sse`, not on the LLM. See `references/mcp-sse-client-concurrency.md` for the client rules (serialize the full call lifecycle, fresh session per call, 202 Accepted != delivered) and the diagnosis pattern.

## Rolling updates

To deploy an updated image for one service without touching the stack yml (endpoint/model env stays pinned there): backup the edited file, `docker build -q` + `push`, resolve the exact `<stack>_<name>` via `docker stack services`, then `docker service update --force --image <registry>/<image>:latest <service>`. Full workflow and pitfalls in `references/swarm-service-rolling-update.md`.

## Renaming a Service (recreate, not rename)

> Detalle completo en `references/renaming-a-service-recreate-not-rename.md` (movido 2026-12-18, aligerado).
>
> Swarm cannot rename a service: create the new name, then remove the old one. The

## Deploying a New Stack (procedure)

**1. **Check node placement and free port**: `docker node ls` for manager/worker state; `sudo ss -tlnp | grep -E ":<port>\b"` on the target node for the port. Pic**
Detalle completo en `references/deploy-new-stack.md`.

## Reconciling a stack yml with live state

**A stack deployed long ago drifts from its yml: `docker service update` edits the live spec and**
Detalle completo en `references/reconcile-stack-yml.md`.

**Fixing live state is half the job — persist it or the next deploy reverts it.** After a
runtime `docker service update` fix (env vars, mounts, published ports), write the change
back to BOTH the deploy-source yml (the `~/produccion/` copy on the manager the stack
actually deploys from) and the git repo copy: dated backup (`cp -a file file.bak-<tag>`),
upload, md5 verification on both sides. **Never commit/push the homelab repo to "save"
the change**: its CI workflow auto-deploys on any push to master touching
`security-stack-rpi3b.yml` (`docker stack deploy --prune`), so a push ships whatever is
committed — including half-finished reorganizations — to the live swarm. Sync the
working-tree copy and leave the commit to the user; if the repo is mid-reorg (yml moved
to `config/`, workflow still pointing at the old path), flag it instead of committing.

## Pitfalls

> Detalle completo en `references/pitfalls.md` (movido 2026-12-18, aligerado).
>
> **Contradictory placement constraints**: A service can accumulate both `node.hostname==rpi3b-1` and `node.hostname==rpi3b-4` if you add a new constraint without removing the old on…

## Moodle-Specific Notes

- **Install loop diagnosis**: HTTP 302 bouncing between `/install.php` and `/admin/index.php?lang=en` means Moodle detects no database tables. The fix is `admin/cli/install_database.php`, but it will fail with `Class "core_cache\config" not found` if `public/cache/classes/config.php` is missing from the bind mount.
- **CLI install command**: `php admin/cli/install_database.php --adminuser=admin --adminpass='<pass>' --adminemail=<email> --agree-license` — runs non-interactively and installs all core tables + plugins (~545 tables, takes ~2-3 minutes on a Raspberry Pi 5).
- **config.php for Moodle**: The main `config.php` at `/var/www/html/config.php` (or the bind mount root) sets `$CFG->dbtype`, `$CFG->dbhost`, `$CFG->dbname`, `$CFG->wwwroot`, `$CFG->dataroot`, `$CFG->sslproxy`, etc. The `public/config.php` is a loader that includes `../config.php` — both must exist.
- **wwwroot and sslproxy**: Behind a TLS-terminating reverse proxy, `$CFG->sslproxy = true` is required. If wwwroot uses `https://` but sslproxy is false, Moodle enters a redirect loop.

## Docker Compose refactor (renames / stack integration)

Para renombrar servicios/containers/directorios, integrar un compose standalone en un stack, o
reestructurar un compose multi-servicio en un stack vivo: procedimiento completo y pitfalls
(volúmenes external vacíos, redes externas, colisiones de nombre, healthcheck grace) en
`references/compose-refactor.md`. Transcripción real de un rename+integration (incluye la
recuperación del volumen external y el trap de los DRM node names tras un upgrade de kernel):
`references/ia-gpu-stack-rename.md`. Recuerda: `up -d` NO elimina containers viejos — `docker
stop` + `docker rm` explícitos; mark los volúmenes `external: true` con su `name:` original o
Docker crea uno vacío namespaced; GPU services (Vulkan/Level-Zero) tardan 30-60 s en empezar
healthcheck.

## Portainer agent: AGENT_SECRET y exposición del 9001

Síntoma: un entorno "down" en Portainer, logs del agente con `403 Missing request signature
headers` o `Invalid request signature` — el agente valida ECDSA en todas las peticiones y sin
`AGENT_SECRET` se asocia a la primera clave pública y rechaza el resto (un reset/restore de
`portainer.db` cambia la clave del servidor). Arreglo definitivo y cierre del 9001 a Internet en
`references/portainer-agent-hardening.md`. Resumen: `openssl rand -hex 32` →
`~/.secrets/portainer_agent_secret` (chmod 600), `AGENT_SECRET` igual en servidor y TODOS los
agentes; la imagen `portainer/agent` no tiene shell (`docker exec sh` falla → `nsenter -t <pid>`
o sidecar busybox en la misma red); en nodos sin DBUS usar `sudo -n systemctl`; publicar el
puerto sin exponer → cadena `PORTAINER_AGENT` (ACCEPT 192.168.0.0/16, 10.0.0.0/8, 172.16.0.0/12;
DROP resto) vía `/usr/local/sbin/portainer-agent-fw.sh` en TODOS los nodos del swarm.

## References

- `references/swarm-service-rolling-update.md` — per-service image rolling update (build/push/`service update --force --image`), service-name resolution, env-pin verification
- `scripts/swarm-stack-drift-diff.py` — diff a stack yml against `docker service inspect` output: image/mounts/constraints/ports/env-names per service, plus services present on one side only
- `templates/kanboard-swarm.yml` — known-good minimal swarm stack for Kanboard (kanban PM with JSON-RPC API for AI automation): SQLite on /mnt/ssd-fast bind mount, port 8010, manager placement; copy and modify for similar single-container stateful services
- `references/mcp-sse-client-concurrency.md` — hand-rolled MCP-over-SSE client in a worker pool: serialization, fresh sessions, silent `202` dead-session hangs
- `references/moodle-bind-mount-repair.md` — detailed transcript of the pediatriapeset repair session, including the full list of 10 missing config.php files and the exact copy procedure.
- `references/portainer-agent-management.md` — Portainer agent deployment (standalone + swarm), "Agent already paired" fix, admin password reset via boltdb direct edit (bbolt v1.5+, bcrypt $2a$ not $2y$), endpoint inspection, connectivity verification.
- `references/multi-host-service-diagnosis-behind-npm.md` — diagnosing services across multiple hosts behind NPM: jump-host probing pattern, port open vs HTTP responding distinction, NFS share inspection, NPM SQLite DB inspection without sqlite3.
- `references/npm-manual-proxy-host-setup.md` — NPM fresh instance manual proxy host config (no API access): self-signed cert generation, complete proxy host conf template with WebSocket support, mesh ingress breakage diagnosis, Guacamole GlusterFS to local storage migration, cross-container proxy_pass 502 fix, curl SNI testing, service migration between nodes.
- `references/guacamole-arm64-jdk17-build.md` — Apache Guacamole 1.6.0 on ARM64 Swarm: JDK21 Temurin crash workaround (custom JDK17 image), official image `/guacamole/` path vs bundled images, WebSocket tunnel path, "unexpected token is not valid JSON" diagnosis (NPM proxy missing SSL), RPi3B 1GB RAM memory budget table for 6 Swarm services, redistribution layout.
- `references/jupyterhub-dockerspawner-swarm.md` — JupyterHub + DockerSpawner deployment on Docker Swarm: custom image build (dockerspawner + dummyauthenticator), jupyterhub_config.py template, overlay network `attachable: true` requirement, spawn timeout debugging (`remove = False` pattern), manual container sanity test, sqlite db_url 4-slash pitfall, DummyAuthenticator with shared password for courses.
- `references/homelab-health-check-script.md` — systematic health-check script (check-all.sh) for multi-host homelab: structure mirroring update-all.sh, SSH connectivity checks with timeouts, Docker Swarm state, systemd service checks with DietPi/dropbear fallbacks, production stack reconciliation, journalctl error scanning, registry HTTP health, Hailo OCR endpoint check.
- `references/worker-node-recovery.md` — worker node after storage/docker failure: remount without recreating, registry auth for root-level swarm pulls (password without trailing newline for --password-stdin), corrupted containerd store reset (AlreadyExists snapshot / missing parent / blob not found), orphan mongod lock after reset, quote-flat SSH scripting.