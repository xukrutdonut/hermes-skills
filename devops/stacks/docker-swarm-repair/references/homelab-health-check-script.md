# Homelab Health Check Script (check-all.sh)

Reference for building systematic health-check scripts that verify all homelab
systems in a single pass. Based on the check-all.sh script created for the
khazad-dum homelab (8 hosts, Docker Swarm, Intel Arc + AMD RX480 GPUs).

## Structure

Mirror the structure of the existing `update-all.sh` script:
- Same host list and SSH conventions (key-based, `BatchMode=yes`)
- Same color coding (green OK, yellow WARN, red FAIL, gray info)
- Counters: `OK_COUNT`, `WARN_COUNT`, `FAIL_COUNT`, `TOTAL_CHECKS`
- Final summary with counts and list of all warnings/failures
- Exit code 0 if no failures, exit 1 if any failures

## Host List (typical)

| IP | Hostname | Role | Notes |
|----|----------|------|-------|
| 127.0.0.1 | khazad-dum | local, GPU inference | Intel Arc + AMD RX480 |
| 192.168.0.105 | rpi5-manager | Swarm manager | SSDs, RAID HDD |
| 192.168.0.193 | rpi5-nas | NAS | SSD + HDD LVM |
| 192.168.0.80 | rpi5-hailo | Hailo OCR | /dev/hailo0, FastAPI :8000 |
| 192.168.0.101 | rpi3b-1 | Swarm worker, registry | SSH often down, registry :5555 works |
| 192.168.0.102 | rpi3b-2 | Swarm worker | DietPi, dropbear |
| 192.168.0.103 | rpi3b-3 | Swarm worker | DietPi, dropbear |
| 192.168.0.104 | rpi3b-4 | Swarm worker | DietPi, dropbear |

## Check Categories

### 1. SSH Connectivity

```bash
for host in "${HOSTS[@]}"; do
    if timeout 10 ssh -o BatchMode=yes -o ConnectTimeout=5 arkantu@$host "echo ok" >/dev/null 2>&1; then
        log_ok "SSH $host: reachable"
    else
        log_warn "SSH $host: unreachable"
    fi
done
```

**Pitfall**: rpi3b-1 (.101) often times out on SSH even when the host is up
(the registry on :5555 still responds). Don't treat SSH failure as host down
for .101 — check the registry HTTP endpoint separately.

### 2. System Resources (local host)

- Uptime
- Load average vs CPU cores (`nproc`): warn if load > cores * 2
- RAM usage: warn if used > 90%
- Disk usage on key mount points: warn if used > 85%
- CPU temperature (if `/sys/class/thermal/thermal_zone0/temp` exists)

**Pitfall — how to read disk usage so the squashfs filter actually works**:
when the script needs to skip squashfs/tmpfs mounts, call `df -hT` (with the
`-T` filesystem-type column), NOT `df -h`. Without `-T` there is no type
column, so `grep -vE "squashfs"` never matches and every snap mount
(`/snap/*`, loop devices over read-only squashfs images) reports a spurious
`100% full` CRITICAL. It is not a real disk-full: the filesystem is read-only
and always shows 100%. If you switch to `-hT`, the `awk` field indices shift
(type lands in `$2`), so re-check the column for `pct (%)` and `mountpoint`.

**Pitfall — keep the production container list reconciled with reality**: a
hardcoded `expected_containers` array in the production check goes stale as
services are removed or renamed, producing a stream of false `NO EXISTE`
failures for containers that were deliberately retired. Before trusting those
failures, diff the array against what `docker ps` actually returns, and match
containers by partial name with a real-name resolution (containers carry a
project prefix like `ia-services-stack-` and a replica suffix like `-1`).

**Pitfall**: Under extreme load (LLM inference, load avg 6000+), parsing
`/proc/loadavg` is fine but comparing to `nproc` may always warn. This is
expected — the warning is legitimate, not a script bug.

### 3. Docker Local (khazad-dum)

```bash
# Containers: running vs stopped vs unhealthy
docker ps --format '{{.Names}}\t{{.Status}}' | while read name status; do
    if echo "$status" | grep -q 'Up.*healthy'; then
        log_ok "container $name: healthy"
    elif echo "$status" | grep -q 'Up.*unhealthy'; then
        log_warn "container $name: unhealthy"
    elif echo "$status" | grep -q 'Up'; then
        log_ok "container $name: up"
    else
        log_warn "container $name: not running"
    fi
done
```

**Pitfall**: `docker compose ls --format` is not supported on older Docker
versions. Parse plain text:
```bash
docker compose ls 2>/dev/null | tail -n +2 | awk '{print $1, $2}'
```

### 4. Docker Swarm (via SSH to manager .105)

```bash
ssh arkantu@192.168.0.105 "
  docker node ls --format '{{.Hostname}}\t{{.Status}}\t{{.Availability}}'
  docker service ls --format '{{.Name}}\t{{.Replicas}}\t{{.Image}}'
  docker stack ls --format '{{.Name}}\t{{.Services}}'
"
```

Check for:
- Nodes not Ready or not Active
- Services with replicas != desired (e.g. `0/1`, `2/3`)
- Stacks with services count that doesn't match expected

**Pitfall**: `docker stack ls --format` may not be supported either. Use
`docker stack ls | tail -n +2` and parse with awk.

### 5. Systemd Services (per host)

For each host, check critical services: `docker`, `ssh` (or `dropbear`),
`glusterfs-server` (if applicable), etc.

**Critical pattern for DietPi nodes** (rpi3b-1/2/4):

```bash
# Detect systemd presence (instant, no bus call)
if [ -d /run/systemd/system ]; then
    # Use timeout to avoid hangs under load
    status=$(timeout 5 systemctl is-active "$svc" 2>/dev/null)
    if [ "$status" = "active" ]; then
        log_ok "systemd $svc: active"
    elif [ "$svc" = "ssh" ] && [ "$status" != "active" ]; then
        # DietPi uses dropbear, not openssh
        if pidof dropbear >/dev/null 2>&1; then
            log_ok "dropbear: running (ssh service)"
        else
            log_warn "ssh/dropbear: not running"
        fi
    else
        # Fallback to pidof for any service
        if pidof "$svc" >/dev/null 2>&1; then
            log_ok "$svc: running (pidof)"
        else
            log_warn "systemd $svc: $status"
        fi
    fi
else
    # No systemd bus — use pidof directly
    if pidof "$svc" >/dev/null 2>&1; then
        log_ok "$svc: running (pidof)"
    else
        log_warn "$svc: not running (no systemd)"
    fi
fi
```

### 6. Registry Health (HTTP, not SSH)

```bash
# Registry on .101:5555 — SSH may be down but HTTP works
registry_resp=$(curl -sS -o /dev/null -w "%{http_code}" \
    --connect-timeout 5 http://192.168.0.101:5555/v2/ 2>/dev/null)
if [ "$registry_resp" = "200" ]; then
    log_ok "registry :5555: HTTP 200"
    # Optionally check catalog
    catalog=$(curl -sS --connect-timeout 5 http://192.168.0.101:5555/v2/_catalog 2>/dev/null)
    repo_count=$(echo "$catalog" | python3 -c "import sys,json; print(len(json.load(sys.stdin).get('repositories',[])))" 2>/dev/null)
    log_ok "registry catalog: ${repo_count} repos"
else
    log_warn "registry :5555: HTTP $registry_resp"
fi
```

### 7. Hailo OCR Endpoint (.80)

```bash
# /dev/hailo0 exists?
ssh arkantu@192.168.0.80 "test -c /dev/hailo0 && echo exists" 2>/dev/null

# Service running?
ssh arkantu@192.168.0.80 "systemctl is-active ocr-pdf-hailo 2>/dev/null || pidof uvicorn 2>/dev/null"

# HTTP endpoint
hailo_resp=$(ssh arkantu@192.168.0.80 \
    "curl -sS -o /dev/null -w '%{http_code}' --max-time 10 http://localhost:8000/" 2>/dev/null)
```

**Pitfall**: The service may be in `activating` state (container pulling or
model loading). This is a warning, not a failure — check again after a few
minutes.

### 8. Production Stack Reconciliation

Compare compose files in `/home/arkantu/produccion/` with active Swarm stacks:

```bash
# Get active stack names from Swarm
active_stacks=$(ssh arkantu@192.168.0.105 "docker stack ls 2>/dev/null | tail -n +2 | awk '{print \$1}'")

# Get local production dirs
prod_dirs=$(ls -1 /home/arkantu/produccion/ 2>/dev/null)

# Check each production dir has a matching active stack
for dir in $prod_dirs; do
    if echo "$active_stacks" | grep -qw "$dir"; then
        log_ok "producción/$dir: stack active"
    else
        log_warn "producción/$dir: no matching stack in Swarm"
    fi
done
```

**Pitfall**: Dead stacks (0/0 replicas) still appear in `docker stack ls`.
A stack showing as "active" may have all services stopped. Always check
`docker service ls` for replica counts, not just stack existence.

### 9. Journalctl Error Scan

```bash
# Last hour of errors on local host
errors=$(timeout 10 journalctl --since "1 hour ago" -p err --no-pager 2>/dev/null | tail -20)
if [ -n "$errors" ]; then
    log_warn "journalctl: errors in last hour"
    echo "$errors" | while read line; do
        echo "  $line"
    done
else
    log_ok "journalctl: no errors in last hour"
fi
```

**Pitfall**: `journalctl` can hang under extreme load. Always wrap in
`timeout 10`. On DietPi without full systemd, journalctl may not work at
all — skip the check if `/run/systemd/system` doesn't exist.

## Execution Under Load

- The script may take 2-3 minutes due to sequential SSH calls to 8 hosts
- Under extreme load (load avg 6000+), `git add -A` can also hang — use
  `git add <specific-file>` instead of `-A` when committing the script
- Run in background with `notify_on_complete` if testing from Hermes:
  `terminal(command="./check-all.sh", background=True, notify_on_complete=True)`

## Output Format

```
[OK]   SSH 127.0.0.1: reachable
[OK]   SSH 192.168.0.105: reachable
[WARN] SSH 192.168.0.101: unreachable
...
========================================
Checks: 148 | OK: 142 | WARN: 6 | FAIL: 0
Warnings:
  - SSH 192.168.0.101: unreachable
  - Load average: 6711 vs 28 cores
  ...
```