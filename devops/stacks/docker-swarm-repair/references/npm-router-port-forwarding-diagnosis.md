# NPM + Router Port-Forwarding Diagnosis

Session: 2026-09-24. User reported "jupyter is down" — the actual root cause
was the router not forwarding ports 80/443 to the NPM host, breaking ALL
external access to every domain behind NPM, not just JupyterHub.

## Symptom

User says a specific service (e.g. jupyter.neuropedialab.org) is down. The
service itself and NPM are both healthy — the break is at the router level.

## Three-Tier Isolation Pattern

When a domain doesn't load, test at three levels to isolate the failure point:

### Tier 1: External curl (from the agent's host, simulating the user)

```bash
curl -sS -o /dev/null -w 'HTTP %{http_code} %{time_total}s\n' \
  --max-time 10 https://<domain>/
```

If this fails with "Connection refused" or timeout, the problem is NOT the
backend service. Move to tier 2.

### Tier 2: Local --resolve test (bypasses DNS + router, hits NPM directly)

SSH into the NPM host and test with --resolve to localhost:

```bash
ssh arkantu@<npm-host> '
  curl -sS -o /dev/null -w "HTTP %{http_code} %{time_total}s\n" \
    --max-time 5 --resolve <domain>:443:127.0.0.1 https://<domain>/
'
```

If this returns a valid HTTP code (e.g. 302), NPM is healthy and the proxy
host config + certificate are correct. The problem is upstream of NPM
(router or ISP). If this also fails, investigate NPM itself (nginx config,
cert validity, proxy host DB entry).

### Tier 3: nc to public IP (confirms router forwarding)

```bash
nc -zv -w5 <public-ip> 443
nc -zv -w5 <public-ip> 80
```

"Connection refused" on both 80 and 443 confirms the router is not
forwarding these ports to the NPM host. Check:
- Router port-forwarding rules (may have been reset after router reboot)
- Whether the public IP has changed (compare `curl ifconfig.me` from the
  NPM host against the DNS resolution of the domain)
- ISP-level port blocking

## Key Technique: NPM SQLite DB Inspection Without sqlite3

NPM hosts (especially Pi 3B running jc21/nginx-proxy-manager) often don't
have `sqlite3` installed. The NPM container also lacks it. Three approaches:

### Approach 1: docker cp + Python on a remote host (most reliable)

```bash
# Copy DB from the NPM container to the NPM host's /tmp
ssh arkantu@<npm-host> "docker cp <npm-container>:/data/database.sqlite /tmp/npm.db"

# Copy it locally (cat over SSH, since scp may fail if sftp-server is missing)
ssh arkantu@<npm-host> "cat /tmp/npm.db" > /tmp/npm.db

# Query with Python sqlite3 locally
python3 -c "
import sqlite3, json
conn = sqlite3.connect('/tmp/npm.db')
c = conn.cursor()
c.execute('SELECT id, domain_names, forward_host, forward_port, forward_scheme, '
          'certificate_id, enabled, ssl_forced, allow_websocket_upgrade '
          'FROM proxy_host')
for row in c.fetchall():
    print(row)
"
```

Note: `scp` may fail with "No such file or directory" for sftp-server on
minimal hosts. Use `ssh ... "cat /tmp/npm.db" > /tmp/npm.db` instead.

### Approach 2: strings + grep (quick fallback, no Python needed)

```bash
ssh arkantu@<npm-host> "docker cp <npm-container>:/data/database.sqlite /tmp/npm.db"
ssh arkantu@<npm-host> "strings /tmp/npm.db | grep -iE '\.(org|com|es|io|site)' | head -30"
```

This shows domain names embedded in the DB but doesn't give structured
forward_host/port mapping.

### Approach 3: Install sqlite3 in the NPM container (slow, not recommended)

```bash
docker exec <npm-container> sh -c 'apt-get update -qq && apt-get install -y -qq sqlite3'
```

This is extremely slow on ARM SBCs (60s+ timeout) and pollutes the
container. Avoid unless other approaches are impossible.

## Verifying NPM Proxy Host Config

Once you can query the SQLite DB, check:

1. **proxy_host table**: Does an entry exist for the domain? Check
   `forward_host`, `forward_port`, `forward_scheme` match the backend
   service. Check `enabled=1` and `ssl_forced` and `certificate_id`.

2. **Certificate validity**: Check the cert referenced by `certificate_id`:
   ```bash
   docker exec <npm-container> sh -c '
     openssl x509 -in /etc/letsencrypt/live/npm-<cert_id>/fullchain.pem \
       -noout -dates -subject
   '
   ```

3. **nginx conf on disk**: The proxy host conf should exist at
   `/data/nginx/proxy_host/<id>.conf` inside the container. Verify it
   exists and has correct `server_name`, `ssl_certificate`, and
   `proxy_pass` (via `include conf.d/include/proxy.conf` + the
   `$server`/`$port` variables).

4. **nginx -T**: Dump the full effective config to verify the server block
   is loaded:
   ```bash
   docker exec <npm-container> sh -c 'nginx -T 2>&1 | grep -A5 "<domain>"'
   ```

## Verifying the Backend Service Independently

Always confirm the backend is healthy separately from NPM:

```bash
# SSH into the backend host and curl the service port directly
ssh arkantu@<backend-host> '
  curl -sS -o /dev/null -w "HTTP %{http_code}\n" \
    --max-time 5 http://localhost:<port>/
'
```

In this session, JupyterHub on .105:8001 returned HTTP 302 (redirect to
login) — healthy. The issue was purely the router not forwarding 80/443.

## Pitfall: Know Which Host Runs NPM

In this homelab, NPM runs on .101 (security-stack-rpi3b_npm), NOT on .105.
The .105 host has a separate NPM instance (docker-compose-app-1) that is
empty (no proxy hosts configured). When diagnosing "domain X is down",
first identify which host runs the production NPM by checking:

```bash
# On the swarm manager (.105):
docker service ls | grep -iE 'npm|nginx-proxy'
# Or check all hosts:
ssh arkantu@<host> "docker ps --format '{{.Names}} {{.Image}}' | grep nginx-proxy-manager"
```

Do NOT waste time inspecting NPM on the wrong host. The user's correction
("npm esta en 101") during this session prompted the redirect.

## Diagnostic Flow Summary

```
Domain not loading?
  |
  ├─ curl https://<domain>/ from outside → fails?
  |    └─ Is it ALL domains or just one?
  |         ├─ ALL domains → router/ISP issue (tier 3: nc public IP)
  |         └─ ONE domain → NPM proxy host or backend issue
  |
  ├─ ssh NPM host, curl --resolve <domain>:443:127.0.0.1 → works?
  |    ├─ YES → NPM healthy, problem is router port-forwarding
  |    └─ NO → NPM issue (check proxy_host DB, certs, nginx conf)
  |
  └─ ssh backend host, curl http://localhost:<port>/ → works?
       ├─ YES → backend healthy, problem is NPM or router
       └─ NO → backend service issue (check docker service logs)
```