# MCP over SSE: single-stream client pitfalls (Python, raw http.client)

When a worker pool shares one hand-rolled MCP client over the legacy `/sse` transport (long-lived GET stream + POSTs to `/messages/?session_id=`), the service hangs WITHOUT logging errors. Rules for writing or repairing such a client.

## Rules

1. **Serialize the entire call lifecycle with one `threading.RLock`** held across reset → open-stream → POST → read-response. A `Lock` around only the POST leaves the session reset free to close the GET stream another thread is mid-read on → server raises `ClosedResourceError`, the reader never wakes. RLock because `call_tool` wraps `_post` internally (nested acquisition).

2. **Treat `202 Accepted` on a POST as NOT proof of delivery.** The server accepts the POST and drops the message silently when its session resource is dead — the client then blocks forever waiting for a correlated response on the SSE stream. This is why the hang shows no errors: nothing timed out client-side. Detect via the server-side `journalctl` of the MCP service (`raise ClosedResourceError` right after a POST from the client IP).

3. **Open a FRESH SSE session per tool call** (reset connection, re-GET `/sse`, re-`initialize`) instead of reusing one long-lived session. Overhead is ~0.1 s per call — negligible against the correctness win: idle server-side sessions die (idle timeout or prior corruption) and POSTs to their stale `session_id` vanish per rule 2.

4. **Retry once on error/timeout in `call_tool`**, returning `{"error": ...}` rather than raising, so worker threads degrade to "no refs found" instead of stalling the pool.

5. **Set a socket timeout on the SSE GET connection** (passed to the http.client connection) so a dead stream surfaces as a read timeout after bounded seconds instead of an infinite block.

## Diagnosis pattern

Symptom: pool of N workers prints the first N task starts, then silence; zero CPU; no WARN lines; no connections to the downstream LLM endpoint (`ss -tn state established '( sport = :8006 )'`). Check: server-side journal of the MCP service for `ClosedResourceError` following POSTs from the client host — confirms dead-session POSTs. Reproduce/validate a fix by running the client class directly inside the container (`docker exec $CID python3 -c "..."`) with concurrent calls via `ThreadPoolExecutor` — a single-threaded test passing does NOT validate the concurrency fix.

## Sanity test before deploy

```python
from concurrent.futures import ThreadPoolExecutor

def call(q): return c.call_tool("zotero_semantic_search", {"query": q, "limit": 1})
with ThreadPoolExecutor(4) as ex:
    rs = list(ex.map(call, ["a", "b", "c", "d"]))
print(all(r and "error" not in r for r in rs))  # must be True
```
