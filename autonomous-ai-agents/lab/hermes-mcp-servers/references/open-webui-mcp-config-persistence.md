# Open WebUI MCP: Config Persistence and API Configuration

Companion to `open-webui-mcp-streamable-http.md`. Covers the config persistence
model, API-based configuration, and tool lifecycle -- the lessons from debugging
why MCP connections vanish after container restarts.

## ENABLE_PERSISTENT_CONFIG and tool_server.connections

### The root cause of "MCP servers disappear after restart"

Open WebUI has a config flag `ENABLE_PERSISTENT_CONFIG` (env var, default `True`).
When set to `False`, `Config.get()` **ignores the database** and returns only the
default values from `DEFAULT_CONFIG` (populated from env vars). This means:

- Writing `tool_server.connections` to the SQLite `config` table via API works
  **while the app is running** (the in-memory state is updated).
- But after a **container restart**, the app reads defaults from `DEFAULT_CONFIG`
  only -- the DB row is ignored. Connections vanish.

This is especially insidious because:
1. The API POST succeeds and persists to DB
2. `GET /api/v1/tools/` returns the tools immediately after
3. Everything looks fine until you restart
4. After restart, 0 connections -- even though the DB row still has them

### Fix: Set TOOL_SERVER_CONNECTIONS as an env var

When `ENABLE_PERSISTENT_CONFIG=False`, use the `TOOL_SERVER_CONNECTIONS` env var
in docker-compose.yml. This populates `DEFAULT_CONFIG["tool_server.connections"]`
directly, so the app always loads the connections at startup:

```yaml
  open-webui:
    environment:
      - ENABLE_PERSISTENT_CONFIG=False
      # MCP tool servers as JSON (survives restarts when persistent config is off)
      - |
        TOOL_SERVER_CONNECTIONS=[
          {"name":"openterminal","url":"http://openterminal-mcp:8003/mcp","type":"mcp","config":{"enable":true}},
          {"name":"searxng","url":"http://searxng-mcp:8092/mcp","type":"mcp","config":{"enable":true}},
          {"name":"moodle-ia","url":"http://moodle-ia-mcp:8097/mcp","type":"mcp","config":{"enable":true}}
        ]
```

Key fields per connection:
- `name`: internal identifier (shown as `server:mcp:<name>` in the tools list)
- `url`: must end in `/mcp` (streamable-http endpoint), using internal Docker DNS
- `type`: must be `"mcp"` (NOT `"openapi"` -- the default is openapi and it won't work)
- `config.enable`: must be `true` -- the tools router checks this at line ~137

### Why direct SQLite writes don't work

Open WebUI uses **async SQLAlchemy** sessions. Writing to the SQLite `config`
table via a separate `sqlite3` connection (e.g., from a shell script) does NOT
propagate to the running app's in-memory state. The app's SQLAlchemy session
has its own connection and transaction state. You MUST use the REST API:

```
POST /api/v1/configs/config/tool_server.connections
```

This updates both the in-memory config and the DB atomically.

## JWT auth for Open WebUI API calls

The API requires a Bearer JWT. Generate it manually inside the container:

```python
import sqlite3, hmac, hashlib, base64, json, time

secret = open("/app/backend/.webui_secret_key").read().strip()
db = sqlite3.connect("/app/backend/data/webui.db")
user_id = db.execute("SELECT id FROM user WHERE role='admin' LIMIT 1").fetchone()[0]

header = base64.urlsafe_b64encode(json.dumps({"alg":"HS256","typ":"JWT"}).encode()).rstrip(b"=").decode()
payload_data = {"sub": user_id, "exp": int(time.time()) + 3600, "iat": int(time.time())}
payload = base64.urlsafe_b64encode(json.dumps(payload_data).encode()).rstrip(b"=").decode()
sig = base64.urlsafe_b64encode(hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
token = f"{header}.{payload}.{sig}"
```

Use as: `Authorization: Bearer <token>`

## Key API endpoints

| Endpoint | Method | Notes |
|----------|--------|-------|
| `/api/v1/tools/` | GET | List all tools including MCP (trailing slash required!) |
| `/api/v1/configs/config/tool_server.connections` | GET | Read current connections |
| `/api/v1/configs/config/tool_server.connections` | POST | Set connections (body: `{"TOOL_SERVER_CONNECTIONS": [...]}`) |
| `/tool_servers/verify` | POST | Verify a single connection (used by UI) |

## Verifying connections from inside the container

```bash
# Test MCP directly with MCPClient (Open WebUI's own code)
docker exec open-webui python3 -c "
import asyncio
from open_webui.utils.mcp.client import MCPClient
async def t():
    async with MCPClient() as c:
        await c.connect_sse('http://openterminal-mcp:8003/mcp')
        print([t.name for t in c.tools])
asyncio.run(t())
"
```

## Frontend visibility checklist

If the API returns tools but the frontend shows nothing:
1. Hard refresh: Ctrl+Shift+R (the frontend caches the tools list aggressively)
2. Check tool server `type` is `"mcp"` not `"openapi"` in the config
3. Check `config.enable` is `true`
4. Check `ENABLE_PERSISTENT_CONFIG` behavior (see above)
5. Tools appear in: Workspace -> Tools (not Admin Settings)
6. To use in chat: toggle the tools icon in the chat input toolbar

## Adding tools to an existing MCP server

When extending an MCP server (e.g., adding `remove`, `write_file`, `mkdir` to
openterminal-mcp), the process is:

1. Edit `app.py` -- add new `@mcp.tool()` functions
2. Rebuild the Docker image: `docker compose build --no-cache <service>`
3. Recreate the container: `docker rm -f <container>; docker compose up -d <service>`
4. Restart Open WebUI so it re-fetches the tool list: `docker restart open-webui`
5. New tools appear automatically -- no need to re-register the connection

The MCP client in Open WebUI discovers tools dynamically on each connection,
so adding tools to the server is enough -- the connection config doesn't change.