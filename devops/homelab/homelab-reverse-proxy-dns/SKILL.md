---
name: homelab-reverse-proxy-dns
description: Fix homelab DNS (AdGuard), NPM hosts y bucles Authelia.
---

# Homelab reverse proxy & local DNS

Use when a `*.neuropedialab.org` (or `*.serviciosylaboratoriodomestico.site`) name resolves wrong from the LAN, returns 502/404 locally, or you add/remove a reverse-proxied host or local DNS override.

## The two layers (both must agree)

1. **AdGuard Home** (DNS) `192.168.0.102` — container `adguardhome`, `network_mode: host`, config `/opt/adguardhome/conf/AdGuardHome.yaml`. Wildcards: `*.neuropedialab.org -> 192.168.0.101`, `neuropedialab.org -> .101`, same for `*.serviciosylaboratoriodomestico.site`. Exact-domain rewrite beats wildcard.
2. **Nginx Proxy Manager** (HTTP/TLS) `192.168.0.101` — DB `/data/database.sqlite`, generated configs `/data/nginx/proxy_host/<id>.conf`.

Key: removing the NPM host alone does NOT make the domain work — AdGuard still resolves to `.101` and NPM serves its default host (404/TLS fail). Fix the rewrite too.

## Confirm scope before deleting

"Delete the local config for X" branches: NPM host only -> 404/TLS-fail; NPM host + specific AdGuard rewrite to real public IP -> works from LAN; removing wildcard -> breaks every other local service. Ask which (offer the second first).

## Removing an NPM proxy host (correctly)

Deleting only the `.conf` is useless: NPM regenerates from the DB on restart. Delete DB row AND file, then reload.

```sh
c=$(sudo docker ps -q -f name=npm | head -1)
# find id by domain
sudo docker exec $c node -e "const db=require('/app/node_modules/better-sqlite3')('/data/database.sqlite');console.log(JSON.stringify(db.prepare('select id,domain_names,forward_host,forward_port from proxy_host').all()))"
# delete row by id
sudo docker exec $c node -e "const db=require('/app/node_modules/better-sqlite3')('/data/database.sqlite');console.log(db.prepare('delete from proxy_host where id=51').run().changes)"
sudo docker exec $c sh -c "rm -f /data/nginx/proxy_host/51.conf /data/nginx/proxy_host/51.conf.bak"
sudo docker exec $c sh -c "nginx -t && nginx -s reload"
```

- NPM runs as Swarm task on `.101`: container `security-stack-rpi3b_npm.1.<taskid>`, so `docker ps -f name=npm` may not match. Resolve: `ssh -o BatchMode=yes arkantu@192.168.0.101 "docker ps --format '{{.Names}}'" | grep -i npm` (no sudo; user in docker group).
- `sqlite3` CLI usually NOT in container — use `node` + `better-sqlite3`.
- **No-node variant**: pull `/opt/npm_local/data/database.sqlite` to `~/.hermes/cache/scratch/`, edit with local `sqlite3` (`delete from proxy_host where id=<n>`, then `vacuum`), leave `database.sqlite.bak-<svc>` on `.101`, upload via stdin (`ssh ... 'cat > /opt/npm_local/data/database.sqlite' < archivo`), compare `sha256sum | cut -c1-16` both sides BEFORE touching the `.conf`.
- **Deleting the row doesn't delete the cert.** LE cert lives in `certificate` table, orphaned. Check reuse (`select id from proxy_host where certificate_id=<n>`); if unused: `delete from certificate where id=<n>` and `rm -rf /data/letsencrypt/{live,archive,renewal}/npm-<n>*`, else every renew logs "No certificate found with name npm-N".
- **Don't guess table names.** Real schema: `proxy_host`, `certificate`, `dead_host`, `stream`, `redirection_host`, `access_list`, `audit_log`, `user`, `setting` — no `proxy_host_ssl`. List `select name from sqlite_master where type='table'` first.
- After a correct delete, `grep -c '<dominio>' database.sqlite` still >0: historical `audit_log` rows. Don't chase them.
- **Check the on-disk `.conf` vs the DB row.** They diverge both ways (hand-edited file, or DB-only `advanced_config` include never written; compare file mtime vs `modified_on`). nginx serves the FILE, DB wins on restart. File missing the Authelia include while DB has it = host publicly exposed until fixed. Report/back up both before deleting.

## Adding/changing an AdGuard rewrite

`filtering.rewrites` in `AdGuardHome.yaml`, 4-space indent under `  rewrites:`. Specific domain BEFORE wildcard. Back up yaml. Restart container (brief LAN DNS blip; not hot-reloaded).

```yaml
  rewrites:
    - domain: moodle.neuropedialab.org
      answer: 185.77.97.203     # real public A record
      enabled: true
    - domain: '*.neuropedialab.org'
      answer: 192.168.0.101
      enabled: true
```

Then `sudo docker restart adguardhome`.

## WAN DNS caído: el router mata el puerto 53

Symptom: nothing resolves despite internet (ICMP + TCP 80/443 out fine); AdGuard `ServFail 0/0/0`. Cause: router (easybox Vodafone) blocks all port-53 DNS (UDP+TCP) on WAN, both directions. Persistent: **router restart doesn't fix it** — ask if already restarted.

Diagnose in order:
1. `ping -c 3 192.168.0.1` and `ping -c 3 8.8.8.8`.
2. Port 53 from TWO hosts to 8.8.8.8 and 1.1.1.1, UDP and TCP: `dig +time=2 google.com @8.8.8.8`, `dig +tcp ...`; on rpi nodes without `dig`, raw python3 socket.
3. Off-53 alternatives: DoH `curl -sS "https://1.1.1.1/dns-query?name=google.com&type=A" -H "accept: application/dns-json"` (443) and DoT `bash -c "echo > /dev/tcp/1.1.1.1/853"`. 53 dead + 443/853 alive = router kills DNS, not the line.
4. `docker logs adguardhome --tail 15`: `exchange failed upstream=... i/o timeout` = upstream dead, not AdGuard.

Bridge (restore LAN DNS without port 53):
- **AdGuard (.102)**: `upstream_dns` to DoH — `https://1.1.1.1/dns-query`, `https://8.8.8.8/dns-query` (sed anchored on lines `    - 1.1.1.1` / `    - 8.8.8.8` under `upstream_dns:`; yaml root:600, use `sudo -S`). `sudo docker restart adguardhome`.
- **Khazad-dum**: `/etc/systemd/resolved.conf.d/dot.conf` with `DNS=1.1.1.1#one.one.one.one 8.8.8.8#dns.google`, `DNSOverTLS=yes`, `Domains=~.`; `systemctl restart systemd-resolved` (via pkexec). Verify `getent hosts google.com`.

Pitfalls: UFW may drop replies as `ct state invalid` when conntrack empty — confirm with `tcpdump -ni br0 "udp and port 53"` before blaming firewall. AdGuard `ServFail` = upstream dead, not filter. If Vodafone fixes 53, flat upstreams can be restored; DoH/DoT bridge is the stable fix meanwhile.

## Diagnose an application error across the proxy and Swarm

1. `getent hosts <domain>`.
2. Inspect the NPM proxy-host config under `/data/nginx/proxy_host/`; confirm its `server`/`port` target.
3. On a Swarm manager: `docker service ps <service> --no-trunc`, `docker service inspect <service>`; placement constraints may schedule the task on another node. Check the actual running task before attributing behavior to a host.
4. Compare safe unauthenticated GETs to public hostname and direct upstream, preserving the expected `Host` header. Difference = proxy routing or app host config; matching pages only prove both paths reach the same app, not valid credentials.

For login failures never submit real/guessed/synthetic credentials: each failed attempt can increment the lockout counter. Check lockout policy and account state read-only/admin-supported; admin role doesn't necessarily bypass throttling. Reset credentials only after confirming backend and with user authorization.

## Verification (measure, don't assume)

```sh
sudo resolvectl flush-caches           # this host caches via .102
getent hosts <domain>                  # expect the IP you set
curl -sk -o /dev/null -w '%{http_code} %{remote_ip}\n' https://<domain>/ --max-time 20
# other subdomains must still hit .101 (wildcard intact):
getent hosts adhd.neuropedialab.org    # -> 192.168.0.101
# NPM no longer owns it:
sudo docker exec $c sh -c "nginx -T | grep -c 'server_name <domain>'"   # -> 0
# sin depender del DNS:
curl -sk -o /dev/null -w 'HTTP %{http_code}\n' -m 8 --resolve <domain>:443:192.168.0.101 https://<domain>/
# tras borrar: HTTP 000 (sin server block ni cert). Hosts vecinos mantienen su código.
```

- `dig` often absent on hosts; query from workstation or container busybox `nslookup`; `getent hosts` works everywhere.
- Public A records are **round-robin** (e.g. `185.77.97.203` and `91.108.103.122`, NS `dns-parking.com`). A rewrite pins ONE IP -> if Hostinger changes it the rewrite must be updated. Flag when pinning.

## El certificado SERVIDO no es el del DB (vhost con cert caducado)

Symptom: browser "certificate has expired" on one host (e.g. portainer.*) while `curl -k` returns 200 and other subdomains fine. `certificate` table has a valid cert but vhost serves the old one.

Cause: NPM generates `/data/nginx/proxy_host/<id>.conf` ONCE with the literal `ssl_certificate` of that moment. If the row's `certificate_id` was updated (API/DB/UI without regenerating the vhost), nginx still points at `/etc/letsencrypt/live/npm-<viejo>/`.

Diagnose (compare all three):

```sh
# 1. select id,domain_names,certificate_id from proxy_host
# 2. qué cert usa el conf generado
docker exec $npm sh -c 'grep -H ssl_certificate /data/nginx/proxy_host/*.conf'
# 3. qué cert hay en disco y si está vigente
docker exec $npm openssl x509 -in /etc/letsencrypt/live/npm-<N>/fullchain.pem -noout -subject -enddate
```

Fix (30 s, DB already correct):

```sh
docker exec $npm sh -c "cp /data/nginx/proxy_host/<id>.conf{,.bak} && \
  sed -i 's|/letsencrypt/live/npm-VIEJO/|/letsencrypt/live/npm-NUEVO/|g' /data/nginx/proxy_host/<id>.conf && \
  nginx -t && nginx -s reload"
```

`nginx -s reload` is async: immediate `openssl s_client` may still show the old cert for a second. Verify ALWAYS with `curl` WITHOUT `-k` (`tls_verify_result=0` + 200) and the browser; `curl -k` hides exactly the failure. An expired wildcard (`CN=*.dominio`) affects ALL vhosts using it: list with `grep -rl npm-<id> /data/nginx/`.

## New-host error? Separate "proxy host failed" from "cert failed"

When creating a proxy host errors, the host row usually SAVED fine — what failed is the Let's Encrypt request. Check DB (`proxy_host`) and container log `/data/logs/letsencrypt.log` (ACME attempts, overwritten per attempt) before touching the host. If a NEW cert succeeded but an OLD one fails renew with "No certificate found with name npm-N (expected /etc/letsencrypt/renewal/npm-N.conf)", the cert N row is stale DB garbage — delete from `certificate` (and its `/etc/letsencrypt/live/npm-N`) or re-request; otherwise it fails harmlessly every renew cycle.

## WAN reachability for HTTP-01 (most common root cause)

HTTP-01 needs LE to reach the public IP on **port 80**; correct DNS IP is not enough. Test from the internet, never inside the LAN:

```sh
curl -s "https://check-host.net/check-tcp?host=<PUBLIC_IP>:80&max_nodes=3" -H "Accept: application/json"
sleep 12; curl -s "https://check-host.net/check-result/<request_id>" -H "Accept: application/json"
```

- `Connection refused` on a port nothing listens on -> forwarding works (host answered RST).
- `Connection timed out` -> something upstream eats it.
- Plain HTTP client proxies (r.jina.ai, allorigins, codetabs) add their own failures — second signal only; check-host is the source of truth.

Timeout on one port while DMZ forwards others = stale explicit port-forward rule for that port pointing at a dead internal IP (explicit rules override DMZ, timeout not refused) or router's own WAN admin on that port. Fix in router: explicit rules 80+443 -> NPM host IP, replace DMZ once verified (DMZ exposes every service on that host: Guacamole, Portainer, registry, SSH).

End-to-end ACME test without burning an LE rate limit: drop a probe file into NPM webroot `container:/data/letsencrypt-acme-challenge/.well-known/acme-challenge/` and fetch externally (check-host HTTP check). NPM's HTTP vhost may 301 to HTTPS before serving the challenge — the LE log line ("Timeout during connect (likely firewall problem)") tells which failure mode you hit.

## El bypass LAN de Authelia no dispara: las tres capas

Symptom: LAN client sent to Authelia despite `if ($remote_addr ~ ^192\.168\.) { return 204; }` in the snippet. Bypass needs the request to reach NPM with the real client IP. Check three layers in order:

1. **DNS del cliente**: `getent hosts <dominio>` from LAN. If it returns the public IP, traffic leaves via WAN and back; bypass never evaluates. Fix: specific AdGuard (.102) rewrite to the NPM node (.101), not just wildcard. Nodes with own resolver (Khazad-dum uses global DoT) ignore AdGuard — add `/etc/hosts` entry to .101. On Khazad `sudo -n` fails and `pkexec` over SSH without tty hangs; without root write via docker group: `docker run --rm -v /etc/hosts:/hosts alpine sh -c "echo '192.168.0.101 <dominios>' >> /hosts"`.
2. **IP de origen que ve nginx**: with Swarm-published traffic, docker's userland-proxy can mask all clients as the bridge IP (e.g. 172.18.0.1) and `^192\.168\.` never matches. Diagnose: temporary debug location emitting `$remote_addr` + request from LAN. Fix: `"userland-proxy": false` in `/etc/docker/daemon.json` on the node and restart docker (NPM container recreated with another task id — re-resolve the name). Alternative: `real_ip` headers with the bridge range, more fragile.
3. **Firewall del host del upstream**: NPM on .101 `proxy_pass`es to a backend on another node (e.g. .100:8787); if that node's UFW doesn't allow the port from NPM's subnet, vhost answers 502/000 even though bypass fires. From the NPM node: `curl http://<backend>:<puerto>/` and open the rule on the backend host (recipe in skill `homelab-lan-reachability`).

Verify from LAN: `curl -sk -o /dev/null -w '%{http_code}' https://<dominio>/` — 200 = bypass active; 302 to `auth.` = still through Authelia. WAN route must still give 302 (test by resolving to public IP or from outside).

**Los rewrites de AdGuard se pueden perder entre ediciones**: `.102` yaml is rewritten with every security/DoH change and wildcards can vanish (dic-2026: only the hermes-webui rule remained; seafile/HA resolved to the public IP and traffic hairpinned out and back — NPM saw the client's public IP and `^192\.168\.` never fired). Before blaming the snippet, query AdGuard directly: `docker exec adguardhome nslookup <dominio> 127.0.0.1`; public IP = rewrite missing — restore wildcards (backup first) and `docker restart adguardhome`.

**Overlay obsoleto en .193 tras recrear tareas**: `.193` swarm containers can lose inter-container routes (dead IPs, embedded DNS returning deleted-task IPs, `No route to host` between same-network containers). Fix in order: `docker service update --force <svc>` for the stack's three services from the manager (`.105` for servidordomestico), `docker rm -f` old containers still Up, and if embedded DNS still gives dead IPs, `systemctl restart docker` on `.193` (recreates all node tasks). Gluster is NOT the culprit when mount gv1 responds and peers are Connected: a 502 seafile with seahub down and pylibmc `SERVER HAS FAILED` errors is memcached/overlay, not gluster.

## Pitfalls

- **Puertos publicados de Swarm con DNAT huérfano**: LAN traffic to `.101` :80/:443 opens TCP (docker-proxy accepts) but request times out, while local `curl` to `127.0.0.1` works — compare `sudo iptables -t nat -L DOCKER -n` with the task's current IP (`docker inspect <task> --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'`): DNAT rules pointing at a dead container IP intercept before ingress. Delete orphan rules (`iptables -t nat -D DOCKER <n>`, descending order) and `docker service update --force <svc>` to regenerate.
- **Dominio renombrado**: before declaring `sub.dominio` dead, check the `proxy_host` row (`domain_names`): a rename leaves the old domain only as `.conf.bak` on disk. The URL the user uses may be the old one.
- **Alias de varios dominios en un vhost**: no second proxy host needed — issue a new cert with both `domain_names` (`POST /api/nginx/certificates`, HTTP-01) and `PUT` the host with the full list + new `certificate_id`; verify with `curl -sk --resolve` and the served cert's `subject`.
- **Navegador colgado con servidor sano**: all `/api/*` and upstream answer in ms but browser hangs and NPM access log records NO request from it — traffic never arrives: suspect client DNS (Chrome "Seguridad DNS"/DoH ignores AdGuard rewrite and resolves publicly). Isolate with direct LAN URL (`http://<host>:<puerto>`) before touching the proxy.
- Don't remove the shared wildcard rewrite to "fix" one domain — breaks all others.
- Don't trust the on-disk `.conf` alone; the DB is the source of truth on restart.
- Deleting the NPM host without fixing DNS leaves the domain dead locally (404/TLS fail). Both layers, every time.
- **Un cert que no se puede renovar no se arregla renovándolo**: if `POST /certificates/<id>/renew` fails with `The requested dns-<x> plugin does not appear to be installed`, the cert was issued via DNS-01 with a certbot plugin no longer in the image. Issue a new one via HTTP-01 (`meta.dns_challenge: false`) and delete the old after checking no `proxy_host` uses it; reinstalling the plugin only makes sense if you truly need wildcard.
- Before blaming CrowdSec for blocks, check it actually parses something: `docker exec <crowdsec> cscli metrics` (0 lines read = blind) and `/etc/crowdsec/acquis.yaml` points at existing paths. A blind CrowdSec bans nothing no matter the community blocklist (CAPI doesn't apply to traffic).

See `references/exposed-service-hardening.md` to contain a public host already hit by brute force (app log reading, persistent iptables block).

## Vhost (.conf a mano) o API del NPM: elige el método por lo que necesitas

Editing `/data/nginx/proxy_host/<id>.conf` with `docker exec` (or DB + `.conf` together) works when upstream or `set $server/$port` changes, but:

- **A hand-edited `.conf` is lost on the next `PUT`/add via that vhost's API**: NPM regenerates the file from the DB row. If the user edits the `.conf` then saves anything from UI/API (or you PUT the old payload), the change vanishes silently. After a manual edit, do any pending API edit with the updated payload (read the row first and reflect the new upstream) instead of leaving the manual edit as source of truth.
- **A `GET /api/nginx/proxy-hosts` after the change is the cheap check of what the DB says** (`forward_host`, `forward_port`, `certificate_id`, `advanced_config`). If manual `.conf` and row disagree, DB wins on restart: make them agree before declaring success.

If the change is only the upstream (same `server_name`, same cert), the full `PUT` with the payload read from the row preserves `certificate_id` and `advanced_config` (the Authelia `include`) and regenerates the `.conf` correctly; no manual file edit needed.

## Comprobar que el vhost sirve el upstream correcto

`curl` from outside gives 302 via Authelia whether upstream is alive or dead (404/502 only visible after auth or in logs), so a 302 doesn't prove the proxy.

1. Inside the NPM container, `nginx -T`, locate that `server_name` block: `docker exec <npm> sh -c "nginx -T 2>/dev/null | sed -n '<n>,<p>p'"`. Find the effective `proxy_pass` and the `$server`/`$port` feeding `conf.d/include/proxy.conf`. If the block shows `set $server "192.168.0.100"; set $port 8401;` but upstream answered 200 from another host, the problem isn't the proxy.
2. Check the upstream FROM the NPM container: `docker exec <npm> sh -c 'curl -s -o /dev/null -w "%{http_code}\n" http://<host>:<port>/'` (NPM's own internal resolution/network, no NAT from your host).
3. If upstream is a compose container with a published port, confirm on its host that the port is published and listening (`docker ps` + `ss -ltnp`); a container running on another node with `ports:` published on loopback only is unreachable by LAN IP from NPM.

A 502 with upstream OK from NPM is usually `Host`/path or upstream TLS; 000/504 means NPM can't reach it (wrong IP/port, or upstream on another node).

### El `$server/$port` del `nginx -T` no siempre es el del fichero: medir el upstream real

Symptom: `proxy_host/<id>.conf` says `set $server "192.168.0.100"; set $port 8401;` and `curl` from the host returns 200, but the vhost error log says `connect() failed (111: Connection refused) ... upstream: "http://192.168.0.193:8401/"` with same `server:` and path — the request goes to a third host not in the file.

Causes, in probability order:
1. **Manual `.conf` not applied / process didn't reload.** `nginx -T` is the live process config: if it shows another value, the file doesn't count. `docker exec <npm> nginx -T 2>/dev/null | grep -A3 -B3 '<server_name>'` and compare with the `.conf`; if they differ, `nginx -t && nginx -s reload` (don't assume reload until you re-read `nginx -T`).
2. **Internal network/DNS rule**: `$server` resolves via `resolver 127.0.0.11` inside the container network; internal DNS or the container's `/etc/hosts` can return another IP for that name if `set $server` is a hostname instead of a literal IP. With a literal IP it doesn't apply.
3. **Duplicate block / `include` redefining `$server`**: another `server` with the same `server_name` (alias, `redirection_host`, `default_host`) wins by load order. Search all blocks with that `server_name` in `nginx -T`, not just `<id>.conf`.
4. **New vhost pointing at the old port of an app that moved host.**

To know the real IP without guessing: NPM's vhost access log logs `[Sent-to <ip>]` when there's a valid upstream (if it says `Sent-to 192.168.0.193` and the file says `.100`, you're not seeing the applied config), and the error log's `upstream_addr`. Confirm the upstream **from the NPM container itself** with `curl http://<ip>:<port>/` (not your host, not `.105`): NAT and internal resolution differ per node. If `.100:8401` answers 200 from NPM but the user gets an error in the browser, next step is Authelia's `auth_request`, not the proxy.

### `docker exec` + `nginx -T`: cada invocación es un shell nuevo

`docker exec <npm> sh -c 'cat /tmp/t.txt'` fails with `No such file` and `docker exec <npm> sh -c "nginx -T | grep ..."` can return empty even with good config: dump and grep live in different shells and don't share `/tmp`. Before concluding "the block doesn't exist", write the dump once (`docker exec <npm> sh -c 'nginx -T > /tmp/t.txt 2>&1'`), then all greps against that file, or download with `docker cp <npm>:/tmp/t.txt .` and analyze on the host. An `nginx -T` that looks half-truncated is almost always this, not a broken config.

## Dar de baja un servicio entero (no solo el vhost)

When the request is "elimínalo" (not "arréglalo"), the NPM vhost is ONE layer. Walk the full checklist in `references/service-decommission.md`: compose blocks and overlay network, real Swarm/node state, MCP systemd-user unit, Hermes MCP entry, Homer dashboard, NPM host + cert, final healthy-neighbor verification. First step always: back up to `~/backups/pre-cleanup-<svc>-<fecha>/` and confirm which node/manager the service really lives on before deleting anything.

## Protect an unprotected proxy host with Authelia

Authelia snippets live in NPM custom files: `/data/nginx/custom/authelia.conf` (for `*.serviciosylaboratoriodomestico.site`, points at auth.serviciosylaboratoriodomestico.site) and `authelia-neuro.conf` (neuropedialab domain). Protected hosts each carry one `include` line inside their `location /` block (first thing, before the proxy_set_headers). To protect a host lacking it:

**Before touching anything, enumerate ALL vhosts serving that service**: an alias or second vhost with the same `forward_host`+`forward_port` (e.g. `hermes.*` and `hermes-webui.*` both pointing at the same WebUI) can lack the `include` and be a silent auth bypass. Filter by target, not domain: `select id,domain_names,forward_host,forward_port,advanced_config from proxy_host` and count how many forward to the service's port. Protect them all, or remove aliases you don't want exposed.

You can insert it two ways, both work: inside `location /` (what the UI *Advanced* field generates) or at `server` level just before the first `location`. The Authelia snippet (`auth_request`, `error_page 401`, `auth_request_set`) is valid in both scopes.

```sh
c=$(sudo docker ps -q -f name=npm | head -1)
# 0. find EVERY host forwarding to the target
sudo docker exec $c node -e "const db=require('/app/node_modules/better-sqlite3')('/data/database.sqlite');console.log(JSON.stringify(db.prepare('select id,domain_names,forward_port,advanced_config from proxy_host').all(),null,1))" | grep -B6 '<PORT>'
# 1. confirm the include is absent in BOTH file and DB advanced_config
sudo docker exec $c grep -l auth_request /data/nginx/proxy_host/*.conf   # who IS protected
# 2. mirror the exact location markers (they are NOT all `location / {`)
sudo docker exec $c grep -n 'location\|server_name\|listen' /data/nginx/proxy_host/<id>.conf
# 3. back up, insert the include before the first location, reload (python anchors on the location marker: use `location / {` when grep showed that, else `location = / {`)
sudo docker exec $c sh -c "cp /data/nginx/proxy_host/<id>.conf /data/nginx/proxy_host/<id>.conf.bak; \
  python3 - <<'PY'
import re
p='/data/nginx/proxy_host/<id>.conf'; s=open(p).read(); inc='  include /data/nginx/custom/authelia.conf;'
if inc not in s: open(p,'w').write(s.replace('location = / {', inc+'\n\nlocation = / {', 1))
PY
  nginx -t && nginx -s reload"
# 4. sync the DB so a NPM restart/UI edit does not silently drop the protection
sudo docker exec $c node -e "const db=require('/app/node_modules/better-sqlite3')('/data/database.sqlite');db.prepare('update proxy_host set advanced_config=? where id=<id>').run('include /data/nginx/custom/authelia.conf;')"
```

Verify with a GET **and the app's login endpoint**:

```sh
curl -sk -o /dev/null -w '%{http_code} -> %{redirect_url}\n' --resolve <domain>:443:127.0.0.1 https://<domain>/
curl -sk -X POST -o /dev/null -w '%{http_code}\n' --resolve <domain>:443:127.0.0.1 https://<domain>/<app>/api/tokens -d 'u=x&p=y'
```

Both must give 302 to `https://auth.../?rd=https://<domain>/...`. Testing only `/` is misleading: brute force hits the tokens/API endpoint, which may be in another `location` or resolved before the include.

`nginx -s reload` is async: an immediate `curl` after reload can still show the old code (open 200) for ~2 s. If the `.conf` already shows the `include` on re-read, repeat the `curl` with a fresh connection instead of concluding the fix failed.

- **The `location` marker varies**: vhosts created with *Custom locations* use `location = / {`, not `location / {`. `grep -n location` first; a `sed` anchored on `^location / {` matches nothing and `nginx -t` passes anyway (reloads old config silently). Insert with an idempotent script that aborts if the marker is missing.
- Edit one point only (first `location` or `location /`), not both: two includes of the same snippet duplicate `auth_request` and nginx fails with "duplicate" on reload.
- If DB advanced_config is stale, protection disappears on next restart or UI save — file and DB must both carry the include.
- **Config presente ≠ protección activa**: an `access_control` rule in Authelia does nothing if the vhost doesn't include the snippet. Before calling a host protected, check the `include` in the `.conf` and the real 302, not Authelia's policy.
- **Heredoc a `docker exec` sin `-i` se pierde en silencio**: `docker exec <c> python3 - <<'PY'` never receives stdin (docker doesn't forward it without `-i`) and the script never runs — `.conf` unchanged and the next curl shows the old code with no error. Use `docker exec -i` or wrap the script in `sh -c "..."` as in the recipe above.

### Proteger un dominio NUEVO: orden de las dos mitades

A new host needs **both**: the ACL in Authelia and the `include` in the vhost. Missing ACL: `default_policy: deny` cuts with 403 before anyone can authenticate; missing include: host stays open even with the ACL. Correct order: ACL first.

Authelia config **is not on the node where you look for it**: the file lives inside the Authelia container, which runs on another swarm node (here `.103`, service `security-stack-rpi3b_authelia`). Don't assume gluster host paths — the reliable route is `docker exec` with `/config/configuration.yml` inside the container (mounted, not host). Walk nodes with `docker ps --filter name=authelia` to locate it; edit/validate/HUP always via `docker exec`.

```sh
# 1. localizar el contenedor (recorre .101-.104; NO uses una ruta host asumida)
ssh arkantu@<nodo> "docker ps --format '{{.Names}}' | grep authelia"
# 2. editar access_control (insertar junto a las otras reglas, default_policy es deny)
docker exec <authelia> vi /config/configuration.yml   # montado, ruta REAL dentro del contenedor
#    - domain: app.ejemplo.site
#      policy: two_factor        # two_factor para datos de salud / admin
# 3. validar DENTRO del contenedor (rutas /config/...)
docker exec <authelia> authelia validate-config --config /config/configuration.yml
# 4. recarga en caliente — NO uses `docker kill -s HUP` (PITFALL: lo tumba)
docker service update --force security-stack-rpi3b_authelia
```

**PITFALL (Authelia latest / v4.39): `kill -s HUP` TUMBA el proceso (exit 129)** — the swarm task enters `Failed: task: non-zero exit (129)` and Docker recreates it. If the gluster mount is down on that node (autofs "transport endpoint is not connected"), the redeploy stalls. Don't reload with HUP: edit config and restart cleanly with `docker service update --force security-stack-rpi3b_authelia`. To edit the config, the file is root-only on the host mount (autofs gluster) — use `docker cp <authelia>:/config/configuration.yml`, modify locally, re-inject with `docker exec -i <authelia> sh -c 'cat > /config/configuration.yml'`. The container file is a bind-mount of gluster, so the change survives task restart.

**Orden de reglas: los bypass con `resources` van ANTES de la regla del mismo dominio.** Authelia applies the FIRST match in list order. If an API client (e.g. Vaultwarden bw CLI) must skip 2FA while the web requires it, the bypass rule with `resources` (`^/identity/.*`, `^/api/.*`, ...) must be declared BEFORE that domain's two_factor rule — after it, two_factor matches first (domain without resources) and the bypass never evaluates.

Authelia ACLs use wildcards: the `'*.serviciosylaboratoriodomestico.site'` rule with `one_factor` (and `'*.neuropedialab.org'`) already covers ANY subdomain. For a new host under one of those domains NO ACL change is needed if the default policy suffices (one_factor): only the vhost `include` is required. Check real rule state with `sed -n` on `configuration.yml` inside the container before editing.

`validate-config` prints deprecation warnings (`jwt_secret`, `notifier.smtp.host`) from existing config that don't block startup: what matters is no errors. After the reload, check the result on the vhost (302 to `auth.../?rd=`), not in Authelia's log, which may lag.

### TOTP rechazado por Authelia: primero el reloj, después el secreto

Symptom: first factor passes, 6-digit code rejected repeatedly (Authelia log: `Error occurred validating a TOTP authentication for user 'X': error occurred validating the user input` — `the user input wasn't valid`). Not the user's app or registration: TOTP depends on the clock, tolerance window ~±1 step of 30 s.

1. Measure skew BEFORE touching anything: `date -u +%H:%M:%S` on the node running Authelia and on a healthy node. Minutes of lag (e.g. NTP inactive since boot) invalidate ALL codes, not one.
2. Fix the clock: `timedatectl set-ntp true` (needs root; `arkantu` has no sudo on rpi3b nodes — enter as `root` with the standard homelab password). Verify `System clock synchronized: yes` and that the container (`docker exec <authelia> date`) agrees with the other nodes.
3. Only then doubt the secret. Real DB is `/config/db/db.sqlite3` inside the container (the 0-byte `/config/db.sqlite3` is an autofs-gluster mount decoy; `docker cp` to a local `/tmp` can come out 0 bytes due to WAL without checkpoint — copy inside the container with `cp` first, then `docker cp`). Table `totp_configurations` (new schema; `totp_encryption_keys` is the old): `username/issuer/algorithm/digits/period/secret` (secret encrypted, unreadable). `totp_history` stores hashes of used codes: if the registration exists and had OK uses, the secret isn't the problem.
4. The issuer the user looks for in their authenticator app is the one in the registration (`serviciosylaboratoriodomestico.site` in this homelab), not another account's.

### Authelia: la clave de cifrado del storage debe ser la MISMA que cifró la BD

If Authelia logs "encryption key does not appear to be valid" — or TOTP/WebAuthn state seems lost after a redeploy or `docker service update` — the live spec's `AUTHELIA_STORAGE_ENCRYPTION_KEY` doesn't match the one that encrypted `/config/db` inside the container. Compare the spec env (`docker service inspect --format '{{range .Spec.TaskTemplate.ContainerSpec.Env}}{{println .}}{{end}}'`) against the deploy `.env` (`~/produccion/.env` on the manager) and fix with `docker service update --env-add <svc> 'AUTHELIA_STORAGE_ENCRYPTION_KEY=*** Never generate a new key or delete the DB: a different key can't decrypt existing data (sessions, TOTP, WebAuthn become unusable). The stack yml should already carry `${AUTHELIA_STORAGE_ENCRYPTION_KEY}` (and JWT/SESSION likewise): if the live spec lacks it, it's deploy drift — replicate and persist the yml (see skill `docker-swarm-repair`, "Reconciling a stack yml with live state").

### Reutilizar un vhost que apunta a un upstream muerto

Before creating a new vhost, list hosts and suspect those pointing at a port with nothing listening. If the vhost belongs to an old project whose container no longer exists, don't delete it: rewrite only `forward_host` with a PUT of the same payload (preserves `certificate_id` and `advanced_config` with the Authelia include) and drop read-only fields (`created_on`, `modified_on`, `id`, `owner_user_id`, `meta`, `enabled`) or schema 2.16 returns 400. Auth and payload recipe in `references/npm-api-provisioning.md`.

Minimum checks: on the `forward_host` node a GET to the port must give 000 before the change; after the PUT, `nginx -s reload` inside the NPM container (via SSH to `.101`, name `security-stack-rpi3b_npm.1.<taskid>`) and verification with `curl -sk --resolve` (302 to Authelia) plus the upstream from NPM itself (200). The new service may live on `192.168.0.100` (compose with port published on `0.0.0.0`) even though NPM is on `.101`.

### Crear el vhost y el certificado por API

When **adding** a host (not editing), do it via the NPM API instead of hand-writing `.conf` + DB: NPM registers the certificate as `npm-<certID>` and leaves renewal properly linked. Recipe, automation user and NPM 2.16 schema 400s in `references/npm-api-provisioning.md`.

Changing a vhost's domain (e.g. `app.dominio` → root domain) also goes through the API, but with **strict order**: `DELETE` the vhost already occupying that `server_name`, then the `PUT` with the new `domain_names` and its `certificate_id`, then `nginx -s reload`. PUT first returns `400 "<dominio> is already in use"` and meanwhile the domain has no vhost (`curl --resolve` → `000`). Two vhosts with the same `server_name` give no startup error: nginx serves one and logs `conflicting server name ... ignored` for the other.

See `references/moodle-neuropedialab-local-502.md` for a worked end-to-end case.

## Bucle de login con Authelia / rutear un dominio (NPM)

Known cause on `*.neuropedialab.org`: Authelia session cookies are per-domain — a vhost with the wrong include (`auth.servicios...` instead of `auth.neuropedialab.org`) loops the user after password+OTP. NPM hard rules (where the proxy lives, `server_name`+`$server/$port`, `nginx -t`/`reload` in the container, logs `proxy-host-<id>_*`), 6-step check order, post-OTP loop and final verification: `references/npm-authelia-login-loops.md`.
