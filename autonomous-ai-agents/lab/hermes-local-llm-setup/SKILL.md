---
name: hermes-local-llm-setup
description: "Use when tuning Hermes profiles for local inference."
version: 1.3.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [hermes, local-llm, lm-studio, ollama, ollama-cloud, llama-cpp, gpu, parallel, token-optimization, sycl, ipex, docker, antigravity, delegation]
    related_skills: [hermes-agent, llama-cpp]
---

# Hermes Agent with Local LLM Backends

Configure Hermes Agent to use local LLM inference servers (LM Studio, Ollama, llama-server) instead of cloud APIs. Supports multiple instances on different ports for parallel GPU utilization, with per-instance model aliases and delegation routing.

Also covers configuring custom GPU backends (Intel SYCL/IPEX) in Dockerized LM Studio (llmster daemon), including the wrapper-and-patch technique for making unsupported backends work reliably.

Also covers using Google Antigravity's OAuth quota (Google AI Pro/Ultra plan) as a backend — via a **native plugin** (preferred, in-process, no proxy) or the antigravity-oauth-proxy (fallback, standalone HTTP proxy). Both expose Antigravity's internal CloudCode endpoint to Hermes.

## When to Use

- User wants to run Hermes Agent with local models instead of cloud APIs
- User has multiple GPUs and wants to parallelize: main model on one GPU, delegation/subagents on another
- User wants to save tokens by using local models for all Hermes operations
- User has LM Studio, Ollama, or llama-server instances running locally
- User needs to configure a custom GPU backend (SYCL, IPEX) in Dockerized LM Studio
- User wants to use their Google Antigravity (Google AI Pro/Ultra) quota as an LLM backend in Hermes

## Prerequisites

- A running OpenAI-compatible local LLM server (LM Studio, Ollama, llama-server)
- The server must expose `/v1/chat/completions` and `/v1/models` endpoints
- Hermes Agent installed and working (`hermes doctor` passes)

## Critical: Context Length

Hermes Agent enforces a minimum context window of **64,000 tokens** (65536). If your local server reports a smaller context, Hermes will refuse to start:

```
Failed to initialize agent: Model X has a context window of 8,192 tokens,
which is below the minimum 64,000 required by Hermes Agent.
```

**Two things must happen independently:**

1. Tell Hermes to assume 64K (so it doesn't refuse to start):
```bash
hermes config set model.context_length 65536
```

2. Actually configure the server to load the model with 64K context. If the server loads with `--ctx-size 8192`, it will **reject** any request exceeding 8192 tokens — no config.yaml setting can fix this. You MUST increase context in the server itself:
   - **LM Studio GUI**: Model load settings → Context Length → 65536
   - **LM Studio CLI (lms)**: `lms load --gpu max -c 65536 -y <model>`
   - **llama-server direct**: pass `--ctx-size 65536`

If the GPU can't handle 64K (iGPU sharing system RAM, < 8GB VRAM), use a cloud model instead — the Hermes system prompt alone is ~22K tokens.

**SYCL/IPEX specific**: On Intel Arc iGPU with SYCL backend, large context windows may cause SIGSEGV during prefill of large prompts even when the model loads fine. This is a known bug in the IPEX/SYCL llama.cpp backend. See `references/lm-studio-sycl-docker-llmster.md` for details and workarounds.

## Single Instance Setup

For one local LLM server:

```bash
hermes config set model.provider custom
hermes config set model.base_url "http://127.0.0.1:1234/v1"
hermes config set model.api_key "lm-studio"    # LM Studio ignores this; use any string
hermes config set model.default "hermes-3-llama-3.2-3b"
hermes config set model.context_length 65536
```

For Ollama:
```bash
hermes config set model.base_url "http://127.0.0.1:11434/v1"
hermes config set model.api_key "ollama"
```

## Named provider + alias for an aggregated OpenAI front door

When the endpoint is a router/front door (e.g. NeuralSplice nginx+engine-door on `:18092`, or any
aggregator exposing several backend models plus a synthetic `auto` id), register it as a **named
provider** and give the synthetic id an alias; do not point `model.base_url` at it ad hoc. Works in
the default profile and in any other with the `-p <profile>` flag:

```bash
hermes -p localai config set providers.neuralsplice.api http://127.0.0.1:18092/v1
hermes -p localai config set providers.neuralsplice.api_key dummy   # router does not check auth
hermes -p localai config set providers.neuralsplice.models '["auto"]'
hermes -p localai config set providers.neuralsplice.discover_models false
hermes -p localai config set model.aliases.auto.provider neuralsplice
hermes -p localai config set model.aliases.auto.base_url http://127.0.0.1:18092/v1
hermes -p localai config set model.aliases.auto.model auto
hermes -p localai config set model.aliases.auto.context_length 65536
hermes -p localai config set model.aliases.auto.api_key dummy
```

- `hermes config set` accepts dotted paths and JSON values and **rewrites `api_key` to an env ref**
  (`${HERMES_PROVIDER_<NAME>_...}` in that profile's `.env`); that is normal, check with
  `hermes -p <profile> config get model.aliases.auto`.
- Verify end to end, not just `/v1/models`: `timeout 180 hermes -p localai -m auto -z "Responde solo: OK"`
  and a tool-call turn (`"Ejecuta date +%Y y dime solo el año"`) — a router may return 200 on chat but
  break streaming or tool_calls. A `POST /api/show` 404 in the hermes log is the ollama-probe, harmless.
- `-m auto` runs one-shot with that alias even if `model.default` stays on another provider; the
  agent's own prompts (system + tools, ~7k tokens) usually route to the biggest backend, so the
  router's small-task heuristics rarely trigger under Hermes.

## Multi-Instance Setup (Parallel GPUs)

> Detalle completo en `references/multi-instance-setup-parallel-gpus.md` (movido 2026-12-18, aligerado).
>
> When the user has two or more LLM servers on different ports (e.g., one per GPU), configure:

## Token Optimization for Local Models

> Detalle completo en `references/token-optimization-for-local-models.md` (movido 2026-12-18, aligerado).
>
> Local models are free per-token but slow. Optimize to reduce wasted compute:

## Local vision and OCR routing

1. Inventory live capabilities first: check chat `/v1/models` and, as applicable, OVMS `/v1/config` or the accelerator service's OpenAPI routes. Treat a classifier, embeddings, OCR and image-capable chat as distinct capabilities. Prove a vision route with a real `image_url` data URL containing a synthetic image whose expected text is not in the prompt; model metadata alone is not enough.
2. If the existing local chat model handles pixels, reuse it before provisioning a second vision model. To make file-path analysis available in the profile, wire the verified local endpoint explicitly rather than leaving vision on automatic provider selection:
   ```bash
   hermes -p "$profile" config set auxiliary.vision.provider custom
   hermes -p "$profile" config set auxiliary.vision.base_url "$vision_base_url"
   hermes -p "$profile" config set auxiliary.vision.model "$vision_model"
   hermes -p "$profile" tools enable vision
   ```
   Check the target platform's toolsets; this command enables the CLI toolset by default. In a fresh session ask `vision_analyze` to transcribe the fixture; verify the tool result and, when routed as auxiliary vision, `auxiliary.by_task.vision` in the usage file. Use synthetic fixtures for route verification, not clinical or private images.
3. Add specialized OCR separately only after a live end-to-end transcription test. Do not route documents to an embeddings endpoint, use a classifier as a describer, or change a shared inference service just to make an unavailable route appear configured. See `ovms-ocr-orquestador` for the DB + PARSeq pipeline.

## Auxiliary calls on a slow/heavy local main model

With `auxiliary.compression.provider: auto` (and no `auxiliary.title_generation` entry) title generation and compression silently use the main model. If the main model is a large MoE with host experts or has reasoning on by default, this shows up as: `title_generation` failing with HTTP 400 `response_format_not_supported` on every turn, and a compression request running for minutes, emitting thousands of reasoning tokens and saturating every CPU core while holding the engine's only slot (check `journalctl --user -u <engine>` where the request has `thinking template default` and a huge `max output`). Fix: route `auxiliary.title_generation` to a lightweight endpoint that honours `response_format` (for llama.cpp, `provider: custom` + `base_url` + `model`, `api_key` from the profile's `.env`), and set `auxiliary.compression.reasoning_effort: none` (or route compression to a separate strong local model — a 3-4B summarizer is unreliable for long contexts). Verify with a real title/compression request rather than assuming the config was read; config changes take effect on the next request for per-task auxiliary blocks, while main-model/gateway settings need a gateway restart.

## Discovering Available Models

LM Studio exposes two endpoints:

```bash
# All available models (may not be loaded in VRAM)
curl -s http://127.0.0.1:1234/v1/models

# Models currently loaded in VRAM (LM Studio specific API)
curl -s http://127.0.0.1:1234/api/v0/models
# Filter for state == "loaded"
```

The `/v1/models` endpoint lists all models LM Studio knows about. The `/api/v0/models` endpoint (LM Studio specific) shows load state — useful to confirm which model is actually in VRAM.

## Verifying the Setup

```bash
# Health check
hermes doctor

# Quick test — needs >30s timeout on small models
hermes chat -q "Responde solo: OK"
# Expected: "OK" response, session created

# Check config
hermes config check
```

Local models are slower than cloud APIs. A 3B model on GPU typically takes 30-60s for a simple response. Use `timeout=120` or higher when testing.

## Tool Calling Support

> Detalle completo en `references/tool-calling-support.md` (movido 2026-12-18, aligerado).
>
> Hermes requires OpenAI-format `tool_calls` in the response. Many small models generate text or XML instead. Test before configuring — see `references/tool-calling-and-sycl.md` for …

## Delegation Model Selection (Deep Dive)

> Detalle completo en `references/delegation-model-selection-deep-dive.md` (movido 2026-12-18, aligerado).
>
> Choosing the right local model for `delegate_task` subagents requires meeting three

### Wiring subagent delegation into another profile (e.g. `zotero`)

A Hermes profile only delegates if THREE things line up; editing just the `delegation:`
block is not enough:

1. `delegation` must be in BOTH the top-level `toolsets:` list AND `platform_toolsets.cli:`
   (the per-platform list is what the CLI/web chat actually grants). Without it the
   `delegate_task` tool is absent even though the block is configured.
2. `delegation:` block: `model`, `provider: custom`, `base_url`, `api_key`,
   `max_concurrent_children` = number of server slots (4 for the RX480 `--parallel 4`
   server), `context_length` <= server ctx, `compression_threshold_tokens` small
   (20000) so subagents don't blow their budget.
3. `api_key: ${HERMES_DELEGATION_API_KEY}` is resolved from **that profile's** `.env`
   (`~/.hermes/profiles/<name>/.env`, 600). Profiles do NOT inherit each other's env:
   copy the line from `localai/.env` (the RX480 key) into the target profile's `.env`.
   Verify with a curl using that env var against `/v1/models` (expect the alias, e.g.
   `qwen3-4b-rx480`).

Prefer the RX480 server (`:8081`, 4 slots) for a profile's delegation when its main chat
model already runs on the V100 — it keeps subagents from contending with the chat model
and gives the highest aggregate throughput (80-83 tok/s at n=4).

To spread work across TWO GPUs, point different profiles at different delegation backends:
e.g. `localai` → RX480 (`:8081`, `qwen3-4b-rx480`) and `zotero` → OVMS Intel Arc
(`:8006`, `Qwen3B-4B-int4-ov`). For a named provider instead of `provider: custom`, the
profile needs its own `providers:` entry (`arc-ovms: {api, api_key, models, discover_models: false}`)
and the delegation block uses `provider: arc-ovms`, `base_url`, `api_key`.

**Pitfall — OVMS/small-context backends fail the 64K delegation floor.** Hermes refuses a
subagent whose model window is < 64,000 tokens (`delegate_task returned error: Model ...
has a context window of 40,960 tokens, which is below the minimum 64,000`). Setting
`delegation.context_length` does NOT lift it — the gate reads `context_compressor.context_length`
from model metadata. Fix that works without touching the server: add an explicit
`model_overrides` entry under BOTH `custom` and the provider name (e.g. `arc-ovms`) with
`context_window: 65536`, plus a small `delegation.compression_threshold_tokens: 20000` so
prompts stay below the server's real window (40,960 for `Qwen3B-4B-int4-ov`). Verify end to
end with `hermes -p <profile> -z "Crea un todo_list y usa delegate_task para que un subagente responda OK"`
and grep `model=.*provider=custom platform=subagent` in `profiles/<profile>/logs/agent.log`;
the child model, not the parent, must appear. Deleting/duplicating toolsets in the profile
config makes delegation silently absent — check `delegate_task` actually appears in the
session's tools first.

## Ollama Cloud Setup

> Detalle completo en `references/ollama-cloud-setup.md` (movido 2026-12-18, aligerado).
>
> Ollama Cloud (https://ollama.com/v1) provides hosted inference for models like

## Antigravity Backend Setup

Two approaches, ordered by preference:

1. **Native plugin** (recommended) — in-process `oauth_external` provider, no proxy, no injected system prompt, auto-refresh token. See `references/antigravity-native-plugin.md` for full install.
2. **OAuth proxy** (fallback) — standalone HTTP proxy (npm), useful if you need an OpenAI-compatible endpoint for multiple tools. See `references/antigravity-oauth-proxy.md`.

Quick alias setup (same for both approaches):
```bash
hermes config set model.aliases.antigravity       "google-antigravity/gemini-3.5-flash-low"
hermes config set model.aliases.antigravity-pro   "google-antigravity/gemini-3.1-pro-high"
hermes config set model.aliases.antigravity-sonnet "google-antigravity/claude-sonnet-4-6-thinking"
hermes config set model.aliases.antigravity-opus   "google-antigravity/claude-opus-4-6-thinking"
```

## Pitfalls

> Detalle completo en `references/pitfalls.md` (movido 2026-12-18, aligerado).
>
> 1. **Context length config vs reality** — Setting `model.context_length: 65536` in config.yaml tells Hermes to assume 64K, but if the server loaded the model with `--ctx-size 8192`…

## LM Studio Plugin Troubleshooting (OmniMind and similar)

> Detalle completo en `references/lm-studio-plugin-troubleshooting-omnimind-and-similar.md` (movido 2026-12-18, aligerado).
>
> LM Studio plugins (Extensions) live in `~/.lmstudio/extensions/plugins/<author>/<name>/`.

## LM Studio MCP Servers (mcp.json)

LM Studio connects to MCP servers via `~/.lmstudio/mcp.json` (a `mcpServers` map;
empty `{}` = no MCP configured). The desktop app (0.4.x) syncs edits to this file
LIVE — no restart needed. Verify pickup with
`python3 -m json.tool ~/.lmstudio/.internal/last-synced-mcp-state.json` (it mirrors
the file once the app has read it).

Both transports work via a bare `{"url": ...}` entry (LM Studio auto-detects):

```json
{ "mcpServers": {
  "searxng":      { "url": "http://127.0.0.1:8092/sse" },
  "zotero":       { "url": "http://127.0.0.1:8765/mcp" }
} }
```

Probe each endpoint BEFORE writing the entry, one curl per transport:
- SSE: `curl -o /dev/null -w '%{http_code}' http://host:PORT/sse` → 200 = SSE.
- Streamable-http: `GET /mcp` returns 400/406 (normal); confirm with a POST
  initialize JSON-RPC (Content-Type: application/json, Accept:
  'application/json, text/event-stream'). A 200 with an `event: message` data
  line = working streamable-http.
- Add only ONE entry per server; a container exposing the same server on both
  SSE and streamable ports (e.g. zotero-mcp :8765 streamable, :8766 SSE) is a
  duplicate — configure the streamable one and leave the other unconfigured.

Do not verify MCP connection from server logs: `~/.lmstudio/server-logs/*` do
not log MCP client connections (grep for 'mcp' returns 0 hits even when servers
are connected). The last-synced file + per-endpoint curls are the evidence.

## References

- **[references/lm-studio-multi-gpu.md](references/lm-studio-multi-gpu.md)** — Detailed setup for multi-GPU LM Studio with Intel Arc + AMD, including port discovery and model loading
- **[references/model-picker-menu-edit.md](references/model-picker-menu-edit.md)** — Pruning the `/model` menu and changing the default provider: what generates each row, ruamel config surgery that keeps formatting, cloud-default switchover, verifying the default actually answers
- **[scripts/picker-rows.py](scripts/picker-rows.py)** — Self-bootstrapping dump of the exact `/model` picker rows (slug, user-defined, model count, base URL)
- **[scripts/prefill-ttft-probe.py](scripts/prefill-ttft-probe.py)** — Cold-vs-warm TTFT probe for any OpenAI-compatible server: proves whether prefix caching is working and how many tok/s prefill actually costs
- **[references/lm-studio-sycl-backend.md](references/lm-studio-sycl-backend.md)** — Desktop LM Studio: integrating a SYCL-compiled llama.cpp backend (wrapper-in-Vulkan approach)
- **[references/lm-studio-garbage-output-diagnosis.md](references/lm-studio-garbage-output-diagnosis.md)** — Diagnosing corrupted/degenerate model output (`??????`): the server-log greps that locate the real cause, the GPU device-lost signature, the conversation JSON location/schema, and the GTT-spill offload check
- **[references/lm-studio-sycl-docker-llmster.md](references/lm-studio-sycl-docker-llmster.md)** — Dockerized LM Studio (llmster daemon): making IPEX/SYCL backend work with 4 separate patches (manifest, symlinks, LD_LIBRARY_PATH, flash-attn wrapper)
- **[references/tool-calling-and-sycl.md](references/tool-calling-and-sycl.md)** — Tool calling test script, results table, and SYCL diagnostic/fix procedures
- **[references/llama-sycl-docker-standalone.md](references/llama-sycl-docker-standalone.md)** — Standalone llama.cpp SYCL Docker container (no llmster): Dockerfile, entrypoint, docker-compose, and benchmark script pattern for testing multiple models on Intel Arc
- **[references/llama-vulkan-docker-amd.md](references/llama-vulkan-docker-amd.md)** — Standalone llama.cpp Vulkan Docker container for AMD RX 480 eGPU: docker-compose, entrypoint, GPU isolation, VBIOS power-cycle fix
- **[references/delegation-local-llm.md](references/delegation-local-llm.md)** — Configuring `delegate_task` to use local llama-server containers as subagent backends: context_length override, port mapping, troubleshooting connection errors
- **[references/antigravity-native-plugin.md](references/antigravity-native-plugin.md)** — **(Preferred)** Native google-antigravity plugin install: patch application with drift handling, credential extraction from Antigravity CLI, auto-refresh token, re-apply after `hermes update`
- **[references/antigravity-oauth-proxy.md](references/antigravity-oauth-proxy.md)** — **(Fallback)** Antigravity OAuth proxy setup: install, credential conversion, Hermes user-defined provider config, model list, quota limitations, and systemd persistence
- **[references/lms-amd-eaddrinuse-pidlock.md](references/lms-amd-eaddrinuse-pidlock.md)** — Debugging the EADDRINUSE → PID lock loss chain that kills llmster's HTTP server when `lms server start` is called in the entrypoint. Includes the diagnostic path (docker inspect health, ss inside container, llmster.log analysis) and the fix
- **[references/enforcing-tool-discipline-hook.md](references/enforcing-tool-discipline-hook.md)** — Making a workflow step (plan with `todo_list` before `delegate_task`) mandatory on a local model via a `pre_tool_call` plugin hook that blocks hard: plugin dir/manifest, callback, enable+verify, fail-open vs fail-closed, per-session state