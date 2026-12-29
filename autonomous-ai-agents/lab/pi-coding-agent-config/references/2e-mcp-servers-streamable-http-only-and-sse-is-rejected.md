# 2e. MCP servers: streamable HTTP only, and `sse` is rejected

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


`bash` is a builtin — a pi that "no ejecuta órdenes" is just missing `bash` in
`defaultTools`. To give it a remote terminal instead, register the server in
`<agentdir>/mcp.json`, not `settings.json`:

```json
{"mcpServers": {"openterminal": {
  "url": "http://127.0.0.1:8008/mcp",
  "description": "Terminal sandbox: ejecutar comandos bash y operar ficheros.",
  "exposure": "direct",
  "toolExposure": {"execute_command": "direct", "terminal_read_file": "direct",
                   "terminal_list_files": "direct", "*": "codemode"}}}}
```

Rules learned the hard way:

- pi speaks **stdio or streamable HTTP**; `"type": "sse"` and `/sse` URLs are
  rejected outright. A FastMCP server started as `mcp.run(transport="sse")`
  answers `404` on `/mcp`, so make the transport selectable by env and run a
  second instance: `MCP_TRANSPORT=http MCP_PORT=8008` (endpoint is `/mcp`, no
  trailing slash, path from `settings.streamable_http_path`). Confirm with
  `curl -X POST .../mcp -H 'Accept: application/json, text/event-stream' -d
  '{"jsonrpc":"2.0","id":1,"method":"initialize",...}'` — a 200 with
  `mcp-session-id` proves the endpoint before pi is involved.
- Default `exposure` is `codemode` (tools invisible to the model, reachable only
  from codemode scripts) — a small local model will simply never call it. Use
  `exposure: direct` plus `toolExposure` to declare only the 2-3 tools it needs
  and leave the rest `codemode`; every direct tool is permanent prompt cost.
- mcp.json is per agent dir: a server added under `~/.pi/agent` does not exist in
  `~/.pi/r480` and vice versa. `pi mcp list` (run with `PI_CODING_AGENT_DIR` for
  the profile) prints `connected, N tools (exposure, global)` — that is the proof
  the config resolves; then prove the tool works end-to-end with
  `pi --mode json -p "usa mcp__<server>__execute_command para ..."` and check the
  side effect on disk yourself.
- "Port free" must be verified: a stray service on the chosen port makes the
  new instance die on bind while an unrelated app answers the curl probe with a
  plausible `404`/JSON. Check `ss -tlnp` with sudo and the PID, not just
  `curl -o /dev/null -w '%{http_code}'`.
- **`-builtin:mcp` in `extensions` hides every MCP direct tool.** With the MCP
  builtin disabled, `pi mcp list` still reports `connected, N tools` but the
  model's `toolsAdded` never shows them (the tools are kept for codemode only)
  and a `toolCall` for `mcp__...` returns `Tool ... not found`. Symptom looks
  like a broken registration: don't chase `toolExposure`, check `extensions`
  first — a profile that disables `-builtin:mcp` must drop that entry to expose
  MCP tools at all.
- **`defaultTools` is a name allowlist, and MCP tools are `mcp__<server>__<tool>`.**
  With `defaultTools` set, only the named tools (or a wildcard) reach the model;
  `[]` is not "all", and listing the bare server names does nothing because the
  real names carry the `mcp__` prefix. Expose the whole server with one entry
  `mcp__<server>__*` (or list `mcp__zotero_mcp__zotero_add_item` etc.), then
  verify in `toolsAdded`, not in `pi mcp list`. The web package tools are bare
  (`web_search`, `source_check`, `fetch_content`, `get_search_content`).
- **The MCP server id in `defaultTools` MUST be the name pi sanitizes to, i.e.
  hyphens become underscores.** pi builds the tool name as
  `mcp__${server}__${tool}` and then replaces every `-` with `_`, and the
  `defaultTools` wildcard is matched EXACTLY against that sanitized name. So a
  server registered as `zotero-graph` in `mcp.json` must appear in
  `defaultTools` as `mcp__zotero_graph__*` (underscore) — the intuitive
  `mcp__zotero-graph__*` (hyphen) silently matches NOTHING, every direct tool of
  that server drops out of `toolsAdded`, is degraded to codemode, and the model
  answers "no tengo acceso a esa herramienta" while the MCP itself is fine and
  `pi mcp list` still reports `connected, N tools (direct)`. Symptom: a zotero-graph
  forest/analyze tool never reached a chat model even though the server connected.
  Diagnose by diffing `toolsAdded` against a session that used to work and reading
  the tool-call names the model actually saw (underscore there, hyphen in the
  allowlist = the bug). A server whose unique name already carries only
  underscores (`zotero_mcp`) is unaffected. Check the wildcard in BOTH `mcp.json`
  (server id) and `settings.json` (`defaultTools`), and in the profile spec in
  git, or a later `pi-profile apply` regenerates the wrong entry.
- **A tool added to an existing MCP server's source stays invisible to the
  model until its name lands in that server's `toolExposure`.** The
  `"*": "codemode"` catch-all silently hides anything not listed: the model's
  `toolsAdded` never gains it and a tool call returns `Tool ... not found`
  while `pi mcp list` still reports `connected, N tools`. Extend the explicit
  list in mcp.json, then start a NEW pi session (a live bridge keeps the old
  tool set).
- **stdio MCP in mcp.json takes `command` (string) + `args` (array), NOT a single array.**
  `{"command": "/usr/bin/python3", "args": ["server.py"]}` is accepted;
  `{"command": ["/usr/bin/python3", "server.py"]}` is rejected with `server "x"
  needs either "command" (stdio) or "url" (streamable HTTP)`. Also add the
  wildcard `mcp__<server>__*` to `defaultTools` or the direct MCP tools stay
  invisible to the model even when `pi mcp list` shows them connected.
- **Packages must be declared `npm:<pkg>` (`npm:pi-web-access`), not `<pkg>`.**
  Without the `npm:` prefix pi accepts the setting, installs nothing, and the
  package's tools silently stay out of `toolsAdded`. The prefix is what makes
  `pi-profile apply` / `pi install` materialise it under `npm/node_modules/`.
  Confirm the module exists there after install (`ls node_modules/`); a package
  present in `settings.packages` but absent from `toolsAdded` usually means the
  entry lacks the prefix or the `-builtin:mcp`/allowlist bug above.

