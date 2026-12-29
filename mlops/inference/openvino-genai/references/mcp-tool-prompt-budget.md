# MCP tool schemas vs TTFT: the prompt budget

On an iGPU the prompt the client sends dominates TTFT, and in agentic clients the
tool schemas are usually the largest part of it. Measure that before blaming the
model, the MCP server, or the GPU.

## Measure prefill separately from decode

`POST /v3/chat/completions` with `max_tokens=1`, `temperature:0` and the exact
`tools` payload the client would send; read `usage.prompt_tokens`. Wall time of that
call IS the prefill. Streaming with timestamps gives TTFT for a real request.

Send the identical request twice. OVMS keeps a prefix cache in its dynamic KV cache,
so the repeat comes back in under a second; a fast repeat does NOT mean the first
request is fast. The user's experience is always the cold one.

Useful constant for this stack: JSON tool schemas run ~3.9 chars/token with the
Qwen3 tokenizer, so 12 KB of schemas ≈ 3.1k tokens ≈ 25 s of prefill. Estimate first,
then spend the 90 s measurement only once.

## Measured (Qwen3-30B-A3B-Instruct int4, OVMS, Arc iGPU)

| payload | prompt tokens | TTFT |
|---|---|---|
| no tools, short question | 10 | 0.3 s |
| 43 tools (zotero-mcp, full schemas) | 11 438 | 95 s |
| 8-9 tools, descriptions capped | 2 821 | 17-21 s |
| same 11 438-token payload repeated | 11 438 | 0.8 s (prefix cache) |

Prefill ≈ 120 tok/s, decode ≈ 21 tok/s on this iGPU. Tool RESULTS also land in the
next turn's prompt: a Zotero `search_items` reply is ~1.4k tokens, `get_item_metadata`
~0.5k — a few tool turns put you back over the cache size even after trimming schemas.

## Fix 1 — filter and compact tools in a JSON-RPC proxy

Most MCP servers (FastMCP-based ones included) expose no allowlist or tool-count flag.
Put a tiny proxy in front of the upstream `/mcp`, forward everything untouched, and
rewrite only the `tools/list` response. Client-agnostic: works for LM Studio's
`mcp.json`, Hermes, or anything else that speaks streamable HTTP.

Skeleton (aiohttp, ~90 lines; live copy at `~/mcp-gateways/zotero-lite/proxy.py`,
systemd `--user` unit `zotero-mcp-lite.service`, listens on :8767 → upstream :8765):

```python
ALLOW = {"zotero_search_items", "zotero_get_item_metadata", ...}

def filter_obj(o):
    res = o.get("result")
    if isinstance(res, dict) and isinstance(res.get("tools"), list):
        res["tools"] = [_compact(t) for t in res["tools"] if t.get("name") in ALLOW]
    return o

async def handle(request):
    body = await request.read()
    method = json.loads(body or b"{}").get("method")
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in {"host", "content-length", "connection", "transfer-encoding"}}
    async with aiohttp.ClientSession() as s:
        async with s.request(request.method, UPSTREAM, data=body, headers=headers) as r:
            raw = await r.read()
            if method == "tools/list":
                raw = filter_body(raw)          # handles plain JSON and SSE `data:` lines
            return web.Response(body=raw, status=r.status,
                                content_type=r.headers["Content-Type"].split(";")[0])
```

Rules that make it work:

- **Forward `Content-Type` on the request.** Stripping it (a naive hop-header list)
  makes FastMCP answer `400 Bad Request` on `initialize`. Only drop `content-type`
  when copying RESPONSE headers, where you re-set it explicitly.
- **Filter SSE bodies too.** Streamable-HTTP replies arrive as `event: message` +
  `data: {...}` lines; parse each `data:` payload, filter, re-serialize. A plain
  `json.loads(body)` on the whole response silently never matches.
- **Compaction is most of the win.** Cap the tool-level description at ~400 chars
  and each parameter description at ~100, recursing through `properties`, `items`,
  `anyOf/oneOf/allOf`. Never touch `type`, `required`, `enum`, `default` — the model
  still needs a valid schema. On zotero-mcp this took 43 tools from 44.7 KB to
  11.0 KB while keeping the 9 read tools fully usable.
- **Allowlist reads only.** Write/delete tools out of the list is both a token saving
  and an accidental-destruction guard.
- **Verify after wiring:** `tools/list` count and names, one real `tools/call` through
  the proxy (0.3 s on a warm Zotero), and that a non-allowlisted tool is rejected.

Point the client at the proxy port and restart the client app — LM Studio reads
`mcp.json` at startup, not on reload. Back up `~/.lmstudio/mcp.json` first.

## Fix 2 — the dynamic KV cache is not fixed

OVMS sizes the KV cache from free VRAM at model load. The executor log line says what
you actually got:

```
docker logs ia-gpu-intel-openvino | grep llm_executor
# All requests: 1; Cache type: dynamic, cache usage: 85.5% of 119.2 MB;
```

With another model resident on the same iGPU (LM Studio holding an 8B at 128k context
and 4 parallel slots in GTT), this cache dropped to 88-119 MB ≈ 11k tokens, i.e. about
the size of a 43-tool prompt. A prompt that just fits then thrashes against tool
results arriving in the next turn, and the whole stack looks 10x slower than its
tok/s suggests. Unload the other model (`lms unload <id>`) before serving or
benchmarking the big one; the cache then grows to several GB.

## Pitfall — do not trust timings taken from a sick backend

A restart loop or a hung request invalidates every number you take. Symptoms seen
here: container at 99% CPU with zero inference log lines, requests that stall for
minutes and end in `RemoteDisconnected`, and the model reloading mid-measurement.
Check before measuring:

```bash
docker ps --format '{{.Names}} {{.Status}}' | grep -i openvino
docker logs --tail 40 ia-gpu-intel-openvino | grep llm_executor | tail -3
sudo dmesg -T | grep -iE 'GPU HANG|context reset|Fence expiration' | tail -5
```

Each GPU hang costs ~70 s of model reload plus the lost request; a burst of them
reads exactly like "the model is extremely slow". A crashed/hung OVMS also leaves
orphan generations that keep occupying the executor (it does not cancel on client
disconnect) — restart the container instead of waiting.
