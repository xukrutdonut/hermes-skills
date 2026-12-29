# Worked case: moodle.neuropedialab.org 502 from the LAN

## Symptom
`moodle.neuropedialab.org` resolved to `192.168.0.101` (NPM) inside the LAN and NPM
returned HTTP 502. Requested outcome: from the LAN, reach the real site on Hostinger.

## What was actually true (two layers)
- AdGuard (.102): no moodle-specific rewrite; the domain was caught by the wildcard
  `*.neuropedialab.org -> 192.168.0.101`. (`dig @192.168.0.102 moodle...` -> .101)
- NPM (.101): proxy host `id=51`, `server_name moodle.neuropedialab.org`.
  **Divergence found:** on-disk `/data/nginx/proxy_host/51.conf` (mtime 11-sep, hand-edited)
  proxied to `https://89.117.169.108` with `Host: neuropedialab.org` -> 502; the DB row
  (`modified_on` 8-jul) still said `forward_host 192.168.0.105, forward_port 8002`.
  nginx served the FILE, but a container restart would have reverted it to `.105:8002`
  (also 502 — nothing listening). Either upstream gave 502.
- Real site: `curl --resolve moodle...:443:89.117.169.108` with correct SNI -> HTTP 200.

## Public DNS
`dig @1.1.1.1 moodle.neuropedialab.org` -> `185.77.97.203` AND `91.108.103.122`
(round-robin, NS `ns1/ns2.dns-parking.com` = Hostinger). Both served HTTP 200 with a
valid cert for `moodle.neuropedialab.org`. `89.117.169.108` (the Hostinger account/SSH
server) also serves it. Pinned the rewrite to `185.77.97.203`.

## Fix applied (user chose: delete host + rewrite to public IP)
1. Backed up the conf locally to `/home/arkantu/npm51_moodle.conf.bak`.
2. NPM: `delete from proxy_host where id=51` via container node+better-sqlite3; removed
   `51.conf` and `51.conf.bak`; `nginx -t && nginx -s reload` (reload OK).
3. AdGuard: backed up `AdGuardHome.yaml` (`.bak.<timestamp>`), inserted a specific rewrite
   `moodle.neuropedialab.org -> 185.77.97.203` before the wildcard; `docker restart adguardhome`.

## Verification that passed
- `sudo resolvectl flush-caches` then `getent hosts moodle...` -> `185.77.97.203`
- `curl https://moodle.neuropedialab.org/` -> 200 (`remote_ip 185.77.97.203`), `/login` -> 200
- `nginx -T | grep -c 'server_name moodle.neuropedialab.org'` -> 0; no `51.conf` left
- Wildcard intact: `adhd/neuropsico/reev.neuropedialab.org` still -> `192.168.0.101`

## Gotchas seen
- `dig` not installed on the .102 host (AdGuard container has busybox `nslookup`); used
  `getent hosts` on the workstation instead.
- `systemctl` over this SSH failed ("Failed to connect to system scope bus"); manage
  AdGuard via `docker restart` since it's a host-network container, not a clean unit.
