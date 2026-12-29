# Distinguishing MCP transports on a local HTTP endpoint

Post this to a candidate URL and read the response:

```bash
curl -sS -X POST http://127.0.0.1:<port>/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}'
```

- A JSON-RPC result with `serverInfo` → streamable HTTP, use `/mcp` in mcp.json.
- Empty/404 on `/mcp` → try `/sse`; an SSE-bridge answers with an `event:` stream (session opens there, messages go via `/messages`). Use the `/sse` URL in mcp.json.
- Also try the root path `/` before assuming the port is wrong.

Common local servers and their transports (ia-services stack as deployed):

| Server | Endpoint | Notes |
|---|---|---|
| searxng | `:8092/sse` | SSE bridge; tool `search_web` |
| nano-fs-tools | `:8096/sse` | SSE bridge, **Docker**; plan/subagent/file tools only, no shell |
| openterminal | `:8004/sse` | systemd service, NOT Docker; `execute_command` + `terminal_*` run on the host |
| fetch | `:8095/sse` | SSE bridge |
| moodle-ia | `:8097/mcp` | streamable HTTP |
| zotero | `:8765/mcp` | streamable HTTP; duplicate SSE container on :8766 — don't configure both |

## Listing tools and calling one

The transport check proves the endpoint speaks MCP; it does not prove which tools it
has. A config entry can point at a live server that lacks the tool the chat needs, and
the model then answers in prose ("I have no bash tool") rather than erroring. Always list:

```bash
python3 scripts/mcp_probe.py http://127.0.0.1:8004/sse
python3 scripts/mcp_probe.py http://127.0.0.1:8004/sse execute_command '{"command":"echo $HOSTNAME; uname -a"}'
```

Run the tool call itself, not just the listing, when the question is "does this server
execute on the host or in a container": the hostname in the output answers it definitively.

## SSE reply framing

An SSE bridge answers with several events (a `notifications/message` often arrives before
the result), so a probe that keeps only the first `data:` line returns a notification and
looks like a timeout or an empty result. Loop over events and match on `id`.

