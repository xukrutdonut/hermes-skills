# NPM Proxy Config Drift & Homer Dashboard Setup

## NPM (Nginx Proxy Manager) Config Drift

### Problem

NPM's SQLite database has the correct forward_host/forward_port for a proxy
host, but the generated nginx `.conf` file in `/data/nginx/proxy_host/N.conf`
still references an old port. NPM does not always regenerate nginx configs
after a DB update, leading to 502 Bad Gateway.

### Symptoms

- `curl -sk https://<domain>` returns 502 Bad Gateway
- NPM admin UI shows correct backend host:port
- `docker exec <npm> cat /data/nginx/proxy_host/N.conf` shows wrong port in
  `proxy_pass` or `set $port`
- `docker exec <npm> tail /data/logs/proxy-host-N_error.log` shows
  `connect() failed (111: Connection refused)` to the old port

### Diagnosis

```bash
# Find which conf handles the domain
docker exec <npm> grep -r "server_name <domain>" /data/nginx/proxy_host/

# Check the proxy_pass / forward port in that conf
docker exec <npm> cat /data/nginx/proxy_host/N.conf | grep -E "proxy_pass|set \$port|set \$server"

# Cross-check with NPM's SQLite DB
docker cp <npm>:/data/database.sqlite /tmp/npm_db.sqlite
python3 -c "
import sqlite3
conn=sqlite3.connect('/tmp/npm_db.sqlite')
c=conn.cursor()
c.execute('SELECT id, domain_names, forward_host, forward_port FROM proxy_host')
for r in c.fetchall(): print(r)
"
```

### Fix: Patch conf file + reload nginx

```bash
# Patch the stale port directly
docker exec <npm> sed -i 's/<old-ip>:<old-port>/<new-ip>:<new-port>/g' \
  /data/nginx/proxy_host/N.conf

# Verify
docker exec <npm> grep proxy_pass /data/nginx/proxy_host/N.conf

# Test config syntax
docker exec <npm> nginx -t

# Reload (may hang over SSH on ARM SBCs — run in background)
docker exec <npm> nginx -s reload &

# Verify after 2-3 seconds
curl -sk -o /dev/null -w "%{http_code}" https://<domain>
```

### Pitfalls

- **nginx -s reload hangs over SSH**: The reload signal can block on ARM SBCs.
  Run it in background (`&`) and wait 2-3 seconds before testing.
- **NPM API requires auth**: To use the REST API you need a JWT token from
  `POST /api/tokens`. If you don't know the admin password, patch the conf
  file directly. The DB file is at `/data/database.sqlite` inside the
  container; `sqlite3` is not installed in the NPM container, so `docker cp`
  it out and read with Python's `sqlite3` module.
- **NPM user table**: The `auth` table has no `email` column — emails are in
  the `user` table. `auth` stores tokens/secrets keyed by `user_id`.

## Homer Dashboard Setup on Bind Mounts

### Problem

When deploying Homer (`b4bz/homer`) with a bind mount for `/www/assets`, the
directory may only contain `config.yml` but be missing the default assets
(`manifest.json`, `icons/`, `themes/`). This causes:
- 404 on `assets/manifest.json` — breaks the PWA service worker
- Blank page or broken layout in the browser
- Service worker (`sw.js`) precache fails, leaving the app in a stale state

### Fix: Copy default assets from the image

Homer ships default assets at `/www/default-assets/` inside the container.
Copy them to the bind mount, preserving any existing `config.yml`:

```bash
docker exec $(docker ps -q --filter name=homer) sh -c '
  cp -r /www/default-assets/icons /www/assets/
  cp /www/default-assets/manifest.json /www/assets/
  cp -r /www/default-assets/themes /www/assets/
  cp /www/default-assets/custom.css.sample /www/assets/
'
```

### Homer config from GitOps

Production Homer configs are version-controlled in the `produccion` repo
(e.g. `homer-lab-stack/config.yml`). Always deploy the config from the repo,
not a hand-written stub:

```bash
# Copy the full config from the repo to the bind mount on the manager
scp /home/arkantu/produccion/homer-lab-stack/config.yml \
  arkantu@<manager-ip>:/mnt/.../swarm-storage/homer-lab/config.yml
```

### Reviving a saved Homer stack after the storage moved

A saved `homer-*-stack.yml` often points at a named volume whose NFS
`driver_opts` name the previous NAS layout (`addr=<nas>,device=:/mnt/Espacio-Servidor/...`).
After a NAS migration that export no longer exists and the task never
converges — the dashboard is simply absent, with no error in
`docker stack deploy`. Bring it back on the storage that exists now:

```bash
# 1. What is actually exported / mounted today?
ssh user@<nas> 'exportfs -s'
ssh user@<target-node> 'mount | grep gv1; ls -la /mnt/gv1/swarm-storage/<app>'

# 2. Swap the dead NFS volume for a bind mount on the gluster mount
#    volumes:
#      - /mnt/gv1/swarm-storage/homer-casa:/www/assets

# 3. Restore the config from the saved repo copy...
scp produccion/homer-casa-stack/config.yml user@<manager>:...

# 4. ...and verify what Homer serves equals the saved file
curl -s http://<node>:8082/assets/config.yml | md5sum
md5sum produccion/homer-casa-stack/config.yml   # must match
```

Notes that cost time:
- The gluster dir holds `config.yml`, `custom.css`, `custom.js`, `icons/`,
  `themes/` **directly** — there is no `assets/` subdirectory, so a mount
  copied from an old `.../configs/<app>/assets` path lands on a path that does
  not exist. Mount the dir that really holds the files.
- A `config.yml` of 0 bytes is a wipe (Homer then renders an empty dashboard),
  not an intentional blank. Restore it and rename the empty one as evidence.
- `config.yml.backup*` siblings are older than the repo copy; diff sizes and use
  the repo copy as authoritative.
- Homer has no NPM proxy host by default — check `/data/nginx/proxy_host/` for
  the name before telling the user it is reachable at a domain; otherwise give
  the IP:port URL.

### Pitfalls

- **Icon filename mismatch**: Config may reference `github-homelab-200.png`
  but only `github-homelab-icon.png` exists in the bind mount. Fix the config
  to reference the existing file, or copy/rename the icon.
- **Service Worker caching**: Homer uses a PWA service worker (`sw.js`) that
  aggressively caches assets. After changing config.yml, the browser may
  still show the old config. Users need to hard-refresh
  (Ctrl+Shift+R) or unregister the service worker in DevTools.
- **Bind mount path**: Homer mounts the bind at `/www/assets`, and serves
  `config.yml` from `/www/assets/config.yml`. The `index.html` is served
  from `/www/index.html` (inside the image, not the bind mount).
- **GlusterFS startup latency**: Homer's startup script (`_startup.sh` in
  bundled images like flcontainers/guacamole) performs `rm -f`, `cp -r`,
  `chown -R` on the data directory. On GlusterFS these operations are 3-5x
  slower than local disk. A container showing "health: starting" for 3-5
  minutes is normal, not a hang.

## NPM Proxy Host Discovery Cheatsheet

```bash
# List all proxy host domains and their backend targets
docker exec <npm> sh -c '
  for f in /data/nginx/proxy_host/*.conf; do
    domain=$(grep "server_name" $f | head -1 | sed "s/.*server_name //;s/;//")
    backend=$(grep -E "proxy_pass|set \$port" $f | head -1)
    echo "$domain -> $backend"
  done
'

# Find which proxy host serves a specific port
docker exec <npm> grep -rl ":<port>" /data/nginx/proxy_host/

# Find which proxy host serves a specific domain
docker exec <npm> grep -rl "server_name <domain>;" /data/nginx/proxy_host/
```