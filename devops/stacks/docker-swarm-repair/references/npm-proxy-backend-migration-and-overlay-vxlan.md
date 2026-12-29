# NPM Proxy Backend Migration & Inter-Node VXLAN Breakage

Session: 2026-09-29. Seafile migrated from .105 to .193 but NPM's proxy_host
still pointed to .105 — seafile-cli got network errors. Additionally, a broken
VXLAN overlay between .101 and .103 prevented NPM from reaching Authelia via
the overlay network.

## Problem 1: NPM proxy_host Stale After Backend Migration

### Symptom

`seafile-cli` cannot connect to the Seafile domain. `curl` to the domain
returns HTTP 000 (timeout). The backend service is confirmed running on the
new host (.193) with correct ports open, but NPM still proxies to the old
host (.105) where the ports are now closed.

### Diagnosis

1. **Check where the backend actually runs**:
   ```bash
   docker service ls --format '{{.Name}} {{.Status}}' | grep seafile
   # Verify placement with:
   docker service ps <seafile-service> --no-trunc | head -3
   ```

2. **Check NPM's proxy_host configuration**:
   ```bash
   # Find the NPM container
   CID=$(ssh arkantu@<npm-node> "docker ps --filter name=npm --format '{{.ID}}'")
   
   # Inspect the SQLite DB with Python (sqlite3 CLI not in the container)
   ssh arkantu@<npm-node> "sudo docker exec $CID python3 -c \"
   import sqlite3
   conn = sqlite3.connect('/data/database.sqlite')
   c = conn.cursor()
   c.execute('SELECT id, domain_names, forward_host, forward_port, advanced_config FROM proxy_host')
   for row in c.fetchall():
       print(f'ID={row[0]} domains={row[1]} -> {row[2]}:{row[3]}')
       if row[4]: print(f'  advanced_config: {row[4][:200]}')
   conn.close()
   \""
   ```

3. **Check the generated nginx conf on disk**:
   ```bash
   ssh arkantu@<npm-node> "sudo docker exec $CID cat /data/nginx/proxy_host/<ID>.conf" | grep proxy_pass
   ```

### Fix: Update NPM DB via Python sqlite3

When NPM API credentials are unknown (login returns "Invalid email or
password"), update the `proxy_host` table directly:

```bash
ssh arkantu@<npm-node> "sudo docker exec $CID python3 -c \"
import sqlite3
conn = sqlite3.connect('/data/database.sqlite')
c = conn.cursor()

# Update forward_host
c.execute(\\\"UPDATE proxy_host SET forward_host = '192.168.0.<new-ip>' WHERE id = <proxy-host-id>\\\")

# Also check advanced_config for stale IP references
c.execute(\\\"SELECT advanced_config FROM proxy_host WHERE id = <proxy-host-id>\\\")
row = c.fetchone()
if row and row[0] and '192.168.0.<old-ip>' in row[0]:
    new_config = row[0].replace('192.168.0.<old-ip>', '192.168.0.<new-ip>')
    c.execute(\\\"UPDATE proxy_host SET advanced_config = ? WHERE id = <proxy-host-id>\\\", (new_config,))
    print('Updated advanced_config')

conn.commit()
conn.close()
print('Done')
\""
```

**Important**: The `advanced_config` field may contain inline upstream blocks
or proxy_pass directives that also reference the old IP. Always check and
update both `forward_host` and `advanced_config`.

### Fix: Update the nginx conf on disk and reload

The DB update changes what NPM shows in its UI, but the live nginx conf file
on disk is not automatically regenerated until a restart or config reload
trigger. Update it directly and reload:

```bash
# Update proxy_pass in the conf file
ssh arkantu@<npm-node> "sudo docker exec $CID sed -i 's/192.168.0.<old-ip>/192.168.0.<new-ip>/g' /data/nginx/proxy_host/<ID>.conf"

# Test and reload
ssh arkantu@<npm-node> "sudo docker exec $CID nginx -t && sudo docker exec $CID nginx -s reload"
```

### Verification

```bash
# Test the domain from the NPM node
curl -sk -o /dev/null -w 'HTTP %{http_code} time=%{time_total}s\n' \
  --resolve <domain>:443:127.0.0.1 https://<domain>/api2/ping/

# Or test the backend directly from the NPM container
ssh arkantu@<npm-node> "sudo docker exec $CID curl -sS -o /dev/null -w 'HTTP %{http_code}\n' http://192.168.0.<new-ip>:<port>/"
```

## Problem 2: Broken Inter-Node VXLAN Overlay

### Symptom

After fixing the NPM proxy_host, `curl` to the domain still returns HTTP 000
(timeout). The backend is reachable from the NPM container (direct curl to
`<new-ip>:<port>` works), but the domain itself doesn't respond. NPM nginx
error logs show `auth_request` 499 errors.

### Root Cause: VXLAN Overlay Between Specific Node Pairs Is Broken

In this swarm (RPi3B nodes with 1GB RAM), the VXLAN overlay network between
certain node pairs can break. The overlay DNS still resolves (e.g.
`authelia.security-stack-rpi3b_default` → 10.0.1.12), but TCP connections to
that overlay IP time out. This affects all inter-container communication
between the affected node pair via the overlay network.

NPM uses an `auth_request` subrequest to Authelia for SSO. When NPM (on .101)
cannot reach Authelia (on .103) via the overlay, the auth_request times out,
and nginx returns nothing to the client (HTTP 000 / timeout). The 499 status
in error logs means "client closed the connection" — the client timed out
waiting for the auth_request to complete.

### Diagnosis

```bash
# From the NPM container, test overlay connectivity to Authelia
ssh arkantu@<npm-node> "sudo docker exec $CID python3 -c \"
import socket
s = socket.socket()
s.settimeout(5)
try:
    s.connect(('authelia.security-stack-rpi3b_default', 9091))
    print('OK: overlay reachable')
except Exception as e:
    print(f'FAIL: {e}')
s.close()
\""

# Also test by IP
ssh arkantu@<npm-node> "sudo docker exec $CID python3 -c \"
import socket
s = socket.socket()
s.settimeout(5)
try:
    s.connect(('10.0.1.12', 9091))
    print('OK: overlay IP reachable')
except Exception as e:
    print(f'FAIL: {e}')
s.close()
\""

# Test via published port (host mode) — this bypasses the overlay
ssh arkantu@<npm-node> "curl -sS -o /dev/null -w 'HTTP %{http_code}' --max-time 5 http://192.168.0.103:9091/"
# If published port works but overlay doesn't → VXLAN is broken
```

### Fix: Co-locate Dependent Services on the Same Node

Move the dependency (Authelia) to the same node as the consumer (NPM) so
overlay communication stays local (loopback, no VXLAN needed):

```bash
docker service update <authelia-service> \
  --constraint-rm "node.hostname == <old-node>" \
  --constraint-add "node.hostname == <npm-node>" \
  --force
```

**Why this works**: When two containers on the same node communicate via the
overlay network, Docker uses the local loopback — no VXLAN tunnel is needed.
The inter-node VXLAN breakage only affects cross-node overlay traffic.

**Data portability**: If Authelia uses GlusterFS for its `/config` volume
(common in this homelab), moving it to another node loses no data — the
GlusterFS mount is available on all swarm nodes.

### Verification

```bash
# Authelia should now be reachable via overlay from NPM
ssh arkantu@<npm-node> "sudo docker exec $CID curl -sS -o /dev/null -w 'HTTP %{http_code} time=%{time_total}s\n' --max-time 5 http://authelia.security-stack-rpi3b_default:9091/"
# Expect: HTTP 401 (correct — no session, auth_request works)

# Full domain test
curl -sk -o /dev/null -w 'HTTP %{http_code} time=%{time_total}s\n' \
  --resolve <domain>:443:127.0.0.1 https://<domain>/
# Expect: HTTP 302 (redirect to Authelia login) or HTTP 200
```

## NPM proxy_host Table Schema (Quick Reference)

| Field             | Type   | Description                                      |
|-------------------|--------|--------------------------------------------------|
| id                | int    | Primary key, also used as conf filename (ID.conf)|
| domain_names      | json   | JSON array of domain names                       |
| forward_host      | string | Backend host IP or hostname                      |
| forward_port      | int    | Backend port                                     |
| forward_scheme    | string | http or https                                    |
| advanced_config   | string | Raw nginx directives appended to the server block|
| caching_enabled   | bool   |                                                  |
| block_exploits    | bool   |                                                  |
| allow_websocket   | bool   | ALL proxy hosts should have this enabled         |

## Diagnostic Flow: Service Behind NPM Returns HTTP 000

1. **Is the backend running?** `docker service ls` + `docker service ps`
2. **Does NPM point to the right backend?** Check `proxy_host` table in SQLite DB
3. **Is the backend reachable from NPM container?** Direct curl to `<ip>:<port>`
4. **Does NPM use auth_request (Authelia)?** Check the conf for `auth_request`
5. **Is Authelia reachable via overlay from NPM?** Socket connect test
6. **Is the overlay broken between NPM's node and Authelia's node?** Compare overlay vs published port reachability
7. **Fix**: Update stale IPs in DB+conf, co-locate services if overlay is broken