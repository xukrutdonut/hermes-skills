# Open WebUI MCP Integration: SSE → Streamable HTTP Migration

## Context

Open WebUI (v0.11+) has native MCP client support, but it uses **exclusively**
the Streamable HTTP transport (`streamablehttp_client` from the MCP Python SDK).
It does NOT support the older SSE transport. FastMCP servers configured with
`transport="sse"` will return HTTP 200 on `/sse` (SSE streaming) but Open WebUI's
MCP client will fail the connection test because it sends POST requests to `/mcp`.

## Diagnosis

### Symptom
Open WebUI → Admin Settings → MCP → add server URL → "Connection failed"

### Quick check: which transport is the server using?
```bash
# Check the logs — FastMCP logs the transport on startup
docker logs <mcp-container> 2>&1 | grep -i 'transport'
# SSE:        "transport 'sse' on http://0.0.0.0:PORT/sse"
# Streamable: "transport 'streamable-http' on http://0.0.0.0:PORT/mcp"
```

### Verify connectivity from inside the Open WebUI container
```bash
# SSE server (old) — responds to GET /sse with text/event-stream
docker exec open-webui curl -sS -m 5 http://<mcp-host>:<port>/sse

# Streamable HTTP server (new) — responds to POST /mcp with JSON-RPC
docker exec open-webui curl -sS -m 5 -X POST http://<mcp-host>:<port>/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test","version":"1.0"}}}'
```

A successful streamable-http response starts with:
```
event: message
data: {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-03-26",...}}
```

## Fix: Change transport in FastMCP app.py

One-line change per server:
```python
# OLD (SSE — not compatible with Open WebUI)
mcp.run(transport="sse", host="0.0.0.0", port=XXXX)

# NEW (Streamable HTTP — compatible with Open WebUI)
mcp.run(transport="streamable-http", host="0.0.0.0", port=XXXX)
```

The endpoint path changes automatically:
- SSE:            `http://host:PORT/sse`
- Streamable HTTP: `http://host:PORT/mcp`

## FastMCP Version Requirements

| FastMCP Version | streamable-http support |
|-----------------|------------------------|
| 3.x             | Yes (from 3.4+)        |
| 4.x             | Yes (native)           |

Check with: `docker exec <container> pip show fastmcp | grep Version`

## Docker Compose: rebuild after changing app.py

If the compose service uses `image:` without `build:`, `docker compose up -d`
will NOT pick up the changed app.py — it reuses the cached image. Two fixes:

### Option A: Add `build:` directive to compose (recommended)
```yaml
  my-mcp-server:
    build:
      context: ./mcp-servers/my-mcp-server
      dockerfile: Dockerfile
    image: my-mcp-server:latest
    container_name: my-mcp-server
    ...
```
Then: `docker compose build --no-cache my-mcp-server && docker compose up -d my-mcp-server`

### Option B: Build manually
```bash
docker build --no-cache -t my-mcp-server:latest ./mcp-servers/my-mcp-server/
docker compose up -d --force-recreate my-mcp-server
```

## Open WebUI MCP Configuration

In Open WebUI: Profile → Settings → Admin Settings → MCP tab (NOT Connections).

Add each server:
- Name: `OpenTerminal`
- URL: `http://openterminal-mcp:8003/mcp`  (internal Docker DNS, no /sse)

The URL uses internal Docker network DNS (service name), not localhost or host IP.

## Extracting source from an existing Docker image

When a container's source code (app.py) was lost from the filesystem but the
image still exists:
```bash
docker run --rm <image>:latest cat /app/app.py > ./mcp-servers/<name>/app.py
```
Then create a Dockerfile for it:
```dockerfile
FROM python:3.11-slim
WORKDIR /app
RUN pip install --no-cache-dir fastmcp httpx
COPY app.py .
CMD ["python", "app.py", "--port", "XXXX"]
```