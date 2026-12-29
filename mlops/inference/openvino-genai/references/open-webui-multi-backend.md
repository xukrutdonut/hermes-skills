# Open WebUI as Unified Multi-Backend Frontend

Session-validated configuration for deploying Open WebUI as a single
frontend that aggregates multiple OpenAI-compatible GPU backends
(Intel Arc OpenVINO GenAI + AMD RX480 LM Studio).

This replaces the earlier lm-chat proxy approach (see
[multi-backend-proxy-integration.md](multi-backend-proxy-integration.md),
now deprecated).

## When to use this pattern

- You have 2+ OpenAI-compatible LLM backends on different GPUs and want
  one web UI for all of them
- You want to replace a custom proxy (lm-chat, etc.) with a maintained
  upstream project (Open WebUI)
- You need per-backend model tagging/prefixing so users can distinguish
  which GPU serves each model

## docker-compose service definition

```yaml
open-webui:
  image: ghcr.io/open-webui/open-webui:main
  container_name: open-webui
  restart: unless-stopped
  ports:
    - "3000:8080"
  volumes:
    - open-webui-data:/app/backend/data
  environment:
    # --- Backends OpenAI-compatible (semicolon-separated) ---
    - ENABLE_OPENAI_API=True
    - OPENAI_API_BASE_URLS=http://intel-gemma4-optimum:8000/v1;http://lms-amd-rx480:1234/v1
    - OPENAI_API_KEYS=ollama;ollama
    # JSON config: prefix_id + tags per backend index
    - OPENAI_API_CONFIGS={"0":{"prefix_id":"intel-arc","tags":["OpenVINO","Intel-Arc"]},"1":{"prefix_id":"amd-rx480","tags":["LM-Studio","AMD-RX480"]}}
    # --- Ollama disabled (no Ollama in this stack) ---
    - ENABLE_OLLAMA_API=False
    # --- Auth ---
    - WEBUI_AUTH=true
    - ENABLE_SIGNUP=False
    - WEBUI_NAME=IA Services Stack
    # CRITICAL: see pitfall below
    - ENABLE_PERSISTENT_CONFIG=False
  networks:
    - ia-routing-stack        # for intel-gemma4-optimum
    - lms-amd-rx480-net       # external network for lms-amd-rx480
  deploy:
    placement:
      constraints:
        - node.hostname == khazad-dum
volumes:
  open-webui-data:
```

## Critical pitfall: ENABLE_PERSISTENT_CONFIG

**Default is `True`** — Open WebUI seeds its SQLite DB with config defaults
on first boot. If the DB defaults are seeded before the env vars are read
(or if a previous run seeded empty values), the DB wins and your
`OPENAI_API_BASE_URLS` are silently ignored. Symptom: `GET /api/models`
returns 401 (auth works) but zero models appear even though backends are
reachable.

**Fix: set `ENABLE_PERSISTENT_CONFIG=False`** so env vars always prevail
over DB-stored config on every restart. This ensures backends are loaded
from the compose definition, not from whatever was in the DB.

Verification after deploy:
```bash
# Check env vars are applied to the DB
docker exec open-webui python3 -c "
import sqlite3
db = sqlite3.connect('/app/backend/data/webui.db')
c = db.cursor()
c.execute('SELECT key, value FROM config WHERE key LIKE \"%openai%\"')
for r in c.fetchall(): print(f'{r[0]} = {r[1][:200]}')
"
# Should show:
#   openai.enable = true
#   openai.api_base_urls = ["http://intel-gemma4-optimum:8000/v1", "http://lms-amd-rx480:1234/v1"]
#   openai.api_keys = ["ollama", "ollama"]

# Verify models load (requires auth token)
docker exec open-webui python3 -c "
import urllib.request, json
data = json.dumps({'email':'USER','password':'PASS'}).encode()
req = urllib.request.Request('http://localhost:8080/api/v1/auths/signin', data=data, headers={'Content-Type':'application/json'})
token = json.loads(urllib.request.urlopen(req).read())['token']
req2 = urllib.request.Request('http://localhost:8080/api/models', headers={'Authorization': f'Bearer {token}'})
models = json.loads(urllib.request.urlopen(req2).read())
print(f'Total models: {len(models[\"data\"])}')
for m in models['data']: print(f'  {m[\"id\"]}')
"
```

## Multi-backend env var syntax

Open WebUI supports multiple OpenAI-compatible backends via semicolon-separated lists:

| Env var | Format | Example |
|---|---|---|
| `OPENAI_API_BASE_URLS` | `url1;url2;...` | `http://backend-a:8000/v1;http://backend-b:1234/v1` |
| `OPENAI_API_KEYS` | `key1;key2;...` | `ollama;ollama` (dummy keys for no-auth backends) |
| `OPENAI_API_CONFIGS` | JSON object keyed by index | `{"0":{"prefix_id":"gpu-a"},"1":{"prefix_id":"gpu-b"}}` |

The index in `OPENAI_API_CONFIGS` corresponds to the position in the
semicolon-separated lists. `prefix_id` is prepended to model IDs in the
UI (e.g. `intel-arc.qwen2.5-7b-instruct-int4-ov`). `tags` appear as
labels next to each model.

## Network requirements

Each backend must be reachable from the Open WebUI container via Docker
networks. If backends are in different compose stacks, use an external
network:

```yaml
networks:
  ia-routing-stack:        # internal to this stack
    external: false
  lms-amd-rx480-net:       # external, from another compose stack
    external: true
    name: lms-amd-rx480_default
```

## First-run setup

1. Deploy: `docker compose up -d open-webui`
2. Wait for healthcheck to pass (~30s for embedding model download)
3. Browse to `http://<host>:3000` — the first registered user becomes admin
4. After registering, set `ENABLE_SIGNUP=False` to lock down further registrations
5. Verify models appear in the UI dropdown (grouped by backend prefix)

## Replacing lm-chat with Open WebUI

When migrating from a custom proxy (lm-chat) to Open WebUI:

1. Remove the old service from docker-compose.yml
2. Remove the old container: `docker rm -f lm-chat`
3. Update any other services that pointed to the old LM Studio host port
   (e.g. `http://127.0.0.1:1234` or `http://192.168.0.100:1234`) to use
   the containerized backend DNS names instead
4. The old `LMSTUDIO_URL` / `INTEL_HOST_URL` env vars in other services
   should be redirected to the containerized backend endpoints

## LM Studio indexing noise

LM Studio exposes every file in its model directory as a "model" via the
OpenAI API — including `.bin` files from OpenVINO IR directories if they
are mounted in the same path. These show up in Open WebUI as spurious
models like `amd-rx480..openvino-ir/qwen2.5-7b/openvino_model.bin`.

This is a backend-side issue (LM Studio indexing), not an Open WebUI
config problem. To fix, ensure LM Studio's model directory only contains
GGUF files, or filter models in Open WebUI's admin settings.