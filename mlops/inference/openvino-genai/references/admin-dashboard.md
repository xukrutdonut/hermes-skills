# Admin Dashboard for OpenVINO GenAI Server

Session: 2026-09-17 — Built a management GUI (similar to LM Studio) for the existing
`intel-gemma4-optimum` container's `server.py`, without replacing the tuned backend.

## What was built

A single `admin_dashboard.py` file (~1200 lines) that defines a FastAPI `APIRouter`
imported by the existing `server.py`. It provides:

1. **SPA dashboard** at `GET /admin` — vanilla HTML/CSS/JS, no external deps, ~30KB
2. **Management API** under `/v1/admin/*` — load/unload models, GPU monitoring,
   system info, benchmarks, logs

The existing server.py tuning (LATENCY, KV f16, SDPA, DYN_QUANT g32, LRU cache,
NPU embeddings) is preserved untouched. The dashboard only adds control over the
existing cache and reads sysfs for GPU metrics.

## Architecture decision: extend server.py vs OVMS

User evaluated OpenVINO Model Server (OVMS) as an alternative. OVMS is headless
(no GUI), would lose the Xe2-specific tuning, and has no LRU eviction. Extending
the existing server.py was chosen (option A) because:

- Preserves all GPU tuning (LATENCY, KV f16, SDPA, DYN_QUANT g32)
- Keeps LRU cache with MAX_CACHED_MODELS=3 (OVMS loads all at once)
- Keeps NPU for embeddings
- No migration risk — additive change only

## Endpoints added

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/admin` | SPA dashboard (HTML) |
| GET | `/v1/admin/system` | CPU, RAM, disk info via psutil |
| GET | `/v1/admin/gpu/status` | GPU freq, tiles, throttle via sysfs |
| GET | `/v1/admin/models` | List all models with size/type/loaded state |
| GET | `/v1/admin/cache` | LRU cache state (slots X/3) |
| POST | `/v1/admin/models/{name}/load` | Load model into cache |
| POST | `/v1/admin/models/{name}/unload` | Unload model from cache |
| POST | `/v1/admin/models/{name}/warmup` | Warmup model |
| POST | `/v1/admin/benchmark` | Benchmark tokens/s |
| GET | `/v1/admin/logs` | Server logs (last N lines) |

## GPU monitoring via sysfs (no intel_gpu_top needed)

The container doesn't have `intel_gpu_top` or `xpu-smi`, but sysfs provides
everything needed. The Intel iGPU (Xe2 128EU, PCI 8086:7d51) is at
`/sys/class/drm/card2/device/drm/card2/`:

```
# GPU frequency
cat /sys/class/drm/card2/device/drm/card2/gt_act_freq_mhz    # actual
cat /sys/class/drm/card2/device/drm/card2/gt_cur_freq_mhz    # current
cat /sys/class/drm/card2/device/drm/card2/gt_max_freq_mhz    # max (2350)
cat /sys/class/drm/card2/device/drm/card2/gt_min_freq_mhz    # min (100)
cat /sys/class/drm/card2/device/drm/card2/gt_boost_freq_mhz  # boost

# Per-tile metrics (gt0 = compute, gt1 = media)
cat /sys/class/drm/card2/device/drm/card2/gt/gt0/rps_act_freq_mhz
cat /sys/class/drm/card2/device/drm/card2/gt/gt0/rps_cur_freq_mhz
cat /sys/class/drm/card2/device/drm/card2/gt/gt0/rc6_residency_ms    # power saving
cat /sys/class/drm/card2/device/drm/card2/gt/gt0/punit_req_freq_mhz

# Throttle reasons (read returns 0 or 1)
cat /sys/class/drm/card2/device/drm/card2/gt/gt0/throttle_reason_thermal
cat /sys/class/drm/card2/device/drm/card2/gt/gt0/throttle_reason_pl1
cat /sys/class/drm/card2/device/drm/card2/gt/gt0/throttle_reason_pl2
cat /sys/class/drm/card2/device/drm/card2/gt/gt0/throttle_reason_prochot
```

Key: the gt metrics are NOT at `/sys/class/drm/card2/device/gt_*` — they're nested
deeper at `/sys/class/drm/card2/device/drm/card2/gt_*` and
`/sys/class/drm/card2/device/drm/card2/gt/gt{0,1}/`.

## Identifying the right DRM card

Multiple cards exist in the container (evdi virtual displays, AMD discrete):
```
card0 -> evdi.0 (virtual display)
card1 -> 0000:01:00.0 (AMD RX480)
card2 -> 0000:00:02.0 (Intel iGPU Xe2)  ← THIS ONE
card3-5 -> evdi.1-3 (virtual displays)
```

Always verify with `ls -la /sys/class/drm/` and check the PCI symlink target.
The Intel iGPU PCI ID is `8086:7d51` (Arrow Lake Xe2 128EU).

## Integration into server.py

Minimal change to server.py — just import the router:

```python
app = FastAPI(title="OpenVINO GenAI Intel Arc Server", version="2.3.0")

try:
    from admin_dashboard import router as admin_router
    app.include_router(admin_router)
    log.info("Admin dashboard cargado en /admin y /v1/admin/*")
except Exception as e:
    log.warning(f"admin_dashboard no disponible: {e}")
```

The try/except ensures the server still works if admin_dashboard.py is missing.

## docker-compose volume mount

```yaml
volumes:
  - ./intel-gemma4-optimum/server.py:/app/server.py:ro
  - ./intel-gemma4-optimum/admin_dashboard.py:/app/admin_dashboard.py:ro
```

Bind mount (not COPY in Dockerfile) so changes take effect on container restart
without rebuilding the image.

## How the dashboard accesses server.py internals

`admin_dashboard.py` imports from `server.py` at runtime:
- `_pipeline_cache` — the LRU cache dict (OrderedDict)
- `_pipeline_locks` — per-model threading.Lock dict
- `_get_or_load_pipeline()` — the model loading function
- `MODELS_DIR`, `DEVICE`, `EMBEDDING_DEVICE` — config constants

This works because both files are in `/app/` and `PYTHONPATH=/app` is set in
entrypoint.sh. The router accesses these via `from server import ...` inside
handler functions (deferred import to avoid circular dependency at module load
time).

## Dashboard features (SPA, vanilla JS)

- **Tab Models**: list all INT4 models with size, type (LLM/VLM/Embedding),
  loaded/not-loaded badge, Load/Unload/Warmup buttons, cache bar (X/3 slots)
- **Tab GPU**: real-time GPU frequency (gt0+gt1 tiles), RC6 residency,
  throttle warnings, frequency chart (flex bars, unlimited history, all
  visible on screen). Auto-refresh every 3s.
- **Tab System**: CPU cores/load, RAM used/total, disk usage on /models.
  Auto-refresh every 3s.
- **Benchmark**: model selector + prompt input + max_tokens -> tokens/s result
- **Logs**: last N log lines, auto-refresh every 10s

## Verified performance

- Qwen3-30B-A3B-Instruct-2507-int4-ov: 19.6 tokens/s (consistent with baseline 21 t/s)
- Load/unload cycle: qwen3-30b unload -> qwen2.5-7b load -> inference OK -> qwen3-30b reload
- Dashboard: HTTP 200, 30KB SPA, all tabs functional

## Pitfalls encountered

1. **Load/unload endpoints use path params, not JSON body**: The initial curl test
   used `POST /v1/admin/models/unload` with `{"model":"name"}` body → 404. Correct
   format is `POST /v1/admin/models/{model_name}/unload` (path parameter).

2. **sysfs gt metrics path is nested**: First attempts read
   `/sys/class/drm/card2/device/gt_cur_freq_mhz` → N/A. The correct path is
   `/sys/class/drm/card2/device/drm/card2/gt_cur_freq_mhz` (double drm/card2 nesting).
   Per-tile metrics are at `.../drm/card2/gt/gt{0,1}/rps_*_freq_mhz`.

3. **`docker compose up -d` may need `--no-deps`**: Without `--no-deps`, compose
   tries to start dependent services. Use `docker compose up -d --no-deps
   intel-gemma4-optimum` to restart only the target service.

4. **Frequency chart: user wants ALL history visible, no scroll**: The user
   explicitly rejected (a) a 40-sample rolling window that discards old data,
   and (b) horizontal scroll to see older bars. The correct design is:
   - `flex: 1 1 0; min-width: 1px; width: 0` on each bar — bars shrink as
     history grows, packing everything into the visible container width
   - `overflow: hidden` on the chart container — no scroll bar
   - No `gpuFreqHistory.shift()` / cap — accumulate forever
   - At 3s/refresh: 10min = ~200 bars, 1h = ~1200 bars, all at 1px wide
   - Do NOT use `flex: 0 0 2px` (fixed-width bars cause overflow) or
     `overflow-x: auto` (introduces scroll, which the user rejected)

## Files

- `admin_dashboard.py` — new file, ~1200 lines, at
  `/home/arkantu/produccion/ia-services-stack/intel-gemma4-optimum/admin_dashboard.py`
- `server.py` — modified (import admin_router, version bump, endpoints list)
- `docker-compose.yml` — modified (add admin_dashboard.py bind mount)