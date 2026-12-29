# Multi-Backend Benchmark Container

Benchmarking OpenVINO GenAI (Intel Arc iGPU) vs LM Studio GGUF backends (Intel Arc Vulkan, AMD RX480 Vulkan) from a single Docker container.

## Architecture

The benchmark container runs Python 3.12-slim with no GPU dependencies — it only makes HTTP requests to the backends via `host.docker.internal` or `--network host`. This keeps the container lightweight and avoids GPU driver issues.

Three backends, three ports:
- OpenVINO GenAI: port 8006 (OpenAI-compatible API, no auth)
- LM Studio Intel Arc: port 1234 (may have API auth enabled)
- LM Studio AMD RX480: port 1235 (linked via LMLink, typically no auth)

## Running the harness

The maintained harness is `benchmark/bench_both_gpus.py` in the ia-services-stack
repo, run from the host with plain `python3`. There is **no benchmark container**:
the `dual-gpu-benchmark` compose profile, `benchmark/Dockerfile`,
`benchmark_all.py`, `bench_openvino.py` and `benchmark_dual_gpu.py` were deleted as
dead plumbing (the image was never built). Do not resurrect them — a host-side
script needs no GPU libraries, only HTTP access, so it avoids the whole driver
problem the container was meant to isolate.

```bash
cd /home/arkantu/produccion/ia-services-stack
python3 benchmark/bench_both_gpus.py --only arc  --no-concurrency --reps 1 --max-tokens 32 --out-dir /tmp/bench-smoke
python3 benchmark/bench_both_gpus.py                 # both backends, full run
```

`--only arc|rx480` selects a backend, `--no-concurrency` skips the concurrency
sweep, `--out-dir` takes the JSON + Markdown output directory (gitignored as
`benchmark/results/`). Always smoke-test Arc-only with `--no-concurrency --reps 1
--max-tokens 32` before a full run — the first Arc chat request is where an OVMS
GPU hang surfaces, and a 32-token single-rep run exposes it in seconds.

## Benchmark script design

### Streaming-based metrics

Use `POST /v1/chat/completions` with `stream: true` and parse SSE chunks to measure:
- **TTFT** (Time To First Token): time from request to first content token
- **tok/s**: completion_tokens / generation_time (excludes TTFT)
- **tok/s_overall**: completion_tokens / total_time (includes TTFT/load)
- **load_time**: time to first byte (model loading on cold-start backends)

### Cross-backend model name mapping

OpenVINO IR models have `-int4-ov` suffix; GGUF models don't. Map them:

```python
MODEL_EQUIVALENCE = {
    "qwen2.5-3b-instruct":         "qwen2.5-3b-instruct-int4-ov",
    "qwen2.5-coder-7b-instruct":   "qwen2.5-coder-7b-instruct-int4-ov",
    "qwen1.5-moe-a2.7b-chat":      "qwen1.5-moe-a2.7b-chat-int4-ov",
}
```

### Resilience pattern: independent backend checking

Two separate failure modes, two separate defences. Handle both, they are not the
same bug.

**(a) A backend is down before/for the whole run** — check each backend
independently and skip the failed one instead of aborting:

```python
intel_ok = not (intel_err or intel_data is None)
amd_ok = not (amd_err or amd_data is None)

if not intel_ok:
    print(f"WARN: Intel not available, continuing with AMD only")
if not intel_ok and not amd_ok:
    return results  # both down, nothing to do
```

For each model, run both backends in parallel (ThreadPoolExecutor) if both are available, or run the available one alone.

### Model cleanup between tests

LM Studio keeps models loaded in VRAM. Between tests, unload stale models to avoid VRAM exhaustion:

```python
# GET /api/v0/models -> find models with state="loaded"
# POST /api/v0/models/unload with {"model": model_id}
```

## Pitfalls (confirmed)

### 1. LM Studio 0.4.x API auth tokens are NOT in config files

LM Studio 0.4.23 stores the API authentication token in the Electron app's Local Storage (leveldb), NOT in any readable JSON config file. Checked locations:
- `~/.lmstudio/settings.json` — no auth fields
- `~/.lmstudio/.internal/ui-state/*.json` — no auth fields
- `~/.config/LM Studio/Preferences` — no auth fields
- `~/.config/LM Studio/Local Storage/leveldb/*` — binary, token embedded but not extractable

The token is only visible in the LM Studio UI: Developer > Server Settings > API Authentication.

If auth is enabled and you don't have the token, skip that backend rather than failing the entire benchmark.

### 2. RX480 Vulkan engine rejects certain GGUF models

These models fail with HTTP 400 "engine protocol runtime loading error" on the RX480 (AMD Vulkan):
- `ministral-8b-instruct-2410`
- `qwen1.5-moe-a2.7b-chat`
- `gemma-4-e4b-it`

This is likely a format/architecture compatibility issue with the RX480's llama.cpp Vulkan backend. The models work fine on Intel Arc Vulkan (LM Studio port 1234).

**Confirmed 2026-09-15**: `gemma-4-e4b-it` appears in the LM Studio model list
on the `lms-amd-rx480` container (port 1235) but crashes on load with a Vulkan
engine error. It was removed from the RX480 model directory
(`/home/arkantu/modelos/rx480/gemma-4-E4B-it/`, 5.0 GB GGUF) and the container
was restarted (`docker restart lms-amd-rx480`) so LM Studio rescanned and
dropped it from the menu. **Operational practice**: when a model is confirmed
incompatible with a backend, remove it from that backend's model directory —
keeping it only pollutes the model menu and risks accidental selection. The
model continues to work on Intel Arc (LM Studio port 1234) and OpenVINO.

### 3. RX480 cold-start TTFT is very high

The RX480 loads models from storage on each request (no preloading). TTFT ranges 7-15s vs 0.3-2s for OpenVINO (which preloads models in RAM). This makes tok/s_overall misleading for RX480 — always report both TTFT and tok/s separately.

### 4. meta-llama-3.1-8b may emit EOS early

On the RX480, meta-llama-3.1-8b-instruct generated only 42 tokens (out of 200 max) before stopping. This is model behavior (EOS token), not a backend issue. Always report tokens_generated alongside max_tokens.

**(b) A backend dies MID-request** — the case that actually bites. On this host
the Arc/OpenVINO backend can take a real i915 GPU hang during a chat request and
restart, which kills every remaining model in the run unless the driver is
wrapped. Close **each per-model call** in a retry that waits for the endpoint to
come back:

```python
_CRASH_MARKERS = ("Connection refused", "Remote end closed", "RemoteDisconnected",
                  "Connection reset", "EOF occurred", "Bad Gateway", "502", "503",
                  "urlopen error", "timed out")

def looks_like_crash(res):
    # base this on the error TEXT, not on status == "fail": a response can carry a
    # partial ttft_s and still have died on the connection.
    err = str(res.get("error") or "")
    return any(m in err for m in _CRASH_MARKERS)

def endpoint_up(url):
    try:
        json.load(urlopen(url + "/v1/models", timeout=5)); return True
    except Exception:
        return False

def run_resilient(fn, url, label, log):
    r = fn()
    if not looks_like_crash(r):
        return r
    first = r.get("error")
    if wait_until_up(url):            # poll /v1/models every 3s, cap ~900s
        r = fn()
        r["recovered_after_crash"] = True
        r["first_error"] = first
    else:
        r["endpoint_down"] = True
    return r
```

Rules that make this work rather than thrash:
- **One retry, not a loop.** Cap it and record `recovered_after_crash` (retried and
  succeeded) or `endpoint_down` (never came back) in the JSON, and tag the Markdown
  row `(tras reinicio de OVMS)` / `(endpoint caido)`. A silent skip is worthless — the
  report must say the crash happened.
- **Only wrap a backend whose service auto-restarts.** OVMS runs with
  `restart: unless-stopped`, so waiting actually pays off. LM Studio (RX480) does
  not, so a wait there just burns 15 minutes before failing anyway.
- **`bench_concurrency` must propagate `status`/`error` up to the model level.**
  Swallowing the exception into the per-level list makes the crash invisible to the
  wrapper above it.

### OVMS-specific concurrency-quirk: the served id is NOT the dir name, and the LLM can vanish mid-sweep

Two OVMS facts that turn a clean-looking sweep into silent zeros if ignored:

- **Read `/v1/models` for the exact served id before building the request.** The
  on-disk dir (`Qwen3-4B-int4-ov`) and the graph/servlet name OVMS serves
  (`Qwen3B-4B-int4-ov`) can differ, and OVMS 404s on a name that does not match.
  A harness whose model list is the floppy of dir names (or is stale) burns the
  whole run on 404s. Resolve the id from `/v1/models` at startup, never from
  `ls /models` or a checked-in list.
- **An intense concurrency pass can make OVMS drop the LLM servable mid-sweep**
  while the container stays Up for hours: `/v1/models` then answers `{"data":[]}`
  (HTTP 200!) until OVMS re-compiles/re-loads the model. The `endpoint_up` probe
  above only checks a 200, so it reports "up" while the model is actually gone and
  every request 404s/errors — mid-sweep the bench quietly records zero-wall 0s or
  per-request errors. Before EACH concurrency level (and before the prefill pass
  that follows), poll `/v1/models` until `data` CONTAINS the model id and it has
  settled (a reload can show `data:[<id>]` before the first completion succeeds).
  `task` retries are not enough: the model re-appears on its own, so `wait_until_up`
  on the bare endpoint returns instantly and the level fires into a dead model.

The working pattern is a per-level gate: `GET /v1/models`, grep for the exact id;
`time.sleep(5)` and retry until present (cap ~2-3 min), THEN run the level. Treat a
"request succeeded but completion_tokens==0" or a wall of identical `err` tuples as
the reload symptom, not a per-request transient — re-check `/v1/models` before
assuming the endpoint is healthy.

### Kernel events: grep for the GPU hang, not just the RX480 signatures

A `kernel_events()` that only greps the AMD patterns (`ring timeout`, `PRT request`,
`gfxhub page fault`) reports **nothing** for an Intel hang, so the report looks clean
while the backend silently restarted. Grep both families:

```
GPU HANG|context reset|i915.*reset|i915.*Error|ring timeout|PRT request|gfxhub page fault|segfault
```

Diagnose the hang itself from the host, no sudo needed:

```bash
journalctl -k -b --no-pager | grep -iE "i915|GPU HANG|drm" | tail -30
head -60 /sys/class/drm/card2/error     # Intel iGPU = card2 here; error state is saved on hang
```

The chain to expect: `GPU HANG: ecode ... in ovms [pid]` -> `GPU error state saved to
/sys/class/drm/cardN/error` -> `context reset due to GPU hang` (i915 recovers the
iGPU itself) -> `ovms[pid]: segfault` and `clWaitForEvents, error code: -14
CL_EXEC_STATUS_ERROR_FOR_EVENTS_IN_WAIT_LIST` -> container restart. The iGPU
survives; OVMS segfaults on the Level-Zero error and Docker brings it back. So this
is **not a harness bug and not a dead GPU** — it is a hang plus an OVMS robustness
bug, and the harness's job is to survive it, not to fix it.

Corollary: `docker logs <container>` can end days before a restart you know happened;
do not infer liveness or restart time from the log's last timestamp — check
`docker inspect` (StartedAt/Restarts/ExitCode) instead.

## Sample results (200 tokens, 2026-09-15)

| Model | Backend | Tokens | TTFT | tok/s | Total |
|---|---|---|---|---|---|
| qwen2.5-3b | OpenVINO | 193 | 2.16s | 6.2 | 33.5s |
| qwen2.5-3b | RX480 GGUF | 200 | 7.73s | 43.0 | 12.4s |
| qwen2.5-7b | OpenVINO | 193 | 0.68s | 11.8 | 17.0s |
| gpt-oss-20b | OpenVINO | 197 | 0.96s | 14.1 | 14.9s |
| llama-3.2-1b | RX480 GGUF | 200 | 2.96s | 94.9 | 5.1s |
| llama-3.2-3b | RX480 GGUF | 200 | 9.41s | 40.5 | 14.4s |
| qwen2.5-coder-7b | RX480 GGUF | 200 | 15.29s | 21.4 | 24.6s |

Key insight: RX480 wins on raw tok/s for small models (1B-3B). OpenVINO wins on TTFT for 7B+ models (preloaded vs cold-start). The MoE model is unusable on both (~1.5 tok/s).