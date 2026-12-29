# LM Studio Plugin Bridge — Exposing OpenVino IR Models

Session-specific details from creating a custom LM Studio Desktop plugin to
make OpenVino IR models (`.xml`/`.bin`) visible and usable from the LM Studio
Desktop chat UI. LM Studio only indexes GGUF via LMLink; OpenVino IR models
need a plugin generator that proxies to the OpenAI-compatible server.

## Context

- Host: khazad-dum, LM Studio Desktop 0.4.23-1 (AppImage)
- OpenVINO GenAI server: `intel-gemma4-optimum` container, port 8006
- 3 models preloaded: qwen2.5-3b, qwen2.5-7b, qwen2.5-coder-7b (all INT4 OV)
- lms CLI: commit 07b7252, at `/home/arkantu/.lmstudio/bin/lms`
- Node.js: v24.21.0, npx 11.19.0

## Why LMLink doesn't work

LMLink connects LM Studio nodes and shares GGUF model catalogs. OpenVino IR
models (`.xml` + `.bin` + tokenizer files) are not GGUF and cannot be indexed
by LMLink. LM Studio Desktop also has no native UI for adding external
OpenAI-compatible server endpoints — only GGUF models from local disk or
LMLink-connected nodes appear.

## Plugin creation steps

### 1. Clone the base plugin

```bash
cd ~/workspace/lm-studio-plugins
lms clone sonct/openai-compat-endpoint openvino-genai-bridge
cd openvino-genai-bridge
```

The `sonct/openai-compat-endpoint` plugin uses the OpenAI SDK as a proxy to
an external OpenAI-compatible server. It has a `generator` component that
LM Studio Desktop recognizes as a model provider.

### 2. Customize manifest.json

```json
{
  "owner": "arkantu",
  "name": "openvino-genai-bridge",
  "revision": 1,
  "hasGenerator": true
}
```

### 3. Pre-configure config.ts

Set the default `overrideBaseUrl` to the OpenVINO server. No API key required:

```typescript
export const DEFAULT_CONFIG = {
  overrideBaseUrl: "http://localhost:8006/v1",
  apiKey: "none",
};
```

### 4. Simplify generator.ts

The original plugin had complex routing logic. Simplify to use
`overrideBaseUrl` directly — just pass through model, messages, stream, and
params to the OpenAI SDK client initialized with the override URL.

### 5. Fix tsconfig.json for compilation

If `npx tsc` fails with module resolution errors (ESM vs CJS), patch
`tsconfig.json`:

```json
{
  "compilerOptions": {
    "module": "CommonJS",
    "moduleResolution": "node",
    "target": "ES2020",
    "outDir": "./dist",
    "rootDir": "./src"
  }
}
```

### 6. Build and register

```bash
npm install
npx tsc                    # generates dist/
lms dev                    # registers plugin with running LM Studio Desktop
```

`lms dev` outputs `[Generator] Register with LM Studio` on success. The
plugin appears in LM Studio Desktop under Settings → Plugins (development
plugins section).

### 7. Enable in LM Studio Desktop UI

1. Open LM Studio Desktop
2. Go to Settings → Plugins (or the puzzle icon)
3. Find "openvino-genai-bridge" in development plugins
4. Enable it
5. In the Chat tab, select "Use Custom Model"
6. Enter the model id (e.g. `qwen2.5-3b-instruct-int4-ov`)
7. Override Base URL: `http://localhost:8006/v1`
8. Custom API Key: any value (server doesn't validate)

## Plugin file structure

```
openvino-genai-bridge/
├── manifest.json          # owner, name, revision, hasGenerator
├── package.json           # name: lms-plugin-arkantu-openvino-genai-bridge
├── tsconfig.json          # module: CommonJS, moduleResolution: node
├── src/
│   ├── config.ts          # DEFAULT_CONFIG with overrideBaseUrl
│   ├── generator.ts       # simplified proxy using OpenAI SDK
│   └── index.ts           # plugin entry, registers generator
├── dist/                  # compiled JS output
└── node_modules/
```

## Limitations

- **`lms dev` is temporary**: if the process stops, the plugin disappears from
  LM Studio Desktop. For permanence, either:
  - Package and install the plugin properly via the Hub
  - Run `lms dev` as a systemd service
  - Use a process manager (pm2, supervisor) to keep it alive

- **No model list auto-discovery**: the plugin doesn't automatically list
  available models from the OpenVINO server. The user must know the model id
  and enter it manually in "Use Custom Model". The model id must match what
  the server's `/v1/models` endpoint returns.

- **No streaming SSE translation**: the generator passes through the OpenAI
  SSE stream directly. LM Studio Desktop handles OpenAI SSE format natively,
  so this works, but reasoning/thinking blocks are not supported.

## Pitfalls

1. **`npx tsc` fails with ESM module resolution** — the original
   `tsconfig.json` used `module: ES2020` which Node.js CommonJS plugin loader
   can't resolve. Fix: set `module: CommonJS`, `moduleResolution: node`.

2. **`lms dev` must run while LM Studio Desktop is open** — the plugin
   registers via a local socket; if Desktop isn't running, registration
   silently fails.

3. **Port must be accessible from the plugin process** — since both LM Studio
   Desktop and the OpenVINO container run on the same host, `localhost:8006`
   works. If the container used a different network, the URL would need to be
   the host IP or Docker network gateway.

4. **Container recreation needed after docker-compose changes** —
   `docker compose start` does not propagate environment or volume changes.
   Use `docker compose stop && docker compose rm -f && docker compose create
   && docker compose start` (or `up -d --force-recreate`).

## Files modified on host

- `/home/arkantu/workspace/lm-studio-plugins/openvino-genai-bridge/` — full plugin
- `/home/arkantu/produccion/ia-services-stack/intel-gemma4-optimum/entrypoint.sh` — rewritten without LMLink/LM Studio
- `/home/arkantu/produccion/ia-services-stack/docker-compose.yml` — cleaned of LMLink volumes and ports