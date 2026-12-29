# OpenVINO Model Server (OVMS) Deployment

Session-validated migration from a custom FastAPI server.py wrapping
`LLMPipeline` to the official OpenVINO Model Server (OVMS) container.
Covers multi-model config.json, per-model graph.pbtxt for tool_parser,
and Open WebUI integration.

## When to use OVMS vs custom server.py

- **OVMS** is preferred when you want: multi-model serving without writing
  a custom server, automatic tool_parser/reasoning_parser detection from
  chat_template.jinja, OpenAI-compatible API out of the box, and no
  manual tool-call parsing code.
- **Custom server.py** is needed when you want: custom tool-call parsing
  (brace-balancing for Qwen3, gpt-oss Harmony format cleanup), streaming
  with tools buffering, admin dashboard, or embedding sub-batching.
- OVMS handles tool calling natively via the chat template — no manual
  string extraction needed. The model generates tool calls in its native
  format and OVMS returns them as structured `tool_calls` in the
  OpenAI response.

## OVMS container deployment

### docker-compose service

```yaml
ia-gpu-intel-openvino:
  image: openvino/model_server:latest-gpu
  container_name: ia-gpu-intel-openvino
  restart: unless-stopped
  devices:
    - /dev/dri:/dev/dri
  environment:
    - ONEAPI_DEVICE_SELECTOR=level_zero:*
    - ZE_AFFINITY_MASK=0
  volumes:
    - /home/arkantu/modelos/.openvino-ir:/models:ro
  ports:
    - "8006:8000"
  shm_size: "64gb"    # critical for GPU compilation
  ipc: host           # shared memory for large model loading
  networks:
    - ia-routing-stack
```

Key points:
- `shm_size: "64gb"` is critical — default 64MB is too small for GPU model compilation
- `ipc: host` allows shared memory access for large model loading
- Volume mount is read-only (`:ro`) — OVMS only reads models
- Image `openvino/model_server:latest-gpu` includes Intel compute runtime

### Version

OVMS 2026.4.0 confirmed running. Check with:
```bash
docker logs ia-gpu-intel-openvino 2>&1 | grep -i "version\|OVMS"
```

## config.json — the multi-model registry

Located at the root of the models directory (e.g. `/models/config.json`
inside container, `/home/arkantu/modelos/.openvino-ir/config.json` on host).

### Format

```json
{
  "model_config_list": [
    {
      "config": {
        "name": "LFM2-8B-A1B-int4-ov",
        "base_path": "/models/LFM2-8B-A1B-int4-ov",
        "target_device": "GPU"
      }
    },
    {
      "config": {
        "name": "Qwen3-4B-int4-ov",
        "base_path": "/models/Qwen3-4B-int4-ov",
        "target_device": "GPU"
      }
    }
  ]
}
```

### CRITICAL: tool_parser and reasoning_parser do NOT go in config.json

OVMS validates config.json against a schema. Including `tool_parser` or
`reasoning_parser` fields causes startup errors like:
```
Property 'tool_parser' is not allowed
```

These fields belong ONLY in the per-model `graph.pbtxt` file.

### Allowed fields per model entry

Only these fields are accepted in config.json model entries:
- `name` — model ID (used in API requests, must match directory name)
- `base_path` — absolute path to model directory inside container
- `target_device` — "GPU", "CPU", "NPU", etc.

### Generating config.json with OVMS CLI

```bash
# Inside the container, or use docker exec:
docker exec ia-gpu-intel-openvino /ovms/bin/ovms --config_path /models/config.json \
  --add_to_config /models/LFM2-8B-A1B-int4-ov --name LFM2-8B-A1B-int4-ov \
  --target_device GPU
```

Repeat `--add_to_config` for each model. Or write config.json manually
(it's a simple JSON file).

## graph.pbtxt — per-model tool_parser configuration

Each model directory should contain a `graph.pbtxt` file that tells OVMS
how to handle the model, including tool_parser and reasoning_parser.

### How OVMS detects tool_parser automatically

OVMS reads `chat_template.jinja` from the model directory on startup.
If the template contains tool-calling branches (e.g. `{% if tools %}`),
OVMS auto-detects and sets the appropriate parser. The logs show:

```
Using manually configured tool_parser: hermes3
Using manually configured reasoning_parser: qwen3
```

Even without a graph.pbtxt, OVMS may auto-detect parsers. But creating
graph.pbtxt explicitly ensures correct parser assignment.

### graph.pbtxt format

Based on the LFM2-8B working example. The format is protobuf text:

```
model_config {
  name: "LFM2-8B-A1B-int4-ov"
  base_path: "/models/LFM2-8B-A1B-int4-ov"
  target_device: "GPU"
  config {
    tool_parser: "lfm2"
    reasoning_parser: "lfm2"
  }
}
```

For models without tool calling (qwen2.5-7b with parser=none):
```
model_config {
  name: "qwen2.5-7b-instruct-int4-ov"
  base_path: "/models/qwen2.5-7b-instruct-int4-ov"
  target_device: "GPU"
}
```

### Known tool_parser values

| Parser | Models | Notes |
|---|---|---|
| `hermes3` | Qwen3-4B, Qwen3-30B-A3B, LFM2-8B (optional) | Most common for Qwen family |
| `gptoss` | gpt-oss-20b | Both tool_parser and reasoning_parser |
| `gemma4` | gemma-4-26b-a4b | Both tool_parser and reasoning_parser |
| `lfm2` | LFM2-8B-A1B | Liquid AI format |
| `qwen3` | reasoning_parser only (Qwen3 models) | Auto-detected from chat_template |
| `none` | qwen2.5-7b | No tool calling support |

### Generating graph.pbtxt with OVMS CLI

```bash
docker exec ia-gpu-intel-openvino /ovms/bin/ovms \
  --config_path /models/config.json \
  --configure /models/Qwen3-4B-int4-ov \
  --tool_parser hermes3
```

This creates/updates the graph.pbtxt in the model directory. For models
with reasoning_parser, add `--reasoning_parser qwen3`.

### Manually creating graph.pbtxt

If the OVMS CLI is unavailable or you prefer manual creation, write the
graph.pbtxt file directly in the model directory. Use the format above.
This was validated for 3 new models (Qwen3-30B, gpt-oss-20b, Qwen3-4B)
and all loaded successfully.

## Startup and model loading

### Loading sequence

OVMS loads models sequentially on startup. Small models load first
(~10-20s), large models take longer (Qwen3-30B 16G: ~60-90s, gpt-oss-20b
12G: ~60s). Total startup time for 8 models: ~3-5 minutes.

### Checking model availability

```bash
# List all models and their status
docker logs ia-gpu-intel-openvino 2>&1 | grep "AVAILABLE"
# Should show one line per model: "Model X state changed to AVAILABLE"

# Check for errors
docker logs ia-gpu-intel-openvino 2>&1 | grep -E "error|failed|No version"

# Verify via API
curl -s http://localhost:8006/v1/models | python3 -m json.tool
```

### "No version found" warning

OVMS looks for numeric subdirectories (e.g. `/models/ModelName/1/`) as
version directories. If the model files are directly in the model root
(no numeric subdirectory), it logs a "No version found" warning but
still loads the model via graph.pbtxt. This is benign — the warning
appears for all models without version subdirectories.

### Full model loading log pattern

```
Initializing model: LFM2-8B-A1B-int4-ov
Using manually configured tool_parser: lfm2
Using manually configured reasoning_parser: lfm2
Model LFM2-8B-A1B-int4-ov state changed to AVAILABLE
```

## Testing model endpoints

### Basic chat test

```bash
curl -s -X POST http://localhost:8006/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "Qwen3-4B-int4-ov",
    "messages": [{"role": "user", "content": "What is 15 * 37?"}],
    "max_tokens": 200
  }' | python3 -m json.tool
```

### Tool calling test

```bash
curl -s -X POST http://localhost:8006/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "Qwen3-4B-int4-ov",
    "messages": [{"role": "user", "content": "What is the weather in Madrid?"}],
    "tools": [{"type": "function", "function": {"name": "get_weather", "parameters": {"city": "Madrid"}}}],
    "max_tokens": 200
  }' | python3 -m json.tool
```

The response should include `finish_reason: "tool_calls"` with structured
`tool_calls` array — no manual text parsing needed.

## Open WebUI integration

### Updating the endpoint

The Open WebUI `OPENAI_API_BASE_URLS` env var must point to the OVMS
container name:

```yaml
environment:
  - OPENAI_API_BASE_URLS=http://ia-gpu-intel-openvino:8000/v1;http://ia-gpu-amd-rx480:1234/v1
  - OPENAI_API_KEYS=ollama;ollama
  - ENABLE_PERSISTENT_CONFIG=False
```

When migrating from the old custom server, update both the env var and
the DB config table (if `ENABLE_PERSISTENT_CONFIG=True`):

```python
# Update DB endpoint URL (when ENABLE_PERSISTENT_CONFIG=True)
cur.execute("UPDATE config SET value = ? WHERE key = 'openai.api_base_urls'",
    (json.dumps(['http://ia-gpu-intel-openvino:8000/v1', ...]),))
```

### Enabling tool calling in Open WebUI model entries

Open WebUI does NOT auto-detect tool calling capability from the
endpoint. You must create entries in the `model` SQLite table with
`function_calling: true` in the `meta` JSON field.

#### Model table schema

```
id (TEXT, PK) | user_id (TEXT) | base_model_id (TEXT) | name (TEXT) |
params (TEXT/JSON) | meta (TEXT/JSON) | updated_at (BIGINT) |
created_at (BIGINT) | is_active (BOOLEAN)
```

#### Creating model entries with tool calling

```python
import sqlite3, json, time

db = sqlite3.connect('/var/lib/docker/volumes/STACK_open-webui-data/_data/webui.db')
cur = db.cursor()

USER_ID = "your-user-id-here"
now = int(time.time())

models = [
    {
        "id": "qwen3-4b",  # Open WebUI display ID
        "base_model_id": "Qwen3-4B-int4-ov",  # must match OVMS model name
        "name": "Qwen3-4B (fast, dense 4B)",
        "function_calling": True,
        "description": "Fastest model with tool calling"
    },
    # ... more models
]

for m in models:
    meta = {
        "capabilities": {
            "builtin_tools": False,
            "function_calling": m["function_calling"],
            "terminal": False
        },
        "description": m["description"]
    }
    params = {"temperature": 0.7}
    cur.execute("""
        INSERT OR REPLACE INTO model
        (id, user_id, base_model_id, name, params, meta, updated_at, created_at, is_active)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
    """, (m["id"], USER_ID, m["base_model_id"], m["name"],
          json.dumps(params), json.dumps(meta), now, now))

db.commit()
```

#### Key points

- `base_model_id` MUST match the OVMS model name (from config.json `name` field)
- `id` is the Open WebUI display identifier (can be anything)
- `meta.capabilities.function_calling` controls whether the tools toggle
  appears in the UI for that model
- Only set `function_calling: true` for models with a tool_parser in
  graph.pbtxt (hermes3, gptoss, gemma4, lfm2). Models with parser=none
  should have `function_calling: false`
- Restart Open WebUI after DB changes: `docker restart open-webui`
- `ENABLE_PERSISTENT_CONFIG=False` means env vars override DB config on
  restart, but model table entries are always read from DB

#### Accessing the DB from host

The DB is in a Docker volume. Use sudo to access from host:
```bash
DB=/var/lib/docker/volumes/STACK_open-webui-data/_data/webui.db
echo "$SUDO_PASS" | sudo -S python3 -c "import sqlite3; ..."
```

Or write a Python script to /tmp and run with sudo:
```bash
cat > /tmp/create_models.py << 'EOF'
# ... python code ...
EOF
echo "$SUDO_PASS" | sudo -S python3 /tmp/create_models.py
```

Note: `sqlite3` CLI is NOT available inside the open-webui container.
Use Python's `sqlite3` module instead.

## Model directory structure

### Expected layout

```
/models/                          # container mount point
├── config.json                   # multi-model registry
├── LFM2-8B-A1B-int4-ov/
│   ├── openvino_model.xml
│   ├── openvino_model.bin
│   ├── tokenizer.json
│   ├── tokenizer_config.json
│   ├── chat_template.jinja       # tool calling template
│   ├── config.json               # model architecture config
│   └── graph.pbtxt               # OVMS tool_parser config
├── Qwen3-4B-int4-ov/
│   ├── openvino_model.xml
│   ├── openvino_model.bin
│   ├── ...
│   └── graph.pbtxt
└── ... (more models)
```

### Model directory unification via symlink

When migrating models to a new storage location, create a symlink at
the old path so docker-compose volume mounts continue working without
modification:

```bash
# Move models to new location
rsync -avP /old/path/.openvino-ir/ /new/path/.openvino-ir/

# Fix permissions (files created by Docker may be root-owned)
sudo chown -R $USER:$USER /new/path/.openvino-ir/

# Create symlink at old path
rm -rf /old/path/.openvino-ir
ln -s /new/path/.openvino-ir /old/path/.openvino-ir

# Verify
ls -la /old/path/.openvino-ir  # should show "-> /new/path/.openvino-ir"
```

The docker-compose volume mount `/old/path/.openvino-ir:/models` will
follow the symlink and mount the new location transparently.

## Downloading int4-ov models from HuggingFace

OpenVINO org on HuggingFace publishes pre-quantized INT4 OpenVINO IR
models. These are ready to use — no conversion needed.

```bash
# Using huggingface_hub
python3 -c "
from huggingface_hub import snapshot_download
snapshot_download('OpenVINO/Qwen3-4B-int4-ov', local_dir='/path/to/Qwen3-4B-int4-ov')
"

# Search for available models:
# https://huggingface.co/OpenVINO (filter by int4-ov)
```

### Model sizes (int4-ov, on disk)

| Model | Size | Architecture | Active params | tool_parser |
|---|---|---|---|---|
| Qwen3-4B-int4-ov | 2.2G | dense 4B | 4B | hermes3 |
| LFM2-8B-A1B-int4-ov | 4.2G | MoE 8B/1B | 1B | lfm2 |
| qwen2.5-7b-instruct-int4-ov | 4.2G | dense 7B | 7B | none |
| gpt-oss-20b-int4-ov | 12G | MoE 20B | ~3.6B | gptoss |
| Qwen3-30B-A3B-Instruct-2507-int4-ov | 16G | MoE 30B/3.3B | 3.3B | hermes3 |
| gemma-4-26b-a4b-it-int4-ov | 15G | MoE 26B/4B | 4B | gemma4 |

### Pitfall: parallel downloads share bandwidth

When downloading multiple models simultaneously with
`huggingface_hub`, progress bars may appear stuck (0% for minutes) as
bandwidth is shared. Downloads will complete — just wait. A single
download at a time is more predictable for large models (>10G).

## Pitfalls

1. **config.json schema rejection**: `tool_parser` and `reasoning_parser`
   are NOT allowed in config.json. They cause schema validation errors at
   startup. Put them in graph.pbtxt only.

2. **shm_size too small**: Default Docker shm_size (64MB) is insufficient
   for GPU model compilation. Set `shm_size: "64gb"` (or at least 16gb)
   in docker-compose. Without this, large models fail to compile on GPU.

3. **Container name change breaks Open WebUI**: When renaming the OVMS
   container (e.g. from `intel-gemma4-optimum` to `ia-gpu-intel-openvino`),
   update `OPENAI_API_BASE_URLS` in Open WebUI's compose env. If
   `ENABLE_PERSISTENT_CONFIG=True`, also update the DB config table.

4. **Models with .cache directory from HuggingFace**: The `.cache/`
   directory created by `huggingface_hub` downloads is harmless. OVMS
   ignores it. The "No version found" warning is about missing numeric
   version subdirectories, not about `.cache/`.

5. **sqlite3 CLI not in open-webui container**: Use `python3 -c` with the
   `sqlite3` module to interact with the DB. For host-side access, the
   DB is in a Docker volume requiring sudo.

6. **gpt-oss-20b verbose reasoning on simple prompts**: gpt-oss-20b
   tends to produce long reasoning chains even for simple questions
   (e.g. "15*37" triggers analysis about arrays and Latin squares).
   This is a model behavior, not a bug. Use `max_tokens` to limit.
   Qwen3 models are more direct for simple math.

7. **OVMS loads models sequentially**: 8 models take 3-5 minutes to all
   reach AVAILABLE state. Don't panic if only 3-4 are AVAILABLE after
   60 seconds. Check logs with `grep AVAILABLE` after 3-5 minutes.