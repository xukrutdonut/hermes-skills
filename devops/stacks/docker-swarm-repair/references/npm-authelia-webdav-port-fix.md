# NPM + Authelia: WebDAV 404 from Swapped Ports & auth_request Interference

## Problem

Zotero (or any WebDAV client) gets HTTP 404 on PUT to
`https://seafile.example.com/seafdav/zotero/<file>.zip`. The Seafile
WebDAV server (`seafdav`) is enabled and responds correctly inside the
host, but external requests never reach it.

## Architecture (multi-layer proxy chain)

```
Internet (84.x.x.x)
  → Router (DNAT port 443 → 192.168.0.103)
    → Docker Swarm ingress routing (the port is published on .103)
      → NPM container (openresty/nginx) running on swarm node .101
        → Authelia auth_request (server-level include)
          → Seafile backend on .105 (ports 8300/8301/8302)
```

Key insight: the machine that publishes port 443 (.103, rpi3b-3 running
AdGuard Home with `network_mode: host`) is NOT the machine where the NPM
container actually runs (.101, rpi3b-1). Docker Swarm ingress routing
bridges them. You must check `docker service ps <npm-service>` to find
which node runs the NPM container, then exec into it on that node.

## Diagnosis Steps

### 1. Confirm the 404 comes from the proxy, not the backend

```bash
# Test the backend directly on the Seafile host
ssh arkantu@<seafile-host> "
  curl -sS -o /dev/null -w 'HTTP %{http_code}' http://127.0.0.1:<webdav-port>/
"
# If this returns 401 (Basic Auth challenge), the backend is fine.
# The 404 is coming from the proxy layer.
```

### 2. Trace which proxy serves the domain

```bash
# On the NPM's host (find it via docker service ps):
ssh arkantu@<npm-host> "
  docker exec <npm-container> grep -rl 'server_name <domain>' /data/nginx/proxy_host/
"
# Returns e.g. /data/nginx/proxy_host/4.conf
```

### 3. Read the proxy host conf — check proxy_pass ports

```bash
docker exec <npm-container> cat /data/nginx/proxy_host/N.conf
```

Look for `location /seafdav/` and `location /seafhttp/` blocks. Verify
the `proxy_pass` ports match the actual Seafile service port mapping:

```bash
# On the Seafile host:
docker service inspect <seafile-service> \
  --format '{{range .Endpoint.Ports}}{{.PublishedPort}}->{{.TargetPort}} {{end}}'
# e.g.: 8300->80 8301->8080 8302->8082
```

Map:
- Published port for container port 80   → web UI
- Published port for container port 8080 → WebDAV (seafdav)
- Published port for container port 8082 → fileserver (seafhttp)

If `/seafdav/` proxies to the fileserver port and `/seafhttp/` proxies to
the WebDAV port, the ports are **swapped** — this is the root cause.

### 4. Check if Authelia's auth_request blocks non-browser clients

The NPM `advanced_config` or a server-level `include /data/nginx/custom/authelia.conf`
adds `auth_request /authelia;` to every location. This redirects
unauthenticated requests to the Authelia login page (HTTP 302). WebDAV
clients like Zotero use HTTP Basic Auth, not browser cookies, so they
cannot pass the Authelia challenge.

Symptom: `/seafdav/` returns 302 redirect to `https://auth.example.com/`
instead of 401 with `WWW-Authenticate: Basic`.

## Fix

### Update NPM's SQLite database (advanced_config column)

The `advanced_config` column in the `proxy_host` table stores the custom
nginx location blocks as a JSON string. Update it with corrected ports and
`auth_request off`:

```bash
# Get a JWT token first
TOKEN=$(curl -sS -X POST http://127.0.0.1:81/api/tokens \
  -H "Content-Type: application/json" \
  -d '{"identity":"<email>","secret":"<password>"}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['token'])")

# GET current config to preserve all fields
curl -sS http://127.0.0.1:81/api/nginx/proxy-hosts/<id> \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool

# PUT with updated advanced_config (include all existing fields)
curl -sS -X PUT http://127.0.0.1:81/api/nginx/proxy-hosts/<id> \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"domain_names":[...],"forward_scheme":"http","forward_host":"...","forward_port":...,
       "certificate_id":...,"ssl_forced":true,"caching_enabled":false,
       "block_exploits":true,"http2_support":true,"allow_websocket_upgrade":true,
       "hsts_enabled":false,"hsts_subdomains":false,
       "advanced_config":"location /seafdav/ {\n    auth_request off;\n    proxy_pass http://<host>:<webdav-port>/seafdav/;\n    ...\n}\nlocation /seafhttp/ {\n    auth_request off;\n    proxy_pass http://<host>:<fileserver-port>/;\n    ...\n}\ninclude /data/nginx/custom/authelia.conf;",
       "enabled":true}'
```

The PUT triggers NPM to regenerate the nginx conf file and reload nginx.

### Alternative: direct DB update + manual nginx reload

If the API PUT times out (common on ARM SBCs over SSH), update the DB
directly with node + better-sqlite3 (sqlite3 CLI is not in the NPM image):

```bash
docker exec <npm-container> node -e "
const Database = require('better-sqlite3');
const db = new Database('/data/database.sqlite');
const stmt = db.prepare('UPDATE proxy_host SET advanced_config = ? WHERE id = ?');
stmt.run('...new config...', <id>);
console.log('Rows updated:', stmt.run('...','...').changes);
"
```

After a direct DB update, the conf file is NOT regenerated automatically.
You must either:
- Trigger a PUT via the API (even a no-op PUT regenerates the conf), or
- Manually edit `/data/nginx/proxy_host/N.conf` and run `nginx -s reload`

### Corrected location blocks

```nginx
location /seafdav/ {
    auth_request off;
    proxy_pass http://<seafile-host>:<webdav-published-port>/seafdav/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_request_buffering off;
    client_max_body_size 0;
}
location /seafhttp/ {
    auth_request off;
    proxy_pass http://<seafile-host>:<fileserver-published-port>/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_request_buffering off;
    client_max_body_size 0;
}
include /data/nginx/custom/authelia.conf;
```

Notes:
- `auth_request off` must be inside each location block that should bypass
  Authelia. The server-level `include authelia.conf` applies `auth_request
  /authelia` to all locations by default; the per-location `off` overrides it.
- `proxy_pass .../seafdav/` for WebDAV preserves the path prefix so the
  backend sees `/seafdav/...`. For `seafhttp`, the trailing path is passed
  through naturally.
- `client_max_body_size 0` disables upload limits — essential for Zotero
  which uploads multi-MB zip files.
- `proxy_request_buffering off` streams large uploads instead of buffering.

## Verification

```bash
# Should return 401 with WWW-Authenticate: Basic (NOT 302, NOT 404)
curl -sS -v -k https://<domain>/seafdav/ 2>&1 | grep -iE '< HTTP|< www-authenticate'

# PUT should also get 401 (auth challenge), not 404
curl -sS -v -k -X PUT --data "test" https://<domain>/seafdav/zotero/test.zip 2>&1 | grep -iE '< HTTP|< www-authenticate'

# Root / should still redirect to Authelia (unchanged behavior)
curl -sS -v -k https://<domain>/ 2>&1 | grep -iE '< HTTP|< location'
```

## Pitfalls

- **Swarm ingress vs container location**: The host that publishes the port
  (e.g. .103 with `network_mode: host` AdGuard) is often not the host where
  the NPM container runs. Always use `docker service ps <npm-service>` to
  find the actual node, then SSH there to exec into the container.
- **SSH host key changes across reboots**: Raspberry Pi nodes may get new
  SSH host keys after reboots (especially if re-provisioned). Use
  `ssh-keygen -R <ip>` or `-o StrictHostKeyChecking=no` to bypass.
- **NPM API PUT timeout on ARM SBCs**: The PUT endpoint can hang for 30+ s
  while NPM regenerates configs and reloads nginx. Use a longer timeout or
  update the DB directly and manually reload.
- **NPM admin credentials**: The NPM user table stores emails in `user`, not
  `auth`. Default `admin@example.com` / `changeme` almost never works on a
  real deployment — check the `user` table: `SELECT email FROM user`.
- **seafdav.conf inside the container**: The Seafile `seafdav.conf` is at
  `/opt/seafile/conf/seafdav.conf` inside the Seafile container, not on the
  host filesystem. Check it with `docker exec <seafile> cat ...`.
- **Seafile WebDAV auth**: Uses an account-specific token as password, not
  the web login password. The user can generate it in Seafile settings.
  The `WWW-Authenticate: Basic realm="Seafile Authentication"` header
  confirms the WebDAV server is responding correctly.
- **Fileserver 404 on / is normal**: The Seafile fileserver (port 8082 /
  seafhttp) returns 404 on `/` because it only serves specific endpoints
  like `/upload-api/`. Don't confuse this with a misconfigured proxy.