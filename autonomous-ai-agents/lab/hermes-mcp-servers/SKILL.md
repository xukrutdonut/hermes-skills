---
name: hermes-mcp-servers
description: "Wrap local REST APIs as stdio MCP servers for Hermes."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [hermes, mcp, tools, integration, fastmcp, systemd, rest-api, wrapper]
    related_skills: [hermes-agent]
---

# Connecting Local Services to Hermes via MCP Servers

Hermes Agent has a built-in MCP client that discovers tools from MCP servers at startup and makes them available as first-class tools. This skill covers the **authoring side**: wrapping a local REST API, CLI tool, or backend service as a stdio MCP server that Hermes can call directly.

## When to Use

- User has a local service (REST API, Python backend, CLI tool) and wants Hermes to use it
- User wants to expose a subset of a REST API's endpoints as discrete MCP tools
- User has a desktop app (Electron, etc.) whose backend only runs when the GUI is open, and wants it available headless
- User wants to add a retrieval-only endpoint to a RAG backend so Hermes uses its own LLM for synthesis
- User needs to register a custom MCP server in Hermes config

## Architecture Pattern

```
Hermes Agent  --stdio/JSON-RPC-->  MCP server (Python)  --HTTP REST-->  Local backend
```

The MCP server is a thin Python script that:
1. Receives tool calls via stdio (JSON-RPC over stdin/stdout)
2. Translates each tool call into an HTTP request to the local backend
3. Returns the backend's JSON response as the tool result

This is simpler than reimplementing the backend's logic — the MCP server is just a protocol bridge.

## Step-by-Step: Wrapping a REST API as a stdio MCP Server

### 1. Ensure the backend is running headless

If the backend only runs inside a desktop app (Electron, etc.), extract the startup command and create a systemd user service:

```ini
# ~/.config/systemd/user/my-backend.service
[Unit]
Description=My Backend (headless)
After=default.target

[Service]
Type=simple
WorkingDirectory=/opt/MyApp/resources
Environment="PYTHONUNBUFFERED=1"
Environment="PYTHONIOENCODING=utf-8"
ExecStart=/path/to/venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now my-backend.service
# Verify:
curl -s http://127.0.0.1:8000/health
```

### 2. Author the MCP server

Use the `mcp` Python package (FastMCP) to create a stdio server. Install if needed: `pip install mcp`.

```python
#!/usr/bin/env python3
"""MCP server bridging a local REST API to Hermes tools."""
import json, os, urllib.request, urllib.parse
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("my-service")
BACKEND_URL = os.environ.get("BACKEND_URL", "http://127.0.0.1:8000")

def _get(path: str, params: dict = None) -> str:
    url = f"{BACKEND_URL}{path}"
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    with urllib.request.urlopen(url, timeout=60) as resp:
        return resp.read().decode()

def _post(path: str, body: dict) -> str:
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        f"{BACKEND_URL}{path}", data=data,
        headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode()

@mcp.tool()
def my_search(query: str, k: int = 10) -> str:
    """Search the backend semantically and return results.

    Args:
        query: Search query
        k: Number of results (default 10)
    """
    return _get("/api/search", {"query": query, "k": k})

@mcp.tool()
def my_health() -> str:
    """Check backend health."""
    return _get("/health")

if __name__ == "__main__":
    mcp.run(transport="stdio")
```

Key points:
- Use `urllib` (stdlib) instead of `requests` to avoid dependency issues — the MCP server runs in Hermes' subprocess environment, which may not have `requests` installed
- Each tool needs a docstring — Hermes uses it to decide when to call the tool
- Return raw JSON strings — Hermes parses them as tool results
- Keep the script self-contained (no external config files) — Hermes passes a filtered environment to stdio subprocesses

### 3. Register in Hermes

```bash
# Add the server (pipes "Y" to the interactive enable prompt)
echo "Y" | hermes mcp add my-server --command python3 --args /path/to/mcp-server.py

# Verify
hermes mcp list
hermes mcp test my-server
```

Tools will be registered as `mcp_my_server_<tool_name>` and available in new sessions.

### 4. Verify

```bash
# Test the connection and tool discovery
hermes mcp test my-server

# Start a new Hermes session and ask it to use the tool
hermes chat -q "Search my backend for 'test query'"
```

## Operational health checks

For Zotero MCP deployments, verify the serving process and transport endpoint separately from semantic-index freshness and library coverage. Follow [references/zotero-semantic-index-health.md](references/zotero-semantic-index-health.md) to compare the live Zotero library with indexed `item_key` metadata and full-text coverage.

## Serving an MCP server to another host (SSE) instead of stdio

stdio only serves the process that spawns it. When a *remote* host or container
needs the same server, run it with a network transport bound beyond loopback:

```bash
zotero-mcp serve --transport sse --host 0.0.0.0 --port 8766   # endpoint: /sse
```

- **Do not put `mcpo` in front for this.** mcpo republishes tools as OpenAPI/REST
  for Open WebUI; a client that speaks MCP SSE (GET `/sse` → `event: endpoint` →
  POST JSON-RPC to that session path → replies arrive on the same stream) never
  connects, and you end up chasing a phantom "connection refused / empty result".
  Pick one transport and match the client to it.
- Run it as a systemd **user** unit and set `loginctl enable-linger <user>`;
  otherwise the listener only exists while a session is logged in and vanishes
  after a reboot.
- If the server needs a desktop app (Zotero's local API on `:23119`, etc.), give the
  unit `After=`/`Wants=` on the app's own user unit and prove the app first:
  `curl -o /dev/null -w '%{http_code}' 'localhost:23119/api/users/0/items?limit=1'`.
- Verify with a real handshake (initialize → tools/list → tools/call), never with
  `ss -ltn`: a listening socket says nothing about the protocol.
- A consumer that returns an empty list with **no** error is usually a format
  mismatch, not missing data. Make it log the parsed count *before* filtering.
  Concrete case: `zotero_get_item_metadata` returns the title as a level-1
  header (`# Title`) with no abstract/DOI/date; a consumer anchored on `^##` gets
  empty titles, discards every hit, and reports "nothing found in the library".
  Enrich the item keys through the provider API rather than trusting a tool's
  markdown rendering.

## Pitfalls

1. **`hermes mcp add` is interactive and the piped-`echo Y` trick does NOT work for `--url`** — The stdio (`--command`) path accepts piped `echo Y`, but for a remote `--url` endpoint the enable prompt is a real interactive picker (`Enable all N tools? [Y/n/select]`) that **ignores piped stdin and always ends in "Cancelled."** — the server connects and tools are discovered (you see the full tool list) but nothing is written to config. Register a remote server non-interactively instead by writing the config key directly:
   ```bash
   hermes config set mcp_servers.<name>.url http://127.0.0.1:8766/sse
   hermes mcp list   # shows Transport url + "✓ enabled" + N tools
   ```
   A scalar string value round-trips fine through `hermes config set` (only *lists* get stringified — see #3). Don't fight the prompt; skip it.

2. **`--connect-timeout` gets swallowed as an arg** — `hermes mcp add name --command cmd --args script.py --connect-timeout 10` puts `--connect-timeout` and `10` into the `args` list instead of the config field. Avoid `--connect-timeout` with `hermes mcp add`; set it via `hermes config set mcp_servers.name.connect_timeout 10` after adding.

3. **`hermes config set` stringifies lists** — `hermes config set mcp_servers.name.args '["script.py"]'` stores a YAML string, not a list. Use `hermes mcp add` (which formats correctly) or edit config.yaml via Python/YAML directly.

4. **PYTHONPATH overrides and cwd** — When a Python backend has bundled code in its WorkingDirectory AND override code in a separate directory, `PYTHONPATH` alone may NOT take priority because `python -m uvicorn` inserts the cwd at `sys.path[0]`. Solution: use a wrapper script that does `sys.path.insert(0, '/path/to/override')` before importing uvicorn/run.

5. **Hermes filters environment for stdio MCP servers** — Only `PATH`, `HOME`, `USER`, `LANG`, `LC_ALL`, `TERM`, `SHELL`, `TMPDIR`, and `XDG_*` are inherited. Any other env vars (API keys, config paths) must be explicitly set via the `env` config key:
   ```bash
   hermes config set mcp_servers.my-server.env.MY_API_KEY "secret-value"
   ```

6. **Use stdlib `urllib` not `requests`** — The MCP server runs in Hermes' subprocess environment which may lack `requests`. `urllib.request` is always available and avoids import errors.

7. **Tool docstrings are critical** — Hermes decides which tool to call based on the tool name and description. Write clear docstrings with `Args:` and `Returns:` sections. Without a good description, Hermes may not call the tool when it should.

8. **Retrieval-only vs full RAG** — When connecting a RAG backend, prefer adding a `/api/search` endpoint (retrieval only, no LLM generation) over using the backend's `/api/chat` (which needs its own LLM provider). This lets Hermes use its own (usually better) LLM to synthesize answers from the retrieved passages, and avoids dependency on the backend's LLM provider configuration.

9. **Backend LLM provider may be stale** — RAG backends often have a configured LLM provider (e.g. lmstudio:1234) that may no longer exist. Retrieval-only endpoints bypass this dependency. If full RAG chat is needed, update the backend's provider config to point to a running LLM server.

10. **Test with `hermes mcp test` before starting a session** — This verifies the connection, discovers tools, and reports any errors without needing a full session restart.

11. **Manual process vs systemd service — silent endpoint loss** — When a backend uses a wrapper script (e.g. `start-headless.py`) that injects PYTHONPATH overrides, a manually-started `python -m uvicorn backend.main:app` will run fine but silently miss the override endpoints (custom routes return 404). This happens when someone runs the backend by hand during debugging and forgets to stop it, then the systemd service fails to bind because the port is occupied. **Diagnostic**: `curl -s http://127.0.0.1:8000/openapi.json | python3 -c "import sys,json; print('\n'.join(sorted(json.load(sys.stdin).get('paths',{}).keys())))"` to see which routes are actually registered — if override endpoints like `/api/search` are missing, the running process is not using the wrapper. **Fix**: kill the manual process, then `systemctl --user start <service>`. Verify with `systemctl --user status <service>` that the ExecStart line matches the wrapper script path.

## References

- **[references/mcp-server-template.py](references/mcp-server-template.py)** — Full template for a stdio MCP server wrapping a REST API with GET/POST helpers, multiple tools, and env-based config
