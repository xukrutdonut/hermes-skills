# Open Interpreter MCP Proxy Integration

Session-specific details from integrating nano-fs-tools-mcp (and other MCP
servers) into the Open Interpreter + OpenVINO GenAI stack via an SSE-based
MCP proxy.

## Architecture

```
Open Interpreter (qwen3-mcp.yaml profile)
  → oi_mcp_proxy (port 8007, OpenAI-compatible + tool loop)
    → SSE clients to multiple MCP servers:
      → openterminal-mcp (port 8003) — execute_command, read_file, list_files
      → searxng-mcp (port 8092) — web search
      → nano-fs-tools-mcp (port 8096) — read/write/edit/create_dir/delete_file/delete_dir/move_file/file_info
  → OpenVINO GenAI backend (port 8006) — qwen3-30b-a3b-instruct-2507-int4-ov
```

The proxy (`oi_mcp_proxy.py`) implements the OpenAI chat completions API but
also runs a tool-call loop: when the backend returns `finish_reason: tool_calls`,
the proxy executes each tool call against the appropriate MCP server via SSE,
appends the results as `tool` role messages, and re-requests until the model
returns a natural-language response.

## Key files

- `/home/arkantu/produccion/ia-services-stack/mcp-bridge/oi_mcp_proxy.py` — the proxy
- `/home/arkantu/produccion/ia-services-stack/mcp-servers/nano-fs-tools-mcp/app.py` — FS tools server
- `/home/arkantu/produccion/ia-services-stack/mcp-servers/nano-fs-tools-mcp/Dockerfile` — container build
- `/home/arkantu/.config/open-interpreter/profiles/qwen3-mcp.yaml` — OI profile with system message
- `/home/arkantu/.local/bin/oi-menu` — launcher that starts OI with the profile

## Registering a new MCP server in the proxy

The proxy has a `MCP_SERVERS` dict mapping server names to SSE URLs:

```python
MCP_SERVERS = {
    "openterminal-mcp": os.getenv("OPENTERMINAL_SSE_URL", "http://localhost:8003/sse"),
    "searxng-mcp": os.getenv("SEARXNG_SSE_URL", "http://localhost:8092/sse"),
    "nano-fs-tools-mcp": os.getenv("NANO_FS_SSE_URL", "http://localhost:8096/sse"),
}
```

At startup, the proxy connects to each server via `sse_client`, discovers
tools, and injects them all into the `tools` parameter of every chat
completion request. The model sees ALL tools from ALL registered servers.

That "inject everything" default is expensive on the iGPU: schemas are paid for on
every request. Measure the budget and trim before adding more servers — see
**[mcp-tool-prompt-budget.md](mcp-tool-prompt-budget.md)** (43 tools = 11.4k tokens
= 95 s of prefill on the Arc iGPU).

After adding a server to the dict, restart the proxy:
```bash
sudo systemctl restart oi-mcp-proxy
```

## Updating the model's system message

The OI profile YAML has a `system_message` that must list all available tools
with descriptions. If the model doesn't know a tool exists, it won't call it —
even if the proxy injects it in the `tools` parameter. Group tools by category:

```yaml
system_message: |
  You have access to these tools:
  TERMINAL: execute_command, terminal_read_file, terminal_list_files
  FILESYSTEM: read_file, write_file, edit_file, create_dir, delete_file, delete_dir, move_file, file_info
  SEARCH: search_web
  Rules:
  1. Use tools when the user asks to perform file operations or run commands.
  2. ...
```

## Extending a FastMCP server with new tools

Pattern for adding tools to a FastMCP server with sandboxed filesystem access:

```python
WORKSPACE_DIR = os.environ.get("WORKSPACE_DIR", "/workspace")

def safe_path(path: str) -> str:
    """Resolve path within WORKSPACE_DIR, preventing escape."""
    full = os.path.normpath(os.path.join(WORKSPACE_DIR, path))
    if not full.startswith(WORKSPACE_DIR):
        raise ValueError(f"Path outside workspace: {path}")
    return full

@mcp.tool()
def create_dir(path: str) -> str:
    """Create a directory (and parents) at the given path."""
    os.makedirs(safe_path(path), exist_ok=True)
    return f"Created directory: {path}"

@mcp.tool()
def delete_file(path: str) -> str:
    """Delete a file at the given path."""
    p = safe_path(path)
    os.remove(p)
    return f"Deleted file: {path}"

@mcp.tool()
def delete_dir(path: str) -> str:
    """Delete a directory and all its contents."""
    shutil.rmtree(safe_path(path))
    return f"Deleted directory: {path}"
```

## Pitfalls

### 1. FastMCP streamable-http does NOT expose /sse

FastMCP's default transport is `streamable-http` (endpoint `/mcp`). The SSE
endpoint (`/sse`) is only available when the server is launched with
`--transport sse`. If the proxy uses `sse_client()` (which connects to `/sse`),
the server MUST be launched with `--transport sse`:

```dockerfile
# WRONG — no /sse endpoint, proxy sse_client fails
CMD ["python", "app.py", "--transport", "streamable-http"]

# CORRECT — exposes /sse for sse_client
CMD ["python", "app.py", "--transport", "sse", "--port", "8096"]
```

Symptom: proxy logs show connection errors to `http://localhost:PORT/sse`
while `curl http://localhost:PORT/mcp` works fine.

### 2. docker compose build cache doesn't detect app.py changes

When docker-compose.yml has NO `build:` section for a service (the image is
built manually with `docker build`), `docker compose build` either fails or
uses a stale cache. And even with a `build:` section, `docker compose build`
(with cache) may not detect changes to `app.py` if the Dockerfile `COPY`
layer hash hasn't changed.

Fix: always use `--no-cache` when rebuilding after code changes:
```bash
docker build --no-cache -t nano-fs-tools-mcp:latest /path/to/context/
```

After rebuild, stop + remove the old container and run a new one:
```bash
docker stop nano-fs-tools-mcp; docker rm nano-fs-tools-mcp
docker run -d --name nano-fs-tools-mcp --restart unless-stopped \
  -p 8096:8096 -v /home/arkantu/produccion:/workspace \
  -e WORKSPACE_DIR=/workspace nano-fs-tools-mcp:latest
```

### 3. Verify tools are actually in the running image

After building, verify the image has the new code before recreating:
```bash
docker run --rm nano-fs-tools-mcp:latest grep -c "create_dir" /app/app.py
# Should return >0. If 0, the build didn't pick up the changes.
```

### 4. Container must mount the workspace volume

The nano-fs-tools-mcp container needs `-v /home/arkantu/produccion:/workspace`
to access the host filesystem. Without it, all paths resolve to the container's
internal `/workspace` which is empty. The `WORKSPACE_DIR=/workspace` env var
must match the mount target.

### 5. System message must list ALL tools

The model will not call tools it doesn't know about. Even though the proxy
injects tools in the OpenAI `tools` parameter, the system message in the OI
profile YAML is what the model reads to decide which tool to use. If a tool
isn't mentioned in the system message, the model may ignore it or hallucinate
a different tool name.

## Verification: end-to-end test

```bash
# 1. Verify MCP server exposes tools via SSE
python3 -c "
import asyncio
from mcp import ClientSession
from mcp.client.sse import sse_client
async def main():
    async with sse_client('http://localhost:8096/sse') as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            print([t.name for t in tools.tools])
asyncio.run(main())
"

# 2. Verify proxy injects all tools
journalctl -u oi-mcp-proxy --no-pager -n 20 | grep -i tool

# 3. End-to-end: ask the model to create a file
curl -s http://localhost:8007/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen3-30b-a3b-instruct-2507-int4-ov",
       "messages":[{"role":"user","content":"Create a directory called test-fs-tools and write a file hola.txt inside it with the text Hola Mundo"}]}'

# 4. Verify on disk
ls -la /home/arkantu/produccion/test-fs-tools/
cat /home/arkantu/produccion/test-fs-tools/hola.txt
```