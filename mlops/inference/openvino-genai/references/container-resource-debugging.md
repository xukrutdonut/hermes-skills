# Tracing Unexpected Container Resource Usage

Session: 2026-09-29 — Diagnosed the `ia-gpu-intel-openvino` container showing
elevated CPU (~19%) and 4.7 GiB RAM with no real inference requests being served.

## Symptom

User reported "algo está consumiendo el contenedor ia-intel-openvino".
`docker stats` showed ~19% CPU, 4.7 GiB RAM. No inference requests in logs,
but constant polling traffic and repeated benchmark calls.

## Diagnostic procedure

### Step 1: Container-level overview

```bash
docker ps --filter "name=openv" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
docker stats --no-stream <container_id> --format "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"
docker top <container_id> -eo pid,ppid,%cpu,%mem,comm,args --sort=-%cpu | head -20
```

This identifies the process inside the container consuming resources (uvicorn
in this case, 6.6% CPU — normal for an idle server with polling).

### Step 2: Log analysis — identify traffic patterns

```bash
docker logs --tail 50 <container_id> 2>&1
```

Look for repeated endpoint calls. In this case:
- `GET /health` — every few seconds (health check polling)
- `GET /v1/admin/gpu/status` — paired with health
- `GET /v1/admin/models` — paired with health
- `POST /v1/admin/benchmark` — every ~30 seconds (THE PROBLEM)

Count specific endpoints in recent logs:
```bash
docker logs --tail 200 <container_id> 2>&1 | grep -c "POST /v1/admin/benchmark"
docker logs --tail 200 <container_id> 2>&1 | grep -c "GET /health"
docker logs --since 2m <container_id> 2>&1 | grep "benchmark"
```

### Step 3: GPU activity check

```bash
# GPU busy percentage (card0 = Intel on this host, card1 = AMD)
sudo cat /sys/class/drm/card0/device/gpu_busy_percent
# Or intel_gpu_top for detailed breakdown
intel_gpu_top -l 2>/dev/null | head -5
```

GPU showed RCS 1-3%, power 0.3-0.7W — not heavy, but continuously active
due to benchmarks loading models every 30s.

### Step 4: Identify which containers talk to this one

```bash
docker ps --format "{{.Names}}" | while read c; do
  [ "$c" = "ia-gpu-intel-openvino" ] && continue
  env=$(docker inspect "$c" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | grep -iE "8006|openvino|OPENVINO" | head -3)
  if [ -n "$env" ]; then
    echo "=== $c ==="
    echo "$env"
  fi
done
```

Found: medical-translator, open-webui, nano-fs-tools-mcp, moodle-ia-mcp all
reference the OpenVINO container. But none of them were calling benchmark —
the calls came from `172.18.0.1` (Docker gateway = host network).

### Step 5: Find the host process calling benchmark

```bash
ps aux | grep -iE "benchmark|8006|openvino" | grep -v grep
```

Found the smoking gun:
```
arkantu 337351  curl -s --max-time 45 -X POST -H Content-Type: application/json
  -d {"model": "qwen2.5-7b-instruct-int4-ov"} http://127.0.0.1:8006/v1/admin/benchmark
```

### Step 6: Trace to the source script

```bash
grep -rl "admin/benchmark" /home/arkantu/ --include="*.sh" --include="*.py" --include="*.service" --include="*.timer" 2>/dev/null
```

Found: `/home/arkantu/.config/conky/fetch_containers_stats.py`

The conky stats daemon has `BENCH_INTERVAL = 30` (line 12) and calls
`POST /v1/admin/benchmark` every 30 seconds to display tokens/s in the conky
widget. It also polls `/health`, `/v1/admin/gpu/status`, and `/v1/admin/models`
every 5 seconds (`INTERVAL = 5`).

## Resolution options

1. **Increase BENCH_INTERVAL** to 300 (5 min) or 600 (10 min) — less GPU load,
   tok/s display updates less frequently.
2. **Remove benchmark from conky** — comment out the benchmark block in
   `collect_intel()`, leave health/gpu/models polling. TPS display shows "—".
3. **Make benchmark conditional** — only run if there are active inference
   sessions (requires an endpoint that reports active connections).

## Key lessons

- The benchmark endpoint is expensive: it loads the model and generates tokens.
  It should NOT be called on a short timer for monitoring purposes.
- Docker gateway IP `172.18.0.1` in container logs means the call comes from
  the host, not from another container. Containers appear with their own
  `172.18.x.x` IPs.
- `docker stats --no-stream` doesn't support `--filter` — pass the container ID
  directly as an argument instead.
- Always check `ps aux` on the host when container logs show requests from
  the Docker gateway IP.