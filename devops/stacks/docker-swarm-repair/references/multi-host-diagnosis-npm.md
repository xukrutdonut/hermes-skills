# Multi-Host Service Diagnosis Behind NPM

In a homelab with multiple hosts and Nginx Proxy Manager (NPM) reverse
proxies, a "is service X up on host Y?" question often requires tracing the
service across hosts. NPM on the asked-about host may just be a reverse
proxy returning "Default Site" — the actual backend runs elsewhere.

### Jump-host probing pattern

When the target host is too slow for SSH (e.g. rpi3b-1/.101, a Pi 3B under
load where `docker ps` times out at 60s), but a fast host on the same LAN
is available (e.g. .105), SSH into the fast host and curl the slow host's
service ports from there. LAN latency is <1ms so curl timeout reflects
service responsiveness, not network latency.

```bash
ssh arkantu@<fast-host> '
  curl -sS -o /dev/null -w "HTTP %{http_code} time=%{time_total}s\n" \
    --max-time 15 http://<slow-host>:<port>/
'
```

### Port open != service responding

A Python `socket.connect()` succeeding means the TCP listener is alive.
A curl timing out with 0 bytes received means the application is hanging
inside the container. These are different failure modes — always curl the
HTTP endpoint, not just check the port.

### NFS share inspection reveals service architecture

When a container isn't running on the expected host, check NFS mounts for
its data directory. Services like Seafile store their DB and config on NFS
shares (e.g. `/mnt/raid-hdd-pi-nas/swarm-storage/seafile/`), revealing
where the service was originally deployed and whether a DB recovery
happened (look for `db-recovered/` alongside `db/`).

See `references/multi-host-service-diagnosis-behind-npm.md` for the full
diagnostic transcript, including NPM SQLite inspection without sqlite3 in
the container, port scan reference table, and SSH access patterns.

See `references/npm-router-port-forwarding-diagnosis.md` for the three-tier
isolation pattern (external curl, local --resolve, nc to public IP) that
distinguishes backend failures from NPM failures from router port-forwarding
failures, plus the NPM SQLite DB inspection technique using docker cp +
Python sqlite3 (when sqlite3 is not installed on the host or container).

