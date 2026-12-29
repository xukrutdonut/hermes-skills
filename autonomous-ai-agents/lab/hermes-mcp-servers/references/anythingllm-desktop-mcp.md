# Connecting MCP servers to AnythingLLM Desktop (remote HTTP/SSE servers)

Covers the OTHER direction from the stdio pattern in SKILL.md: AnythingLLM Desktop acts as the MCP client and consumes already-running HTTP/SSE MCP servers (docker containers, systemd user services). No wrapper needed — only config + reload.

## Config location (real, not the docs one)

- Real file: `~/.config/anythingllm-desktop/storage/plugins/anythingllm_mcp_servers.json`. The app's own settings UI writes a DIFFERENT file that may be empty/stale — when "the config didn't reload", inspect this file first; it is often `{"mcpServers": {}}`.
- Edit it with `read_file` + `patch` (the write tool refuses this tree); back it up with `.bak` first.

## Config shape

```json
{
  "mcpServers": {
    "searxng":      {"type": "sse", "url": "http://localhost:8092/sse"},
    "openterminal": {"type": "sse", "url": "http://localhost:8004/sse"},
    "zotero":       {"type": "sse", "url": "http://localhost:8765/sse"}
  }
}
```

- Probe each endpoint before writing it in: `curl -s -m 4 -o /dev/null -w "%{http_code}" -H 'Accept: text/event-stream' http://localhost:<port>/sse` — expect 200. Same for the app-local API it wraps (e.g. Zotero local API on :23119).
- Match transport to what the server actually serves: if `/mcp` returns 404 but `/sse` returns 200, use `"type": "sse"` + `/sse`. Do not copy `streamable` from docs without probing.
- Prefer systemd user units (`systemctl --user enable --now <svc>`, check Linger ON with `loginctl show-user <user> -p Linger`) over a docker container or an mcpo bridge when both exist; document in the compose/service which one is canonical.

## Reload

Config changes are NOT hot-reloaded: press **Refresh** in Agent Skills inside AnythingLLM (no app restart needed). There is no file watcher in the AppImage bundle. Tell the user the exact button — don't restart the app for them.

## Data-plane pitfall (Zotero-class recovery)

When restoring a desktop app's library, verify the data plane the user states before scanning remote hosts/NAS/gluster: check the app's own dataDir config (e.g. Zotero profile prefs.js `dataDir`), confirm the path is a REAL directory not a symlink to a dead mount (`ls -la` + `readlink -f`), and find the newest pristine sqlite copy to restore from. Killing the app and deleting `*-wal`/`*-shm` before swapping in a restored sqlite is required, and the app rewrites/restores on first launch. Attachments (`storage/`) and the sqlite often have separate fates — report them separately, honestly, and only from local facts.