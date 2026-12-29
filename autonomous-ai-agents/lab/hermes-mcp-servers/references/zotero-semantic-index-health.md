# Zotero MCP and semantic-index health checks

Use this workflow when asked whether a Zotero MCP is up or whether its semantic index covers the current library. MCP reachability and indexing completeness are separate checks.

## Procedure

1. **Find the process actually serving requests.** Check the active containers and listeners as well as any systemd unit; installations can leave an old unit stopped while a separate container serves the configured port.

   ```bash
   docker ps --format '{{.Names}} {{.Status}} {{.Ports}}' | grep -i zotero
   docker inspect <container> --format '{{.Name}} {{.State.Status}} started={{.State.StartedAt}} mounts={{json .Mounts}}'
   ss -ltnp | grep -E ':<port>'
   systemctl --user status <unit> --no-pager
   ```

   Verify the endpoint for the configured transport, not just the port. Streamable HTTP commonly uses `/mcp`; SSE commonly uses `/sse`. A 404 from `/sse` on a streamable-HTTP server is a transport/path mismatch, not evidence that the server is down. An SSE GET may remain open; use a short curl timeout and interpret an initial HTTP 200 `text/event-stream` as a successful connection.

2. **Check indexing separately from server health.** Run the Zotero MCP CLI against the semantic-index configuration used by the serving process:

   ```bash
   zotero-mcp db-status
   zotero-mcp db-inspect --stats
   ```

   Record collection count, last update, `Should update`, item-type totals, and full-text coverage. `db-status` reporting current only means the configured update policy does not currently request a refresh; it does not prove coverage of the live library. A positive metadata-document count with zero PDF/HTML full-text coverage means records are indexed without full text from attachments.

3. **Measure the live library from Zotero's local API.** When Zotero Desktop is running, paginate `GET http://127.0.0.1:23119/api/users/0/items?limit=100&start=N` and count item keys/types. The `Total-Results` header includes attachments, notes, and annotations; for a substantive top-level-item count, exclude records with `data.parentItem` and item types `attachment`, `note`, and `annotation`. Prefer the API while Zotero is open because its SQLite database can be locked by the application.

4. **Validate identity-level coverage, not just similar totals.** Compare the live Zotero item keys with the semantic collection's metadata field `item_key`. Do not compare Chroma record `ids` unless the implementation explicitly guarantees those are Zotero keys. Report matched substantive keys, missing live keys, and indexed keys absent from the live library; similar aggregate counts alone are not a completeness check. If all or nearly all keys are absent, treat the index as stale or sourced from a different library/configuration until the discrepancy is explained.

5. **Report distinct conclusions.** State whether the MCP endpoint responds, how many semantic records exist and when they were updated, whether live keys match, and whether attachment full text is covered. Do not describe the whole library as processed based only on a healthy endpoint, a recent update timestamp, or a count close to Zotero's total.
