# Exposing OpenVino IR models in LM Studio Desktop

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


**LMLink does NOT support OpenVino IR models** — LM Studio only indexes GGUF
files. Models in `.xml`/`.bin` (OpenVino IR) format are invisible to LMLink,
no matter how the container is configured. LM Studio Desktop also has no
native UI for adding external OpenAI-compatible servers — a custom plugin
is required.

### The workaround: LM Studio plugin (generator)

LM Studio supports custom plugins with a `generator` component that proxies
chat requests to any OpenAI-compatible endpoint. Create a plugin based on
`sonct/openai-compat-endpoint` from the LM Studio Hub:

```bash
cd /path/to/lm-studio-plugins
lms clone sonct/openai-compat-endpoint openvino-genai-bridge
```

Customize the plugin:
- Set `manifest.json` owner/name to your own (e.g. `arkantu/openvino-genai-bridge`)
- Pre-configure `config.ts` with the OpenVINO server URL (`http://localhost:8006/v1`)
- Simplify `generator.ts` to use `overrideBaseUrl` directly (no complex routing)
- No API key needed (OpenVINO server doesn't validate keys)
- Build: `npm install && npx tsc` (needs Node 18+)
- If `tsc` fails with module resolution errors, set `tsconfig.json` to
  `"module": "CommonJS"`, `"moduleResolution": "node"`
- Register: `lms dev` from the plugin directory (must run while LM Studio
  Desktop is open; outputs "[Generator] Register with LM Studio" on success)

In LM Studio Desktop, enable the plugin in Settings -> Plugins, then use "Use
Custom Model" with the model id (e.g. `qwen2.5-3b-instruct-int4-ov`) and
override base URL `http://localhost:8006/v1`.

Note: `lms dev` is a temporary process — if stopped, the plugin disappears.
For permanence, package and install the plugin or run `lms dev` as a
systemd service.

See **[lm-studio-plugin-bridge.md](references/lm-studio-plugin-bridge.md)**
for full plugin structure and file-by-file customization details.

### Unified frontend: Open WebUI (recommended)

Instead of a custom proxy or LM Studio plugin, deploy **Open WebUI** as a
single web frontend that aggregates multiple OpenAI-compatible backends
(Intel Arc OpenVINO + AMD RX480 LM Studio) via `OPENAI_API_BASE_URLS`
(semicolon-separated). Each backend gets a `prefix_id` and tags so models
are distinguishable in the UI.

**Critical pitfall:** `ENABLE_PERSISTENT_CONFIG` defaults to `True` — the
SQLite DB silently overrides env vars on restart. Set it to `False` to
force env vars to prevail on every boot, or backends won't load.

See **[open-webui-multi-backend.md](references/open-webui-multi-backend.md)**
for the validated docker-compose service, env var syntax, verification
commands, and migration notes from lm-chat.

The earlier lm-chat proxy approach
([multi-backend-proxy-integration.md](references/multi-backend-proxy-integration.md))
is **deprecated** — Open WebUI is the maintained replacement.

### Removing LMLink from the container

When the OpenVINO server runs standalone (no LM Studio inside the container),
strip all LM Studio / LMLink components:

1. **entrypoint.sh**: Remove `lms link enable/disable`, `lms server start/stop`,
   `LMS_PRELOAD_MODELS` block, and any `lms` commands. Keep only the uvicorn
   server startup + `tail -f /dev/null`.
2. **docker-compose.yml**: Remove port `1237:1234` (LM Studio internal), volume
   `lms_gemma_profile:/root/.lmstudio`, env var `LMS_DEVICE_NAME`, and any bind
   mounts of `/root/.lmstudio/models` or `/root/.cache/lm-studio/models`. Keep
   only `8006:8000`, `/models`, `server.py`, `entrypoint.sh`, `ov_cache`.
3. **Recreate**: `docker compose stop && docker compose rm -f && docker compose create && docker compose start`

LMLink on the host continues to work for other nodes — only the container
node is removed.

