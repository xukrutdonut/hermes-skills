# oi-menu Multi-Backend Model Router

Pattern for a bash script that unifies models from multiple OpenAI-compatible
backends (LM Studio + OpenVINO GenAI) into a single interactive menu, with
automatic endpoint routing based on model ID.

## Context

The homelab has two GPU backends:
- **LM Studio** (port 1234) — GGUF models on Intel Arc iGPU (Vulkan) + AMD RX480 (Vulkan)
- **OpenVINO GenAI** (port 8006) — OpenVINO IR INT4 models on Intel Arc iGPU (Level-Zero)

Script: `/home/arkantu/.local/bin/oi-menu`

## Key design decisions

### 1. Two API sources, one parsed output

Query both backends independently, then merge into a single `PARSED_OUTPUT`
string with a pipe-delimited format: `endpoint_flag|model_id|display_text`

- `endpoint_flag = 0` → LM Studio (port 1234, needs Bearer auth)
- `endpoint_flag = 1` → OpenVINO (port 8006, no auth needed)

### 2. Model filtering

- **MoE models in LM Studio**: ALL fail on Vulkan (timeout >60s or decode error).
  Filtered with `is_blacklisted()` checking for 'moe'/'mixtral' in model ID.
- **MoE models in OpenVINO**: DO work (slowly, ~1.4 tok/s, but functional).
  NOT filtered from the OV list.
- **gemma-4-e4b-it on RX480**: incompatible with Vulkan, filtered.
- **Embedding models**: filtered by name ('embedding', 'minilm', 'all-' prefix).
  The OV server's `/v1/models` returns embeddings models (e.g.
  `all-MiniLM-L6-v2-ov`) alongside chat models — the ID doesn't contain
  'embedding', so match on 'minilm' or 'all-' prefix too.

### 3. Endpoint routing on selection

Three parallel bash arrays must stay aligned:
```bash
OPTIONS=()         # display text for select menu
MODEL_IDS=()       # model ID passed to interpreter
MODEL_ENDPOINTS=() # 0=LM Studio, 1=OpenVINO
```

When prepending a special entry (e.g. "auto-multiagent"), ALL three arrays
must get the new element — not just OPTIONS and MODEL_IDS. Forgetting
MODEL_ENDPOINTS causes an off-by-one: every model gets the previous model's
endpoint, so e.g. an LM Studio model routes to OpenVINO and vice versa.

### 4. Mode `-m` (direct model selection)

Detect OpenVINO models by `-ov` suffix in the model ID:
```bash
if [[ "$MODEL" == *-ov ]]; then
  API_BASE="$OVINO_BASE"   # http://localhost:8006/v1
  API_KEY="$OVINO_KEY"     # any string (OV server ignores it)
else
  API_BASE="$LMSTUDIO_BASE" # http://localhost:1234/v1
  API_KEY="$LMSTUDIO_KEY"   # real Bearer token
fi
```

### 5. Health checks

- LM Studio health check is **fatal** (exit 1 if down — the script is useless
  without it).
- OpenVINO health check is **non-fatal** (if down, just skip OV models —
  LM Studio models still work).

## OpenVINO GenAI API (port 8006)

Endpoints (all OpenAI-compatible, no auth required):
- `GET /v1/models` — list models with `loaded: true/false` flag
- `GET /v1/health` — status + `loaded_models` array + `cache_size`
- `POST /v1/chat/completions` — chat (supports `model`, `messages`, `stream`)
- `POST /v1/warmup?model=<id>` — preload/compile a model (slow: 30s+ for
  uncached models)
- `POST /v1/embeddings` — embeddings via NPU/CPU

The server has a `cache_size` limit (default 5). If 5 models are already
loaded, requesting a 6th requires unloading one first — the first chat
completion to an unloaded model can take >60s (warmup + compilation).

Models already loaded respond in <5s. The `loaded` field in `/v1/models`
response tells you which are hot.

## patch tool and API keys

The `patch` tool (skill_manage action=patch) redacts API keys in both
`old_string` and `new_string` parameters, replacing them with `***` or
`«redacted:…»`. When patching a file that contains secrets:

1. The diff shows the redacted form, but the file gets the redacted form too
2. After patching, `grep` for `***` or `«redacted` to find broken references
3. Restore them with a second patch using the literal variable name (e.g.
   `$LMSTUDIO_KEY`) instead of the literal key value — the patch tool won't
   redact a bash variable reference

## Verified working models (as of 2026-09-15)

### OpenVINO GenAI (port 8006) — 8 chat models
All tested with `POST /v1/chat/completions`, max_tokens=10:

| Model | Loaded | Response | Notes |
|-------|--------|----------|-------|
| qwen2.5-3b-instruct-int4-ov | yes | OK | |
| qwen2.5-7b-instruct-int4-ov | yes | OK | |
| qwen2.5-coder-7b-instruct-int4-ov | yes | OK | |
| gpt-oss-20b-int4-ov | yes | OK | Returns analysis text |
| llama-3.2-1b-instruct-int4-ov | yes | OK | |
| llama-3.2-3b-instruct-int4-ov | yes | OK | |
| meta-llama-3.1-8b-instruct-int4-ov | no→yes | OK | Warmup took >30s |
| qwen1.5-moe-a2.7b-chat-int4-ov | yes | OK | Responds in Chinese by default |

### LM Studio (port 1234) — 13 GGUF dense models
All work with auto-load (8-23s delay on first request).

### Filtered (11 models)
- 5 OpenVino IR in LM Studio → "No models loaded" (LM Studio can't serve .xml/.bin)
- 2 MoE qwen1.5 (rx480/intel-arc) → timeout >60s on Vulkan
- mixtral-8x7b → "Failed to load model" (26GB)
- deepseek-v2-lite-chat-moe → timeout >60s
- deepseek-coder-v2-lite-instruct-moe → timeout >60s
- gemma-4-e4b-it (rx480) → incompatible with Vulkan