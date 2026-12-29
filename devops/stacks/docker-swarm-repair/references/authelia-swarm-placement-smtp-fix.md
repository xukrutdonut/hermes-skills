# Authelia Swarm Placement Constraint + SMTP Startup Check Fix

Session: 2026-09-14. Authelia service stuck at 0/1 replicas in a 2-node
Docker Swarm (rpi3b-1 + rpi3b-2). Two independent failures: wrong node
placement (bind mount missing) and SMTP notifier startup check fatal
(DNS unresolvable from container).

## Architecture

```
security-stack-rpi3b (7 services, deployed on 2-node swarm):
├── npm           jc21/nginx-proxy-manager:latest   80/81/443
├── authelia      authelia/authelia:latest           9091
├── adguardhome   adguard/adguardhome:latest         53/3000
├── crowdsec      crowdsecurity/crowdsec:latest      6060/8080
├── crowdsec-grafana  grafana/grafana-oss:latest     3456
├── guacamole     192.168.0.101:5555/guacamole:...   8083/4822
└── registry      registry:2                         5555
```

Authelia bind mount: `/mnt/rpi3b-gluster/security-stack/authelia:/config`
This path exists on rpi3b-1 but NOT on rpi3b-2.

## Problem 1: Wrong Node Placement (Bind Mount Not Found)

### Symptom

```
docker service ps security-stack-rpi3b_authelia --no-trunc
# Rejected 5 minutes ago  "invalid mount config for type \"bind\":
#   bind source path does not exist: /mnt/rpi3b-gluster/security-stack/authelia"
# Node: rpi3b-2
```

The service had NO placement constraint, so Swarm scheduled it on
rpi3b-2 where the GlusterFS mount doesn't exist.

### Fix: Add placement constraint to stack file

```yaml
authelia:
  image: authelia/authelia:latest
  # ...
  deploy:
    mode: replicated
    replicas: 1
    placement:
      constraints:
        - node.hostname == rpi3b-1   # <-- ADD THIS
    resources:
      limits:
        memory: 150M
```

Then redeploy:

```bash
docker stack deploy -c security-stack-rpi3b.yml security-stack-rpi3b
```

**Lesson**: Any service with a bind mount to a node-specific path (GlusterFS,
local SSD, USB device) MUST have a placement constraint pinning it to the
node where that path exists. Without it, Swarm may schedule on any node
and the task will be Rejected with "bind source path does not exist."

## Problem 2: SMTP Notifier Startup Check Fatal (DNS Timeout)

### Symptom

After fixing placement, Authelia starts, runs for ~20 seconds, then
shuts down:

```
level=info  msg="Authelia v4.39.26 is starting"
level=info  msg="Storage schema is already up to date"
level=error msg="Error occurred running a startup check"
  error="failed to dial connection: dial tcp: lookup smtp.gmail.com: i/o timeout"
  provider=notification
level=fatal msg="One or more providers had fatal failures performing startup checks"
  providers="[notification]"
```

The host can resolve `smtp.gmail.com` (via `getent hosts` returns an
IPv6 address), but the container cannot — Docker's embedded DNS
(127.0.0.11) forwards to the host's resolver (AdGuardHome at
192.168.0.102), which apparently can't resolve external domains for
the container's DNS queries (likely an IPv6/IPv4 mismatch or AdGuard
config issue).

### Fix: Disable the startup check for the notifier

In Authelia's `configuration.yml`:

```yaml
notifier:
  disable_startup_check: true    # <-- ADD THIS
  smtp:
    host: smtp.gmail.com
    port: 587
    username: arkantu@gmail.com
    password: "<app-password>"
    sender: "Authelia <arkantu@gmail.com>"
```

Then restart the service:

```bash
docker service update --force security-stack-rpi3b_authelia
```

After the fix, Authelia logs show:

```
level=info msg="Startup complete"
level=info msg="Listening for non-TLS connections on '[::]:9091' path '/'"
```

And stays up (1/1 replicas).

**Lesson**: Authelia's startup checks are fatal by default — if any
provider's check fails, the entire process exits. When a provider
depends on external network/DNS that may not be reachable from the
container, add `disable_startup_check: true` for that provider.
The service itself still works; it just won't crash if the SMTP
server is unreachable at startup.

**Note**: The `jwt_secret` and `notifier.smtp.host`/`notifier.smtp.port`
config keys are deprecated in Authelia 4.38+ (auto-mapped to
`identity_validation.reset_password.jwt_secret` and
`notifier.smtp.address` respectively). They still work but produce
warnings. Not urgent to migrate.

## Copying Stack Files to Remote Hosts Without sftp

`scp` failed on rpi3b-1 with `bash: line 1: /usr/lib/sftp-server: No such
file or directory` (sftp-server package not installed). Workaround:

```bash
cat /local/path/security-stack-rpi3b.yml \
  | ssh arkantu@192.168.0.101 'cat > /home/arkantu/produccion/security-stack-rpi3b.yml'
```

This uses only the SSH channel (no SFTP subsystem needed).

## Swarm Ingress Port Testing from the Host

### `curl 127.0.0.1:<port>` does NOT work for swarm-published ports

Swarm ingress publishes ports on `*:<port>` (all interfaces via iptables
DNAT to the docker_gwbridge IP, typically 172.18.0.2), NOT on
`127.0.0.1:<port>`. So:

```bash
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' https://127.0.0.1:443/
# curl: (7) Failed to connect to 127.0.0.1 port 443  -- FAILS even though port is "listening"
```

`ss -tlnp` shows `LISTEN *:443` (all interfaces) but the iptables DNAT
rule sends traffic to `172.18.0.2:443` (the ingress proxy), bypassing
`127.0.0.1`.

### Correct testing pattern

Use `--resolve` with the SNI hostname pointing to the docker_gwbridge
IP (172.18.0.2):

```bash
# Test HTTPS with proper SNI (from the swarm host itself):
curl -sS -D- -o /dev/null --max-time 15 -k \
  --resolve "seafile.serviciosylaboratoriodomestico.site:443:172.18.0.2" \
  https://seafile.serviciosylaboratoriodomestico.site/

# Or from another host on the LAN, use the host's real IP:
curl -sS -D- -o /dev/null --max-time 15 -k \
  --resolve "seafile.serviciosylaboratoriodomestico.site:443:192.168.0.101" \
  https://seafile.serviciosylaboratoriodomestico.site/
```

For NPM specifically, testing without SNI gives TLS error
"unrecognized name" (normal — NPM routes by SNI, no default cert for
bare IP).

### Testing from inside the container

```bash
docker exec <npm-container> curl -sS -o /dev/null -w 'HTTP %{http_code}\n' \
  http://127.0.0.1:81/
# HTTP 200 — NPM admin panel
```

This works because inside the container, 127.0.0.1 refers to the
container's own loopback, where nginx listens directly.

## Verifying the Full Proxy Chain

After Authelia is up, verify the Seafile proxy chain:

```bash
# 1. HTTPS with SNI → should get 302 redirect to Authelia login
curl -sS -D- -o /dev/null --max-time 15 -k \
  --resolve "seafile.serviciosylaboratoriodomestico.site:443:192.168.0.101" \
  https://seafile.serviciosylaboratoriodomestico.site/
# Expected: HTTP/2 302, location: https://auth.serviciosylaboratoriodomestico.site/...

# 2. Follow redirect → should get 200 (Authelia login page)
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' --max-time 15 -k -L \
  --resolve "seafile.serviciosylaboratoriodomestico.site:443:192.168.0.101" \
  --resolve "auth.serviciosylaboratoriodomestico.site:443:192.168.0.101" \
  https://seafile.serviciosylaboratoriodomestico.site/
# Expected: HTTP 200
```

## NPM Relocation: .105 → .101

In this session, NPM was removed from .105 (where it ran as a standalone
docker-compose container `docker-compose-app-1`) and is now served
exclusively from .101 as part of the `security-stack-rpi3b` swarm stack
(service `security-stack-rpi3b_npm`).

The proxy host for `seafile.serviciosylaboratoriodomestico.site` was
already configured in .101's NPM (proxy_host/4.conf), pointing to
`192.168.0.105:8300` with:
- SSL cert npm-34 (Let's Encrypt)
- Authelia auth_request via `include /data/nginx/custom/authelia.conf`
- Custom locations for `/seafdav/` (→ :8301) and `/seafhttp` (→ :8302)
- Force SSL redirect
- Access control: Authelia bypass for API paths (`/api2/`, `/api/`,
  `/seafhttp/`, `/seafdav/`, `/media/`, `/notification.*`)