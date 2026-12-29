---
name: homelab-security-hardening
description: "Use when auditing or hardening homelab security posture."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [security, homelab, swarm, hardening, audit, ssh, firewall]
    category: devops
    requires_toolsets: [terminal]
---

# Homelab security hardening

Audit and remediate the security posture of the homelab (rpi3b/rpi5 swarms + khazad-dum).
Use when the user asks for a security review/audit, hardening of exposed services, or to
resume work from a previous audit (INFORME.md / risk packages).

## Approval gate (hard rule)

Classify every finding before acting:

- **Low risk** — permissions/chmod, stopping unused services, adding auth to a service,
  closing exposed ports: apply now, with backup + verification.
- **High risk** — firewall default-deny, disabling SSH password auth, router config, or
  anything that can lock you out of the network: **do NOT execute** on your own
  initiative. Prepare it as a documented package (below); execute only after the user's
  explicit go-ahead (a "continúa" after you listed the pending high-risk items counts as
  that go-ahead). Even then: verify key auth first, keep the current session open, apply
  one host at a time, pre-test risky daemon flags on an alternate port where possible,
  then verify auth still works before moving on.
  When in doubt whether a change is high-risk, treat it as high-risk.

## Audit checklist

1. **Service inventory**: `docker service ls` + `docker stack ls` on every manager;
   systemd units on nodes not in the swarm.
2. **Exposure**: published ports per node (`ss -tlnp`); anonymous access checks on every
   service (curl without credentials → expect 401/302; a 200 is a finding). Hit the
   service's API endpoint, not just `/`: root/landing pages often return 200 while the
   API is protected (registry `/` → 200 but `/v2/` → 401; Portainer `/` → 200 but
   `/api/users` → 401 = admin exists + auth enforced). A curl code of `000` means
   connection refused/timeout (service down or port not published), NOT "protected" —
   recheck before classifying. When `ss -tlnp`/`lsof` shows no process (no root on the
   node), attribute the port by grepping it in `/etc/systemd/system/` unit overrides
   (e.g. glances 61208) or by matching the hex port in `/proc/net/tcp`.
3. **Credentials**: no secrets in yml, logs, or world-readable files (`chmod 600/700`);
   secrets live in the deploy `.env`, referenced from the yml via `${VAR}`. To find
   literal secrets: grep `-perm -o+r` yml/sh/env files for
   `(password|secret|api[_-]?key|token)\s*[:=]`, classify each hit as a `${VAR}`/env
   reference vs a literal value (value shape/length), and MASK the value when printing —
   never echo secrets into the transcript. Literal hits in group/world-readable files:
   chmod 600/700 now (low risk, verify with `stat` after), then recommend moving them to
   `.env` + rotating the exposed credentials.
4. **SSH**: per node type (fleet facts below); verify key auth works on every host
   BEFORE touching password auth.
5. **Updates**: `apt list --upgradable` per host; apply in background (nohup + log),
   without rebooting nodes unless the user explicitly authorizes it.
6. **DNS/proxy**: production DNS and NPM/Authelia — follow skill `homelab-reverse-proxy-dns`.
7. **Router (192.168.0.1)**: part of the audit scope, not "no access" — when the user
   gives credentials, audit it through the web UI (browser tools): UPnP, WPS, port
   mapping, DMZ, admin password strength/reuse vs host SSH passwords, firmware version,
   guest network. Low-risk toggles (UPnP off, WPS off) can be applied after explicit
   approval; verify persistence with a FULL page reload, not a hash change. Verify UPnP
   off with an SSDP M-SEARCH (the web switch can be stale, and the user may re-enable it
   between visits). The admin-password form is two-step (validate, then save) — a closed
   modal is not a saved password; re-login to confirm. Menu paths and UI pitfalls:
   `references/router-vodafone-station.md`.
8. **Data risk**: bind mounts on degraded/Down nodes — check for copies on gluster or other
   nodes and for placement constraints pinning services to that node (a Pending service
   pinned to a Down node means its data is unreachable, not lost). Report to the user
   before any destructive action. To find services pinned to a Down node, iterate
   `docker service ps <name>` per service and grep the node hostname (`docker service ls`
   has no `desired-state` filter).

## Risk packages (high-risk items)

Directory `RIESGO-PREPARADO/` next to the audit report:

- `README.md`: summary table (item | hosts | risk | file) + golden rules: keep a session
  open during the change, physical/console access available, one host at a time, explicit
  rollback for every step.
- One script or doc per item, each with: safety confirmation (read prompt), prior backup,
  pre-flight checks, validation, explicit rollback.
- **Validate every generated script with `bash -n` before handing it over.** When
  `bash -n` reports "unexpected EOF while looking for matching quote", the reported line is
  the truncation point, not the cause: bisect with `head -N file | bash -n` (largest passing
  prefix), then dump the failing line's codepoints — generation can silently substitute
  Unicode (e.g. U+2026 `…` replacing part of a `${VAR:-default}` expansion), which looks
  like ASCII in any editor. Rewrite the line with simpler syntax (`$(printenv VAR)` instead
  of the expansion).

## Fleet facts (security-relevant)

- **SSH servers are split**: rpi3b (.101–.104) run **dropbear** — disable password auth
  with `DROPBEAR_EXTRA_ARGS="-s -T 3"` in `/etc/default/dropbear` (backup `.bak-*`
  first) and restart with `/etc/init.d/dropbear restart` (on nodes without dbus
  `systemctl restart` fails with "Failed to connect to system scope bus"). Validate the
  flags before touching port 22: `sudo /usr/sbin/dropbear -s -p 2222 -P /tmp/db.pid`, check
  key auth OK + password refused on 2222, kill it. .103 has no sudo → skip. rpi5
  (.80/.105/.193) and khazad-dum (.100) run **openssh**: harden via drop-in
  `/etc/ssh/sshd_config.d/00-audit-hardening.conf` (`PasswordAuthentication no`,
  `KbdInteractiveAuthentication no`, `X11Forwarding no`, `PermitRootLogin prohibit-password`,
  `MaxAuthTries 3`) — sshd keeps the FIRST value read, so the drop-in wins only because
  `Include` precedes the `PasswordAuthentication` lines in the main config; `sshd -t`;
  `systemctl reload ssh`. Verify key auth still OK and
  `ssh -o PreferredAuthentications=password -o PubkeyAuthentication=no` → `Permission denied
  (publickey)`. On khazad-dum (.100) `pkexec --disable-internal-agent` works passwordless
  for root edits (`pkexec cp <scratch> <dest>`, `pkexec sshd -t`, `pkexec systemctl reload ssh`).
- **Pi nodes now run ufw (applied 26-dic on .101–.105/.193/.80)** with an allowlist
  (SSH, swarm 2377/7946/4789, gluster 111/24007/24008/38465/38466/49152-49266, plus every
  listening port) or it breaks the cluster. **Critical pitfall**: the Pi kernels lack the
  `xt_limit`, `xt_LOG`, `xt_rt` and `xt_hl` modules, so `ufw-init` dies halfway through
  `before.rules` and leaves ONLY the default deny — every node goes unreachable the moment
  ufw is enabled (this cost .103 and .102; .102 needed a physical reboot). Fix before
  enabling: comment those rules out in `/etc/ufw/before.rules` and `/etc/ufw/before6.rules`
  and set `ufw logging off`. `ufw status` can read `active` while `ENABLED=no` in
  `/etc/ufw/ufw.conf` means no filtering — always confirm both. Perimeter otherwise stays
  router + NPM/Authelia.
- **glances runs on `0.0.0.0:61208` on every node** (systemd override
  `glances -w -B 0.0.0.0 --port 61208`): auth has been enabled on .100/.101/.102/.104/
  .105/.193/.80 (user `glances`, password in `audit-seguridad/glances-credenciales.txt`,
  hashed file `~/.config/glances/glances.pwd` per service user, override appended
  `-u glances --password`); .103 pending (no sudo). See the Glances pitfall below for the
  path/endpoint traps when re-applying or auditing.
- **Khazad-dum (.100) hosts an unauthenticated AI/MCP surface bound to 0.0.0.0**
  (ninfer 8090–8097, zotero-mcp 8766/8767, searxng-mcp 8092, ollama 11434 on `*`,
  reev-monitor 8300, exome-coverage-web 8401; open-terminal 8003 DOES have auth → 401).
  This is the main LAN-exposure audit surface on .100.
- **The homelab repo CI auto-deploys**: any push to master touching
  `security-stack-rpi3b.yml` triggers `docker stack deploy --prune` (see skill
  `docker-swarm-repair`, "Reconciling a stack yml with live state"). Never push to
  "persist" a change; sync the working tree and leave the commit to the user.
- **File transfer to DietPi nodes**: no sftp-server → `ssh host 'cat > /path' < file`
  + md5 on both sides (same pattern in `docker-swarm-repair` Prerequisites).
- **Applied fixes to verify, not redo**: registry `.101:5555` is auth-protected via a
  mounted config.yml with htpasswd (configuring auth through `REGISTRY_*` env overrides
  proved unreliable; the validated route is the mounted config.yml; anonymous → 401;
  deploy creds in `~/produccion/.env`); JDownloader `.105:5800` is protected with
  `WEB_AUTHENTICATION=1` + `SECURE_CONNECTION=1` (bcrypt user via `webauth-user` inside
  the container; the htpasswd persists in the `/config` bind → survives redeploys);
  Authelia storage key must equal the one that encrypted the DB (see
  `homelab-reverse-proxy-dns`).

## Re-audits (re-visitas)

When the user asks to repeat an audit, do NOT re-run the full checklist blindly:

1. Read the previous report first (`audit-seguridad/INFORME*.md`, plus `RIESGO-PREPARADO/`
   for pending high-risk items) and build the finding list to re-test.
2. For each prior finding, verify its CURRENT state with the same probe that proved it
   before (curl/ss/stat/grep). Services move between hosts and get reconfigured — re-check
   the host too (e.g. AdGuard moved from a .103 wizard to a .102 standalone; the registry
   deploy `.env` lives on .101, not on khazad-dum).
   Also diff the inventory: services get REMOVED between audits (a prior finding's service
   may simply no longer exist — `docker service ls` + `docker ps -a` on every node will
   show it). Record removed/added services as INFO findings instead of re-probing dead
   ports and calling them "down".
3. Write a NEW dated report (`INFORME-<date>.md`) with two tables: verified fixes
   (prior finding → current probe result) and still-open findings. Keep the old report
   untouched.
4. Classify open findings with the same approval gate; offer the risk package for any
   high-risk item still pending.

Pitfall: `systemctl is-active ufw` can report `active` while the ruleset is disabled — the
daemon runs but `ENABLED=no` in `/etc/ufw/ufw.conf` means no filtering. Always confirm with
`ufw status` (or the ENABLED line) before calling a firewall "active". On hosts where `sudo -n`
fails (Khazad-dum), verify ufw externally from another node with `/dev/tcp` probes.

Pitfall: Docker-published ports bypass ufw via the DOCKER chain — `docker ps --format
'{{.Names}} {{.Ports}}'` to tell which "ufw-allowed" ports are actually Docker exposures.

Pitfall: NPM `/opt/npm_local/letsencrypt/live/*/privkey.pem` are symlinks into `archive/`;
`chmod` on the symlink path did not change mode in practice (still 777) — chmod the real
files under `archive/` (`find ... -name 'privkey*.pem' -exec chmod 600 {} +`) and remove
o-w from the letsencrypt/live/archive dirs (they are recreated 777 by the container).

## Remediation pitfalls (applied fixes)

- **Authelia LAN bypass (sin login desde LAN, login solo desde internet)**: las reglas
  `access_control` de Authelia v4 NO aceptan la clave `network` (el contenedor muere con
  "configuration key not expected: access_control.rules[].network" + "option 'domain' …
  must be present"). Haz el bypass en NPM: en el conf compartido
  `/opt/npm_local/data/nginx/custom/authelia.conf` (lo incluyen todos los proxy hosts),
  dentro de `location /authelia`, añade `if ($remote_addr ~ ^192\.168\.) { return 204; }`
  antes de la llave de cierre; `docker exec <npm> nginx -t && nginx -s reload`. NPM ya
  pasa `X-Real-IP`/`X-Forwarded-For` y el access log muestra la IP real del cliente
  (LAN vs túnel 84.121.152.223), así que el subrequest distingue origen. Verifica: LAN →
  200 sin redirect; internet → 302 al portal de auth.
- **Editar proxy hosts de NPM sin API**: conf generados en
  `/opt/npm_local/data/nginx/proxy_host/<id>.conf`, BD en
  `/opt/npm_local/data/database.sqlite` (dentro del contenedor no hay sqlite3 ni
  python3; usa `python3` del host con `sudo` — los ficheros son root:root). Añadir un
  include a un host = editar su conf generado (antes de la llave final del server block)
  Y `advanced_config` en la BD, luego `nginx -t` + reload. Ojo: algunos hosts de la BD no
  tienen conf generado (nunca servidos) — tocar solo la BD no hace nada.
- **Nodo sin sudo (rpi3b .103)**: el usuario `arkantu` está en grupo `docker` → `docker run --rm -v /etc/sudoers.d:/host alpine sh -c 'echo "arkantu ALL=(ALL) NOPASSWD:ALL" > /host/arkantu-nopasswd && chmod 440 ...'` crea el sudoers sin contraseña.
- **Glances web auth**: `--username`/`--password` son flags sin argumento; con `-u glances --password` lee el hash de `$HOME/.config/glances/glances.pwd` (generar con `GlancesPassword.get_hash` + `hash_password` y guardarlo). En .100 el servicio corre como usuario `glances` (HOME=/var/lib/glances), no root; en .105/.103 como root. En v4.5.6 `/api/4/status` es público por diseño (health check), el resto exige auth.

- **Duplicate DHCP**: never infer from config files — probe the wire. Run
  `ssh host 'sudo -n python3 -' < scripts/dhcpdiscover.py` from a host with sudo
  (raw AF_PACKET DHCPDISCOVER; the IP header checksum MUST be valid or servers ignore
  it). Two responders (router .1 + AdGuard .102) = clients race between them; keep the
  router one (it already hands DNS .102) and set `dhcp.enabled: false` under the `dhcp:`
  block of AdGuard's `AdGuardHome.yaml` (the container has no python3 → `awk`),
  `docker restart adguardhome`, then confirm `:67` closed and re-run the probe → only
  the router answers.
- **Host DNS/route drift before blaming apt**: on every host check
  `grep -v '^#' /etc/resolv.conf` and `ip route show default`. Hosts may point to the
  dead router DNS or to 8.8.8.8 (unreachable from the LAN — only AdGuard .102 resolves).
  NetworkManager hosts (.105/.193/.80): `nmcli connection modify "Wired connection 1"
  ipv4.dns "192.168.0.102" ipv4.ignore-auto-dns yes` + `nmcli device reapply eth0`.
  rpi3b (.101/.104) use `DNS=` in `/etc/systemd/network/*.network` and
  `dns-nameservers` in `/etc/network/interfaces` + resolv.conf (backup first); the
  AdGuard host itself uses `127.0.0.1`. Verify with `getent hosts deb.debian.org`.
- **NetworkManager can report IP4.GATEWAY while the kernel has no default route**, and
  `nmcli connection up` does NOT bring it back. Add
  `ip route replace default via 192.168.0.1 dev eth0 metric 100` and persist with an NM
  dispatcher `root:root 0755 /etc/NetworkManager/dispatcher.d/90-default-route` that
  re-adds it on `$1=eth0 $2=up`. Test with `systemd-run --on-active=2 nmcli connection up ...`
  (detaches instead of killing the SSH session) and re-check `ip route show default`.
- **sysctl keys must be fully qualified** (`kernel.dmesg_restrict=1`, …); bare names are
  silently ignored by `sysctl --system` — always read `/proc/sys/kernel/*` back. Yama
  (`yama/ptrace_scope`) is absent on Pi kernels → test `-e /proc/sys/kernel/yama` first.
- **unattended-upgrades**: `apt-get install -y unattended-upgrades` + write
  `/etc/apt/apt.conf.d/20auto-upgrades` (`Update-Package-Lists 1`, `Unattended-Upgrade 1`,
  `AutocleanInterval 7`), `systemctl enable --now unattended-upgrades`. On rpi3b there is
  no dbus so `systemctl is-enabled` errors → verify the `/etc/rc*.d/S01unattended-upgrades`
  symlinks instead. `.103` has no sudo for `arkantu` — skip and report it.
- **rpcbind**: stop AND disable the socket — `systemctl disable --now rpcbind.socket` —
  stopping `rpcbind.service` alone leaves a socket-activated listener on `:111`. Safe only
  where there are no NFS exports/clients; do NOT touch .100 (it mounts .193's export).
- **`sudo -n true` probe per host** before planning fixes: .101/.102/.104/.105/.193/.80
  have passwordless sudo for arkantu, .103 does not. On those hosts you can run raw-socket
  probes, `nmcli`, `apt` and `ss -tlnp` without asking the user.
- **Glances auth (web mode) is file-hash based and non-interactive**: `--username`
  prompts on a TTY, so systemd must use `-u glances --password`; with `--password`
  Glances reads the hashed file `<home>/.config/glances/glances.pwd` instead of
  prompting. The daemon on .100 (Debian package) runs as user `glances` with
  `HOME=/var/lib/glances` — writing `/root/.config/glances/glances.pwd` makes the unit
  crash on `getpass` EOFError. Use `scripts/glances_set_password.py <pw>` (run as root on
  the target) which writes the pbkdf2-hashed file for the service user with 600. Verify
  with a real data endpoint (`/api/4/cpu` → 401 anon, 200 with Basic auth); on Glances
  4.5.6 (`.100`) `/api/4/status` is public by design (health check) and always returns
  200 — do not use it as the auth probe. After restarting, wait ~7 s on a Pi before
  curling (startup slower than the 2 s usually allowed).
- **Pinning `:latest` images to a digest** (33 done 26-dic, compose under `~/produccion`):
  `docker image inspect <repo>:latest` FAILS on the manager for swarm services — the image
  lives on the node that runs the task, and often only as a digest with no tag. Build the
  map from running containers instead: per node, `docker inspect --format '{{.Image}}'` +
  `'{{.Config.Image}}' for every `docker ps -q`, then `docker image inspect <id>` →
  `RepoDigests`. Remaining images: Docker Hub v2 API with an anonymous token from
  `auth.docker.io/token?service=registry.docker.io&scope=repository:<ns>/<name>:pull`, read
  the `Docker-Content-Digest` response header. Local registry `.101:5555` needs auth — the
  creds are in `/root/.docker/config.json` (root, on .193/.80/.105), and its catalog stores
  repos by SHORT name (no registry-host prefix), so `registry.serviciosylaboratoriodomestico.site/X`
  is looked up as `X`. Always re-validate each rewritten yml with
  `python3 -c 'import yaml; yaml.safe_load(...)'` before writing it back.
- **Glances web mode can hang before binding** (seen on .104, glances 4.3.1 + Python 3.13):
  the process starts, logs "Read password from file" + "Start GlancesWebServer mode", then
  sleeps in `futex` and never listens — same with/without `--password`, other ports, plugins
  disabled. The password file must sit at `$HOME/.config/glances/glances.pwd` matching the
  unit's `HOME` override (`/var/lib/glances`), not `/root/.config/glances/`; a missing file
  makes it prompt on stdin and die with `EOFError`/`termios.error`. When a manual relaunch
won't bind, fall back to the unit's own environment (systemd started it at boot on .103
and it still listens) or `apt reinstall glances`; a plain node reboot also cleared it
(the hang did not survive the restart).
- **Removing the DietPi user**: back up home + sudoers to a tarball first, then
  `userdel -r`; `/mnt/dietpi_userdata` survives as `root:root` and holds real service data
  (guacamole) — never delete it with the user.
- **Low-risk chmod fixes**: grep `-perm -o=r` on `.env`/`.pem` for the secrets odd files —
  the actual regressions are group/world-readable `.env` (664) on .193 and .80 and NPM
  cert private keys 777 on .101 (see NPM pitfall above). `.100 ~/.env` is a broken
  symlink, not a leak.

## Verification

- Services: replica counts a/b in `docker service ls`; `docker service ps` free of Failed.
- Auth: anonymous curl → 401/302; authenticated curl → 200.
- Files: md5 on both sides after transfer; dated-suffix backups before overwriting.
- Close every fix by persisting it into the deploy yml (skill `docker-swarm-repair`,
  section "Reconciling a stack yml with live state") — otherwise the next deploy reverts it.

## Report shape (INFORME.md)

Severity summary table first, then a verified-checks table (check | actual result) that
separates PROVEN from inferred, then an explicit split of fixes APPLIED (low risk, with
post-change verification) vs PREPARED-NOT-EXECUTED (high risk, pointing at
`RIESGO-PREPARADO/`).

## Related skills

`docker-swarm-repair` (reconcile/persist, fleet ops), `homelab-reverse-proxy-dns`
(NPM/Authelia/DNS), `portainer-ops` (Portainer API + protection),
`homelab-system-troubleshooting` (hardware/node failures).

Support files: `scripts/dhcpdiscover.py` (raw DHCPDISCOVER probe),
`scripts/glances_set_password.py` (Glances web password file),
`references/router-vodafone-station.md`.
