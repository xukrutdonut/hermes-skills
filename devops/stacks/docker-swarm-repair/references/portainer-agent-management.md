# Portainer Agent Management

Session: 2026-08-20. Managing Portainer agents across a homelab with multiple
Docker hosts and a swarm cluster.

## Architecture (homelab)

- **Portainer Server**: rpi3b-1 (192.168.0.101), Docker Swarm service
  `portainer`, image `portainer/portainer-ce:latest`, ports 9443 (HTTPS) and
  9000 (HTTP). Data on GlusterFS at `/mnt/rpi3b-gluster/portainer/data`.
- **Portainer Agent — Khazad-dum** (192.168.0.100): standalone container
  `portainer-agent`, port 9001, restart=always, image `portainer/agent:latest`.
  Deployed 2026-08-27 after the agent was missing entirely (endpoint showed
  Status=2 in Portainer). Root cause was TLS mismatch: agent defaults to
  `use_tls=true` but the existing endpoint had `TLS=false`.
- **Portainer Agent — RPI5 Swarm** (192.168.0.105): Swarm global service
  `portainer_agent`, overlay network `portainer_agent_network`, port 9001,
  3 nodes (raspberrypi5-2-manager, raspberrypi5-1-nas, raspberrypi5-4-hailo).

## "Agent already paired with another Portainer instance" error

When agents are recreated (new container/service), the Portainer Server's
existing endpoints still hold old pairing data. The new agents reject
connections with this error. The fix is to **delete the old endpoints in
Portainer Server and create new ones** pointing to the fresh agents.

If the Portainer API is inaccessible (auth issues), endpoints can be managed
from the UI at `https://<server-ip>:9443`.

## Portainer admin password reset (boltdb direct edit)

The `--admin-password-file` flag only works on **first init** — if an admin
user already exists, Portainer logs "instance already has an administrator
user defined, skipping admin password related flags" and ignores the flag.

To reset the password on an existing Portainer instance:

1. **Stop Portainer** to free the boltdb lock:
   ```bash
   docker service scale portainer=0
   ```

2. **Write a Go program** that opens the boltdb, finds the admin user, and
   updates the password hash. Key points:
   - Use `go.etcd.io/bbolt` v1.5+ (NOT `github.com/boltdb/bolt` v1.3.1 —
     it panics with "index out of range" on Portainer 2.39's DB format).
   - Use `golang.org/x/crypto/bcrypt` to generate the hash. This produces
     a `$2a$` prefix hash. Do NOT use `htpasswd` which produces `$2y$` —
     Portainer's bcrypt library does not accept `$2y$` hashes.
   - The admin username may not be "admin" — in this homelab it was
     `arkantu`. Iterate all users in the `users` bucket and match.
   - The User struct uses JSON keys: `Id`, `Username`, `Password`, `Role`.

3. **Run the Go program in a container** with access to the Portainer data:
   ```bash
   mkdir -p /tmp/reset_proj
   # ... write main.go and go.mod ...
   docker run --rm \
     -v /tmp/reset_proj:/app \
     -v /mnt/rpi3b-gluster/portainer/data:/data \
     -w /app golang:1.25-alpine \
     sh -c "go mod tidy && go run main.go"
   ```

4. **Start Portainer back up**:
   ```bash
   docker service scale portainer=1
   ```

5. **Verify auth** via API:
   ```bash
   curl -sk -X POST https://localhost:9443/api/auth \
     -H "Content-Type: application/json" \
     -d '{"Username":"arkantu","Password":"<new-password>"}'
   # Should return {"jwt":"eyJ..."}
   ```

## Inspecting Portainer boltdb

The same Go+bbolt container approach can dump endpoint configs:

- Bucket `endpoints` — each entry has `Id`, `Name`, `URL`, `Type`, `TLSConfig`,
  `GroupId`. Type 1 = Docker standalone, Type 2 = Agent.
- Bucket `users` — each entry has `Id`, `Username`, `Password` (bcrypt hash),
  `Role` (1 = admin).
- Use `tx.ForEach()` to list all bucket names and key counts.

## Managing Portainer endpoints via API

### Auth

```bash
TOKEN=$(curl -sk -X POST https://<server-ip>:9443/api/auth \
  -H "Content-Type: application/json" \
  -d '{"Username":"<user>","Password":"<pass>"}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['jwt'])")
```

### Listing endpoints

```bash
curl -sk https://<server-ip>:9443/api/endpoints \
  -H "Authorization: Bearer $TOKEN" \
  | python3 -c "
import sys,json
data=json.load(sys.stdin)
for e in data:
    print(f'ID={e[\"Id\"]} Name={e[\"Name\"]} Type={e[\"Type\"]} URL={e[\"URL\"]} Status={e.get(\"Status\",1)} TLS={e.get(\"TLS\",False)}')
"
```

Status: 1 = up, 2 = down. Type: 1 = Docker standalone, 2 = Agent.

### Updating an existing endpoint (PUT — confirmed working)

`PUT /api/endpoints/<id>` with a **JSON** body (Content-Type: application/json)
works for updating endpoint settings, including TLS config:

```bash
curl -sk -X PUT "https://<server-ip>:9443/api/endpoints/<id>" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"Name":"Khazad-dum","URL":"tcp://192.168.0.100:9001","GroupId":1,"TLS":true,"TLSSkipVerify":true,"TLSSkipClientVerify":true}'
```

**Pitfall**: Sending the PUT as multipart form data (`-F` flags) fails with
"Invalid request payload — Json: expected digit but got '-'" because
Portainer tries to parse the multipart boundary as JSON. Always use
`-H "Content-Type: application/json" -d '<json>'` for PUT.

### Creating new endpoints (POST — multipart required)

`POST /api/endpoints` requires **multipart form data** (`-F` flags), not JSON.
In the 2026-08-20 session, JSON payloads all failed with "Invalid environment
name." The working multipart format was not confirmed at session end — if the
endpoint already exists (from a prior UI creation or boltdb inspection), use
PUT to update it instead. For brand-new endpoints, the Portainer UI remains
the most reliable path.

### The TLS mismatch problem (common root cause of Status=2)

When a Portainer agent is deployed fresh (or recreated), it starts with
`use_tls=true` by default (visible in agent logs: `starting Agent API server
... use_tls=true`). If the corresponding Portainer endpoint was previously
configured with `TLS=false`, the endpoint shows Status=2 (down) and the agent
logs show:

```
http: TLS handshake error from <server-ip>:<port>: unexpected EOF
```

**Fix**: Update the endpoint via PUT to set `TLS=true` and
`TLSSkipVerify=true` (see above). The agent generates its own self-signed
cert, so TLSSkipVerify is required — Portainer Server cannot verify it
against any known CA.

## Agent deployment commands

### Standalone host (khazad-dum pattern)
```bash
docker run -d \
  -p 9001:9001 \
  --name portainer-agent \
  --restart=always \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v /var/lib/docker/volumes:/var/lib/docker/volumes \
  -v /:/host \
  portainer/agent:latest
```

After deploying, if the endpoint already exists in Portainer with TLS=false,
update it via the API PUT (see "Updating an existing endpoint" above) to set
TLS=true + TLSSkipVerify=true. Otherwise the endpoint stays Status=2 (down)
with "TLS handshake error: unexpected EOF" in agent logs.

### Swarm cluster (rpi5 pattern)
```bash
# Create overlay network (if not existing)
docker network create --driver overlay --attachable portainer_agent_network

# Create global service — one agent per node
docker service create \
  --name portainer_agent \
  --network portainer_agent_network \
  --mode global \
  --mount type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock \
  --mount type=bind,source=/var/lib/docker/volumes,target=/var/lib/docker/volumes \
  -p 9001:9001/tcp \
  portainer/agent:2.39.5
```

## Connectivity verification

The Portainer Server connects to agents on port 9001 with TLS. Verify from
the server host:

```bash
# TCP reachability
timeout 5 bash -c 'echo > /dev/tcp/<agent-ip>/9001' && echo "OPEN" || echo "CLOSED"

# Agent responds to ping (TLS, returns 204)
curl -sk https://<agent-ip>:9001/ping && echo "OK"
```

If the agent logs show `TLS handshake error: client sent an HTTP request to
an HTTPS server`, the Portainer Server endpoint URL was configured with
`http://` instead of `https://` (or TLS was not enabled in the endpoint
config).

## Agent down because the agent container was never deployed (2026-09-14)

On rpi3b-1 (192.168.0.101), the Portainer endpoint showed "down" because
**no portainer-agent container existed** on the host. Only the Portainer
server container was running (ports 8000/9000/9443). Port 9001 was
closed (connection refused). The initial fix was to deploy the standalone
agent with `docker run`, but this failed because the host is a Swarm node
(see the pitfall below). The working fix was deploying as a Swarm global
service with a dedicated overlay network.

### Pitfall: `docker run` on a Swarm node fails — agent enters cluster mode and can't resolve DNS (2026-09-14)

When you deploy the Portainer agent with `docker run` (standalone) on a
host that is part of a Docker Swarm, the agent **automatically detects the
Swarm and enters cluster mode** — there is no flag to disable this
(`AGENT_CLUSTER_MODE=-1` is NOT a real env var; `--help` shows no such
option). In cluster mode, the agent tries to resolve `tasks.` and
`tasks.<service-name>` via DNS to discover peer agents. This fails because:

1. The container is on the default `bridge` network, which does NOT have
   access to Docker's internal DNS (127.0.0.11).
2. The container inherits the host's `/etc/resolv.conf` nameserver. In
   this homelab that's AdGuardHome at 192.168.0.102, which cannot resolve
   Docker-internal `tasks.` names.
3. Adding `--dns 127.0.0.11` does NOT help — 127.0.0.11 only works for
   containers on user-defined networks (overlay or custom bridge), not
   the default bridge. The connection to 127.0.0.11:53 is refused.

The agent log shows:
```
FTL ... unable to retrieve a list of IP associated to the host |
  error="lookup tasks. on 192.168.0.102:53: no such host" host=tasks.
```
or with `--dns 127.0.0.11`:
```
FTL ... unable to retrieve a list of IP associated to the host |
  error="lookup tasks. on 127.0.0.11:53: read udp ...: connection refused" host=tasks.
```

**Fix: deploy as a Swarm global service with a dedicated overlay network.**

```bash
# On a swarm manager (e.g. .102):
docker network create --driver overlay --attachable portainer-agent-net

docker service create \
  --name portainer-agent \
  --mode global \
  --network portainer-agent-net \
  --publish mode=host,target=9001,published=9001 \
  --mount type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock \
  --mount type=bind,source=/var/lib/docker/volumes,target=/var/lib/docker/volumes \
  --mount type=bind,source=/,target=/host \
  portainer/agent:latest
```

Key points:
- **Cannot use `--network ingress`**: Docker rejects it with "Service
  cannot be explicitly attached to the ingress network."
- The dedicated overlay network provides the internal DNS that
  resolves `tasks.portainer-agent` so the agent cluster can form.
- `--mode global` puts one agent on every active node. When down nodes
  come back, the agent deploys there automatically.
- `--publish mode=host` ensures port 9001 is published on each node's
  host interface (not routed through ingress).
- Verify convergence: `docker service ps portainer-agent` should show
  `Running` on all active nodes. Logs should show
  `starting Agent API server ... use_tls=true` with no FTL errors.
- Verify connectivity: `nc -zv <node-ip> 9001` from outside.

**When to use standalone `docker run` vs Swarm service:**
- **Standalone `docker run`**: only for hosts NOT in a Swarm (e.g.
  khazad-dum at .100). The agent runs in non-cluster mode and works fine.
- **Swarm `docker service create`**: for any host that IS a Swarm node.
  The agent will detect the Swarm and need overlay DNS to form its cluster.

### Pitfall: host load can prevent the agent from becoming reachable

On resource-constrained nodes (RPi 3B, 4 cores), a service in a restart
loop (CrowdSec task exiting every 2-5 minutes) can drive load average to
18-21, making the Docker daemon nearly unresponsive: `docker ps`,
`docker logs`, `docker inspect`, and even `docker exec` all time out over
SSH. The agent container may report `Up` with port 9001 published and
`ss -tlnp` shows `LISTEN 0.0.0.0:9001`, but external connections are
refused because the agent process inside the container hasn't finished
initializing (or the docker-proxy can't accept connections under extreme
load).

**Diagnostic sequence when port 9001 is refused but `ss` shows LISTEN:**

1. Check `cat /proc/loadavg` -- if load > 4x core count, the host is
   saturated. Docker commands will be slow or unresponsive.
2. Identify the restart-loop service: `docker ps -a` showing many
   `Exited (1)` or `Exited (137)` replicas of the same service in recent
   minutes.
3. **Stop the restart loop first** before trying to fix the agent:
   `docker service update --replicas 0 <service-name>` (if Docker responds).
   If Docker doesn't respond at all, the host may need a reboot.
4. After load stabilizes (load < ~4 on a 4-core node), verify the agent:
   `docker logs portainer-agent`, then `nc -zv <host-ip> 9001`.
5. If the agent still doesn't accept connections, recreate it:
   `docker rm -f portainer-agent` then redeploy with the standalone command.

**Key lesson**: on ARM SBCs with limited CPU, a single service in a
restart loop can make the entire Docker daemon unusable. Always fix the
load problem before attempting container-level repairs. The agent
container itself was correctly deployed -- it was the host saturation
that prevented it from becoming operational.

### SSH access pattern for 192.168.0.101

The SSH user is `arkantu` (not `pi`), using key-based auth with
`~/.ssh/id_ed25519`. The `pi` user does not accept this key. Memory
entries referencing `pi/arkantu` are outdated for this host -- use:

```bash
ssh -i ~/.ssh/id_ed25519 arkantu@192.168.0.101 '<command>'
```

Commands that involve `sudo` can hang under high load (the sudo prompt
times out before the shell can respond). Use `timeout` on the SSH side
for any command that might block:

```bash
timeout 10 ssh -i ~/.ssh/id_ed25519 arkantu@192.168.0.101 'cat /proc/loadavg'
```