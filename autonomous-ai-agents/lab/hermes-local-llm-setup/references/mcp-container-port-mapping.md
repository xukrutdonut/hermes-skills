# MCP Server / Container Port Mapping to LM Studio

When MCP servers or other Docker containers need to reach an LM Studio
container, they must use the **host-mapped port**, not the container-internal
port.

## Problem

The `nano-fs-tools-mcp` container in `ia-services-stack` had:
```yaml
INTEL_HOST_URL=http://192.168.0.100:1234/v1
```

But `lms-amd-rx480` maps `1235->1234/tcp`. Port 1234 is only reachable
from within the LM Studio container itself. From any other container,
`http://192.168.0.100:1234/v1` returns `ConnectError` while
`http://192.168.0.100:1235/v1` works.

## Diagnostic

```bash
# Check the actual port mapping
docker port lms-amd-rx480
# Output: 1234/tcp -> 0.0.0.0:1235

# Test from the MCP container
docker exec nano-fs-tools-mcp python3 -c "
import httpx
for port in [1234, 1235]:
    try:
        r = httpx.get(f'http://192.168.0.100:{port}/v1/models', timeout=3)
        print(f'{port}: {r.status_code} OK')
    except Exception as e:
        print(f'{port}: FAIL - {type(e).__name__}')
"
```

## Fix

1. Edit `docker-compose.yml` — change the env var to the host-mapped port:
```yaml
- INTEL_HOST_URL=http://192.168.0.100:1235/v1
```

2. Recreate the container. `docker compose up -d` may be blocked by the
   terminal tool's long-lived-process detector. Use direct commands:
```bash
docker stop nano-fs-tools-mcp
docker rm nano-fs-tools-mcp
docker run -d --name nano-fs-tools-mcp --restart unless-stopped \
  -p 8096:8096 \
  -v /home/arkantu/produccion:/workspace \
  -e WORKSPACE_DIR=/workspace \
  -e INTEL_OPENVINO_URL=http://192.168.0.100:1236/v1 \
  -e INTEL_HOST_URL=http://192.168.0.100:1235/v1 \
  -e AMD_NODE_URL=http://192.168.0.80:1234/v1 \
  nano-fs-tools-mcp:latest
```

3. Verify:
```bash
docker exec nano-fs-tools-mcp python3 -c "
import httpx; r=httpx.get('http://192.168.0.100:1235/v1/models',timeout=5)
print(r.status_code, [m['id'] for m in r.json().get('data',[])])
"
```

## General Rule

For any Docker container that exposes `HOST_PORT->CONTAINER_PORT`:
- From **inside** that container: use `CONTAINER_PORT`
- From **outside** (other containers, host): use `HOST_PORT`
- From **other Docker containers** on a different network: use
  `http://<host-ip>:<HOST_PORT>/v1`

This applies to all env vars that reference LM Studio or llama-server
endpoints: `INTEL_HOST_URL`, `AMD_NODE_URL`, `INTEL_OPENVINO_URL`,
`delegation.base_url`, etc.

## Bind Address: 127.0.0.1 vs 0.0.0.0 (Docker Reachability)

Even with the correct IP and port, a host service is only reachable from
Docker containers if it binds to `0.0.0.0` (all interfaces) — NOT if it
binds to `127.0.0.1` (localhost only).

### Diagnosis

```bash
# Check what address each service listens on
ss -tlnp | grep -E '1234|8006|1235'
# 127.0.0.1:1234  → only reachable from host itself (NOT from containers)
# 0.0.0.0:8006    → reachable from containers via 172.17.0.1 (Docker gateway)
```

### Which services bind where (observed on khazad-dum)

| Port | Service | Bind Address | Reachable from Docker? |
|------|---------|-------------|----------------------|
| 1234 | LM Studio (host, Intel Arc) | 127.0.0.1 | NO |
| 8006 | OpenVINO GenAI container | 0.0.0.0 | YES (via 172.17.0.1) |
| 1235 | LM Studio (lms-amd-rx480 container) | 0.0.0.0 | YES (via 172.17.0.1) |

### Reaching 127.0.0.1-bound services from containers

When a service binds to `127.0.0.1` (e.g., LM Studio desktop on the host),
there are three options:

1. **socat proxy** — run a TCP forwarder on a 0.0.0.0 address:
   ```bash
   socat TCP-LISTEN:1234,bind=0.0.0.0,reuseaddr,fork TCP:127.0.0.1:1234
   ```
   Then containers use `http://<host-ip>:1234/v1`. A socat instance on
   `192.168.0.100:1234` is already running on khazad-dum for this purpose.

2. **`--network host`** — start the container with host networking so
   `localhost` inside the container IS the host's localhost. No port
   mapping needed.

3. **Rebind the service** — configure LM Studio to listen on `0.0.0.0`
   instead of `127.0.0.1` (Developer → Server Settings → Host).

### Docker bridge gateway (172.17.0.1)

The default Docker bridge network assigns `172.17.0.1` as the gateway
(the host). Containers can reach host services bound to `0.0.0.0` via
this IP:

```bash
# From inside any container on the default bridge network:
curl http://172.17.0.1:8006/v1/models   # works (service binds 0.0.0.0)
curl http://172.17.0.1:1234/v1/models   # FAILS (LM Studio binds 127.0.0.1)
```

This is distinct from port mapping: even if the port is correctly
mapped, the bind address determines reachability. Always check with
`ss -tlnp` when a container reports "Connection refused" to a host
service.

## Testing the nano-fs-tools MCP subagent_task

After fixing the port, test the MCP's LLM routing:

```bash
docker exec nano-fs-tools-mcp python3 -c "
import httpx, json, time
url = 'http://192.168.0.100:1235/v1/chat/completions'
payload = {
    'model': 'llama-3.2-3b-instruct',
    'messages': [{'role':'user','content':'Escribe una funcion factorial en Python'}],
    'max_tokens': 200, 'temperature': 0.3
}
t0 = time.time()
r = httpx.post(url, json=payload, timeout=60)
t1 = time.time()
print(f'Status: {r.status_code}')
print(f'Time: {t1-t0:.1f}s')
print(f'Tokens: {r.json().get(\"usage\",{})}')
print(f'Response: {r.json()[\"choices\"][0][\"message\"][\"content\"][:200]}')
"
```

Expected: 200 OK, ~7s, valid Python code response.