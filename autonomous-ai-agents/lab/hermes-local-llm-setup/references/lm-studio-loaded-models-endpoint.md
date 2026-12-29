# LM Studio: Detecting Which Models Are Actually Loaded in VRAM

LM Studio exposes two model-listing endpoints with different schemas. Using
the wrong one breaks any monitoring script, conky widget, or health check
that needs to know what is in VRAM right now.

## Endpoint Comparison

### `/v1/models` (OpenAI-compatible)

```bash
curl -s http://127.0.0.1:1235/v1/models
```

Returns a flat list with no load state:

```json
{
  "data": [
    {"id": "olmoe-1b-7b-instruct", "object": "model", "owned_by": "organization_owner"},
    {"id": "qwen3-1.7b-instruct",  "object": "model", "owned_by": "organization_owner"}
  ],
  "object": "list"
}
```

No `loaded` field, no `state` field. Every model LM Studio knows about is
listed regardless of whether it is in VRAM.

### `/api/v0/models` (LM Studio native)

```bash
curl -s http://127.0.0.1:1235/api/v0/models
```

Returns rich metadata including `state`:

```json
{
  "data": [
    {
      "id": "olmoe-1b-7b-instruct",
      "type": "llm",
      "publisher": "rx480",
      "arch": "olmoe",
      "compatibility_type": "gguf",
      "quantization": "Q4_K_M",
      "state": "loaded",
      "max_context_length": 4096,
      "loaded_context_length": 4096
    },
    {
      "id": "qwen3-1.7b-instruct",
      "type": "llm",
      "state": "not-loaded",
      "max_context_length": 40960,
      "capabilities": ["tool_use"]
    }
  ]
}
```

Key fields only in `/api/v0/models`:
- `state`: `"loaded"` or `"not-loaded"` — the definitive VRAM indicator
- `type`: `"llm"`, `"embeddings"`, etc.
- `quantization`: e.g. `"Q4_K_M"`
- `max_context_length`: model's native ctx
- `loaded_context_length`: ctx the model was actually loaded with
- `publisher`, `arch`, `compatibility_type`, `capabilities`

## The Bug Pattern

Any script that does:

```python
data = http_get_json('http://127.0.0.1:1235/v1/models')
for m in data['data']:
    loaded = m.get('loaded', False)   # ALWAYS False — field doesn't exist
```

will report zero loaded models even when one is active in VRAM. The fix is
to switch to `/api/v0/models` and check `state == "loaded"`:

```python
data = http_get_json('http://127.0.0.1:1235/api/v0/models')
for m in data['data']:
    loaded = m.get('state', '') == 'loaded'
```

## Affected Monitoring Components

In the Khazad-dum conky setup (`~/.config/conky/`):
- `fetch_containers_stats.py` — `collect_amd()` polls the API and writes
  `/tmp/conky_containers.dat` with `AMD_NUM_LOADED:N` and per-model lines
- `containers_render.py` — reads the .dat file and renders the conky widget

The Intel OpenVINO container (`ia-gpu-intel-openvino`, port 8006) uses a
different API (`/v1/admin/models` with a real `loaded` boolean field), so
it was not affected by this bug — only the AMD/LM Studio side was.

## Verifying the Fix

```bash
# After patching, restart the daemon and check the .dat file:
kill <pid_of_fetch_containers_stats.py>
python3 ~/.config/conky/fetch_containers_stats.py &
sleep 3
grep AMD /tmp/conky_containers.dat
# Should show AMD_NUM_LOADED:1 (or more) and AMD_M0_NAME:<model>
```