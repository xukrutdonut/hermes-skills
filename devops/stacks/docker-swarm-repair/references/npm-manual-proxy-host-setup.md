# NPM Manual Proxy Host Setup (Fresh Instance, No API Access)

When NPM's SQLite database is fresh (`Current database version: none`), the
REST API's initial-user endpoint (`POST /api/users/initial`) may return 404
(not all NPM versions support it), and default credentials
(`admin@example.com` / `changeme`) may not work. In this scenario you can
configure proxy hosts by writing nginx `.conf` files directly into the
container and reloading nginx — bypassing the API and DB entirely.

## When This Applies

- NPM was moved to a new node with fresh/empty data directories.
- The original NPM DB (with proxy hosts and Let's Encrypt certs) is on an
  unreachable node (e.g. .101 down/inestable).
- You need a proxy host working immediately without restoring the original DB.
- The router forwards 80/443 to a specific node and you need NPM running there.

## Manual Proxy Host with Self-Signed Certificate

### Step 1: Generate a self-signed cert inside the NPM container

When Let's Encrypt originals are inaccessible and HTTP-01 challenge is
impossible (port 80 not reachable from the internet), generate a self-signed
cert directly in the NPM container:

```bash
CID=$(ssh arkantu@<npm-node> "docker ps --filter name=npm --format '{{.ID}}'")

# Generate self-signed cert for the domain
ssh arkantu@<npm-node> "
sudo docker exec $CID sh -c '
  mkdir -p /etc/letsencrypt/live/npm-1 &&
  openssl req -x509 -nodes -days 365 \
    -newkey rsa:2048 \
    -keyout /etc/letsencrypt/live/npm-1/privkey.pem \
    -out /etc/letsencrypt/live/npm-1/fullchain.pem \
    -subj \"/CN=<domain>\" &&
  cp /etc/letsencrypt/live/npm-1/fullchain.pem /etc/letsencrypt/live/npm-1/cert.pem &&
  cp /etc/letsencrypt/live/npm-1/fullchain.pem /etc/letsencrypt/live/npm-1/chain.pem
'
"
```

This produces a browser warning but lets HTTPS function locally and for
testing. Replace with a real Let's Encrypt cert when the original node is
recovered or port 80 becomes reachable.

### Step 2: Create the proxy host nginx conf

Write the proxy host config directly to `/data/nginx/proxy_host/N.conf`
inside the container. Use `N=2` or higher to avoid conflicts with any
existing configs. The key elements:

```nginx
# /data/nginx/proxy_host/2.conf
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 80;
    listen 443 ssl;
    server_name <domain>;

    ssl_certificate /etc/letsencrypt/live/npm-1/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/npm-1/privkey.pem;

    # Force SSL redirect
    if ($scheme = "http") {
        return 301 https://$host$request_uri;
    }

    location / {
        proxy_pass http://<backend-host-ip>:<backend-port>;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # WebSocket support (critical for Guacamole, terminal apps)
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;

        proxy_buffering off;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
    }
}
```

**Critical**: The `map $http_upgrade $connection_upgrade` block must be at the
`http` context level (outside any `server` block). In practice, placing it at
the top of the proxy host conf file works because NPM includes these files
inside the `http` context.

### Step 3: Reload nginx and verify

```bash
# Test config syntax
ssh arkantu@<npm-node> "sudo docker exec $CID nginx -t"

# Reload (run in background to avoid SSH hang on ARM SBCs)
ssh arkantu@<npm-node> "sudo docker exec $CID nginx -s reload" &

# Verify HTTPS locally (use --resolve for SNI, not -H "Host:")
sleep 3
ssh arkantu@<npm-node> "
  curl -sk -o /dev/null -w '%{http_code}' \
    --resolve <domain>:443:127.0.0.1 \
    https://<domain>/
"
```

## Key Pitfalls

### proxy_pass must use host LAN IP, not 127.0.0.1

When NPM and the backend service run in **separate containers** (not on the
same Docker network with aliases), `proxy_pass http://127.0.0.1:<port>` from
inside the NPM container refers to the NPM container's own loopback — the
backend is unreachable. Use the host's LAN IP instead:
`proxy_pass http://192.168.0.104:8083`. This is the single most common cause
of 502 Bad Gateway in cross-container proxy setups.

### curl SNI: use --resolve, not -H "Host:"

`curl -H "Host: <domain>" https://localhost/` does **not** set the TLS SNI
field — curl uses the URL hostname for SNI, not the Host header. NPM/nginx
uses SNI to select the right server block. To test a specific domain over
HTTPS against localhost:

```bash
curl -sk --resolve <domain>:443:127.0.0.1 https://<domain>/
```

### Heredoc expands $ variables

Nginx config variables (`$host`, `$scheme`, `$http_upgrade`) get expanded by
bash heredocs. Use single-quoted heredoc delimiters (`<<'EOF'`) or write the
file via Python/`write_file` to preserve `$` literally.

### Deleting conflicting proxy host confs

If `1.conf` and `2.conf` both listen on port 80 for overlapping server_names,
nginx may serve the wrong one or refuse to start. Delete the conflicting
conf before reloading:

```bash
ssh arkantu@<npm-node> "sudo docker exec $CID rm /data/nginx/proxy_host/1.conf"
```

### NPM DB "version: none" means fresh DB

`Current database version: none` in NPM logs means the SQLite DB was
re-initialized (e.g. when moved to a new node with empty data dirs). All
proxy hosts, SSL certs, and users from the original DB are gone from the DB
— even if the `.conf` files still exist on disk. nginx will not load proxy
hosts via SNI unless the conf files are present AND valid.

## Recovering Original NPM Data from a Down Node

If the original NPM data is on a node that came back online (e.g. .101
recovered after being down), move NPM back to that node to recover original
proxy hosts and Let's Encrypt certs:

```bash
# Move NPM to the recovered node (from a stable manager)
docker service update <npm-service> \
  --constraint-rm "node.hostname==<current-node>" \
  --constraint-add "node.hostname == <recovered-node>" \
  --force
```

The original proxy host confs and Let's Encrypt certs
(`/data/nginx/proxy_host/*.conf`, `/data/letsencrypt/`) will be present from
the bind mount. However, if the DB was re-initialized on the recovered node
too, nginx confs exist on disk but may need `proxy_pass` IP updates if the
backend service moved to a different node.

### Updating proxy_pass IP in existing .conf on a recovered node

When NPM is moved back to a recovered node that has original proxy host
`.conf` files on disk (with original Let's Encrypt certs), the certs work
without modification. However, the `proxy_pass` IP in the existing `.conf`
may point to the node where the backend **used to be** (e.g. .101:8083
when guacamole was moved to .104). Update just the proxy_pass IP:

```bash
CID=$(ssh arkantu@<npm-node> "docker ps --filter name=npm --format '{{.ID}}'")
ssh arkantu@<npm-node> "
  sudo docker exec $CID sed -i 's/192.168.0.<old-backend-ip>:<port>/192.168.0.<new-backend-ip>:<port>/g' /data/nginx/proxy_host/2.conf &&
  sudo docker exec $CID nginx -t &&
  sudo docker exec $CID nginx -s reload
"
```

This restores the proxy with real Let's Encrypt certs — no self-signed
cert needed.

## Mesh Ingress Broken on a Swarm Node

A swarm node may have no ingress routing mesh running — the `ingress`
overlay network's sandbox container is absent, and `docker ps -a | grep
ingress` returns nothing. Published ports (80, 443, 81, etc.) do **not**
listen on that node even if services are scheduled there. This means:

- `curl http://<broken-node>:<published-port>/` returns 000 (connection refused).
- Services published via swarm `--publish` mode are unreachable on that node.
- The node can still run containers and serve via `host` mode ports.

### Diagnosis

```bash
ssh arkantu@<node> "
  echo '=== INGRESS CONTAINERS ==='
  sudo docker ps -a | grep -i ingress
  echo '=== IPVS RULES ==='
  sudo iptables -t nat -L -n | grep -i docker
  echo '=== LISTENING PORTS ==='
  sudo ss -tlnp | grep -E ':80|:443'
"
```

If no ingress container and no IPVS rules exist, the mesh is broken on that
node. A `docker swarm leave` + `docker swarm join` (or reboot) may restore
it, but this is destructive — test on a non-critical node first.

### Workaround: run NPM on the node where ports work

If the router forwards 80/443 to a specific node and that node has a broken
mesh, either:
1. Fix the mesh on that node (reboot, rejoin swarm).
2. Move NPM to a node where the mesh works AND update the router to forward
   to that node's IP.
3. Use `--publish mode=host` instead of the default ingress mode (bypasses
   mesh entirely, but loses load-balancing across nodes).

## Guacamole Migration from GlusterFS to Local Storage

### When to Migrate

Guacamole (bundled image like `flcontainers/guacamole` or custom) may use
GlusterFS for its data directory. When a GlusterFS peer node goes down,
GlusterFS hangs — `ls` on the mount blocks indefinitely. Migrate to local
storage to restore service.

### Procedure

1. **Copy data from gluster to local storage** (if gluster is still
   responsive, otherwise reinitialize from scratch):
   ```bash
   ssh arkantu@<node> "
     sudo cp -a /mnt/rpi3b-gluster/guacamole/* /mnt/<local-path>/guacamole/
   "
   ```

2. **If Postgres cluster is corrupt** (common when GlusterFS hung during
   writes), back it up and reinitialize:
   ```bash
   ssh arkantu@<node> "
     sudo mv /mnt/<local-path>/guacamole/postgres /mnt/<local-path>/guacamole/postgres.bak
     # The container will reinitialize Postgres from scratch on next start
   "
   ```

3. **Update the service constraint and mount**:
   ```bash
   docker service update <guacamole-service> \
     --constraint-rm "node.hostname==<old-node>" \
     --constraint-add "node.hostname==<stable-node>" \
     --mount-rm type=bind,source=/mnt/rpi3b-gluster/guacamole,target=/config \
     --mount-add type=bind,source=/mnt/<local-path>/guacamole,target=/config \
     --force
   ```

   Or if using stack files, update the compose YAML bind mount source and
   redeploy.

4. **Verify**: Guacamole auto-generates its config from `/app/guacamole/`
   inside the image on first start with an empty `/config`. The app is
   served at the **ROOT path** (`http://<host>:8083/`), **not**
   `/guacamole/`. Default credentials: `guacadmin / guacadmin`.

### Guacamole Image Quirks

- **ROOT path**: The webapp deploys at `/` (Tomcat ROOT context), not
  `/guacamole/`. Nginx proxy_pass should not add a path suffix.
- **Auto-generation**: With an empty `/config`, the startup script copies
  default files from `/app/guacamole/` inside the image. No manual file
  seeding is needed.
- **Postgres reinit**: A fresh Postgres cluster means all previous
  connections (VNC/RDP/SSH), users, and settings are lost. Only the default
  `guacadmin` user exists.
- **WebSocket required**: Guacamole uses WebSocket for the tunneled
  connection. The nginx proxy **must** include `Upgrade`/`Connection`
  header forwarding (see the `map $http_upgrade $connection_upgrade` block
  above) or the tunnel connection will fail after login.

## Service Migration Between Nodes (Quick Reference)

```bash
# Change which node a service runs on
docker service update <service> \
  --constraint-rm "node.hostname==<old-node>" \
  --constraint-add "node.hostname==<new-node>" \
  --force

# Check convergence
docker service ps <service> --no-trunc

# If image is on a private registry that's down, retag with local registry
docker service update <service> \
  --image 127.0.0.1:5555/<image>:<tag> \
  --force
```

### Constraints pitfall

A service can accumulate **contradictory constraints** if you add a new one
without removing the old one (e.g. both `node.hostname==rpi3b-1` and
`node.hostname==rpi3b-4`). The service will fail to schedule. Always
`--constraint-rm` the old constraint when changing placement.

### Copying data between nodes (no scp/sftp available)

When the target node doesn't have `sftp-server` (common on minimal/DietPi
installs), use `tar` over SSH:

```bash
ssh arkantu@<source> "sudo tar czf - -C /mnt/source-dir guacamole" | \
  ssh arkantu@<target> "sudo tar xzf - -C /mnt/target-dir"
```

## Post-Reboot Recovery of Bundled Guacamole (Postgres WAL)

When a node running the bundled guacamole image (with internal Postgres) is
rebooted, the first container attempt typically **fails** with
`non-zero exit (255)` because Postgres is performing WAL recovery
(`database system was not properly shut down; automatic recovery in progress`).
Swarm then reschedules, and the **second attempt succeeds** — postgres
completes recovery and all three processes (postgresql, tomcat, guacd) enter
RUNNING state.

Timeline observed on rpi3b-4 (.104):
- T+0s: Container starts, postgres begins WAL recovery
- T+5s: First attempt exits 255 (postgres not ready yet)
- T+10s: Swarm reschedules, second container starts ("Starting")
- T+30s: Postgres recovery complete, `database system is ready to accept
  connections`
- T+35s: All three processes RUNNING, health check "starting"
- T+60s: HTTP 200 on :8083, health check passes

**Do not panic on the first "Failed" status** — wait 60-90s for the second
attempt to converge. If it still fails after 2-3 minutes, check
`docker service logs <service> --tail 30` for postgres errors beyond simple
WAL recovery (e.g. corrupt data directory requiring reinit).

## Router Port Forwarding: The Final External Access Blocker

Even when the entire stack is verified working internally — NPM proxy
responds 200 on HTTPS, Let's Encrypt certs are valid, guacamole backend is
up — the public URL may still return `000` if the router does not forward
ports 80/443 to the node running NPM.

Symptoms:
- `curl https://<public-domain>/` from outside the LAN → 000
- `curl -k --resolve <domain>:443:192.168.0.<npm-node> https://<domain>/`
  from within the LAN → 200
- The public IP (e.g. 84.121.152.223) does not respond on 80/443 at all

This is **outside Docker's control** — no amount of swarm/nginx
reconfiguration will fix it. The user must verify the router's port
forwarding rules point to the correct internal IP of the NPM node.

When NPM is moved between nodes (e.g. from .101 to .104 for stability),
the router must be updated to forward to the new node's IP. If the router
cannot be reconfigured (or the user doesn't have access), the only option
is to keep NPM on the node the router already points to — even if that node
is less stable.