# Guacamole ARM64: JDK17 Custom Image + NPM Proxy + SSL Diagnosis

Session: 2026-09-29 — deploying Apache Guacamole 1.6.0 on RPi3B Swarm
(aarch64) with custom JDK17 image, NPM reverse proxy, and load
redistribution across swarm nodes.

## The JDK21 Temurin ARM64 Bug

The official `guacamole/guacamole:1.6.0` image uses Temurin JDK21 on
ARM64. On RPi3B (Cortex-A53, aarch64), JDK21 crashes at startup with:

```
java.lang.InternalError: jdk.internal.util.Preconditions::checkIO
  at ...JRELocaleProviderAdapter.<init>
```

This is a known bug in Temurin 21 on ARM64 — the JRE locale provider
adapter fails during initialization. The webapp never starts; the
container enters a crash loop.

### Workaround: Custom image with JDK17

Build a custom image using Tomcat 9 + JDK17 (Temurin 17 is stable on
ARM64) and copy the Guacamole app from the official image:

```dockerfile
FROM tomcat:9.0-jdk17-temurin-noble
COPY --from=guacamole/guacamole:1.6.0 /opt/guacamole /opt/guacamole
CMD ["/opt/guacamole/bin/entrypoint.sh"]
```

Build on an ARM64 node (or cross-build with QEMU + buildx):

```bash
# On the ARM64 target node via SSH (avoids OCI manifest issues):
ssh arkantu@<arm64-node> "cd /tmp/guac-build && \
  DOCKER_BUILDKIT=0 docker build -t 192.168.0.101:5555/guacamole-arm64:1.6.0-jdk17 . && \
  DOCKER_BUILDKIT=0 docker push 192.168.0.101:5555/guacamole-arm64:1.6.0-jdk17"
```

Use `DOCKER_BUILDKIT=0` to avoid OCI manifest issues with the local
registry (see `references/cross-architecture-image-building.md`).

## Guacamole Official Image Path: /guacamole/

The official Guacamole image serves the webapp at `/guacamole/`, NOT at
the root path `/`. This differs from bundled images (e.g.
`flcontainers/guacamole`) which serve at `/`.

- Correct URL: `http://<host>:8083/guacamole/`
- Root `/` returns 404 (normal — no ROOT context deployed)
- API endpoint: `http://<host>:8083/guacamole/api/session` (returns JSON)

### NPM proxy_pass for official Guacamole

The nginx proxy_pass should NOT add a path suffix — proxy to the bare
port and let the browser request `/guacamole/`:

```nginx
location / {
    proxy_pass http://<host-ip>:8083;
    # ... headers ...
}
```

The user accesses `https://guacamole.example.site/guacamole/` and nginx
forwards to `http://<host-ip>:8083/guacamole/` transparently.

### WebSocket tunnel path

The WebSocket tunnel must point to the correct path:

```nginx
# Correct:
proxy_pass http://<host-ip>:8083/guacamole/websocket-tunnel;

# WRONG (was pointing to old bundled image port):
proxy_pass http://<host-ip>:8082/websocket-tunnel;
```

## "unexpected token is not valid json" — SSL Missing on Proxy Host

When Guacamole is accessed via HTTPS but the NPM proxy host has no SSL
configured (only `listen 80`, no `listen 443`), the browser receives
NPM's default HTML page on port 443 (catch-all server block). The
Guacamole JavaScript tries to parse this HTML as JSON and fails with:

```
Unexpected token '<', "<!DOCTYPE "... is not valid JSON
```

### Diagnosis

```bash
# Check if proxy host has SSL:
CID=$(ssh arkantu@<npm-node> "docker ps --filter name=npm --format '{{.ID}}'")
ssh arkantu@<npm-node> "docker exec $CID grep 'listen 443' /data/nginx/proxy_host/<N>.conf"
# If empty → no SSL configured

# Verify API returns JSON over HTTP (not HTTPS):
curl -s http://<host>:8083/guacamole/api/session
# Should return JSON like {"authenticated":false,...}

# Verify proxy works over HTTP:
curl -s -H "Host: guacamole.example.site" http://127.0.0.1/guacamole/
# Should return 200
```

### Fix

Enable SSL on the proxy host via NPM admin UI:
1. Edit the proxy host in NPM admin (port 81)
2. Go to SSL tab → "Request a new SSL Certificate" (Let's Encrypt)
3. Enable "Force SSL" and "HTTP/2 Support"
4. Save — NPM requests the cert via HTTP-01 challenge

Alternatively, generate a self-signed cert manually (see
`references/npm-manual-proxy-host-setup.md`).

### Temporary workaround

Access via HTTP (not HTTPS): `http://guacamole.example.site/guacamole/`
— but browsers may auto-redirect to HTTPS (HSTS preload, browser
settings). If so, SSL must be configured.

## RPi3B 1GB RAM Memory Budget for Swarm Services

RPi3B has 954MB total RAM. All service memory limits on a single node
must sum to less than available RAM (~500-600MB after OS overhead).

### Working configuration (rpi3b-1, 6 services):

| Service         | mem_limit | mem_reservation |
|-----------------|-----------|-----------------|
| NPM             | 256M      | 64M             |
| guacamole       | 256M      | 96M             |
| guac-postgres   | 128M      | 64M             |
| authelia        | 64M       | 32M             |
| adguardhome     | 128M      | 32M             |
| registry        | 128M      | 64M             |
| **Total**       | **960M**  | **352M**        |

The reservations (352M) fit within available RAM. Limits (960M) exceed
physical RAM but Docker only enforces limits under pressure —
reservations are the real floor. With all 6 services on one node, load
average was 72.95 (saturated). After redistributing 3 services to
rpi3b-2, load dropped to ~2.

### Redistributed layout:

| Node      | Services                                      |
|-----------|-----------------------------------------------|
| rpi3b-1   | NPM, guacamole, guac-postgres, authelia, adguardhome, registry |
| rpi3b-2   | crowdsec, crowdsec-grafana, guacd             |
| rpi3b-3   | (provisioning — pending rejoin)               |
| rpi3b-4   | (empty in this stack)                         |

### Constraint-based redistribution in compose

Change `node.hostname == rpi3b-1` to `node.hostname == rpi3b-2` for
services that can be moved. Services with local volume mounts
(guac-postgres on `/mnt/ssd-slow`, NPM on `/opt/npm_local`) cannot be
moved without migrating the volume. Services on GlusterFS
(crowdsec, grafana) can be moved freely.

## Compose File Location

The security stack compose is at `/home/arkantu/produccion/security-stack-rpi3b.yml`
on rpi3b-1 (.101). The custom Guacamole image is referenced at line ~90:
`192.168.0.101:5555/guacamole-arm64:1.6.0-jdk17`.