# Delegation with Local LLM Backends

Configuring `delegate_task` to use local llama-server containers (SYCL,
Vulkan, Ollama) as subagent backends. This is the token-saving setup:
main conversation on cloud, subagents on free local GPUs.

## Architecture

```
Main model (cloud or local)       Delegation (local GPU)
└── deepseek via Nous API          └── qwen3.8-35b-a3b via ninfer (V100)
                                    port 8090 (ninfer-serve, Tesla V100)
```

## Configuration

```bash
# Delegation routes to ninfer-serve on the V100 (port 8090)
hermes config set delegation.provider custom
hermes config set delegation.base_url "http://127.0.0.1:8090/v1"
hermes config set delegation.api_key "<ninfer local key>"
hermes config set delegation.model "qwen3.8-35b-a3b"
hermes config set delegation.max_concurrent_children 4
hermes config set delegation.max_iterations 50
hermes config set delegation.context_length 262144
```

### Perfil `localai`: subagente 4B en la RX 480 (`:8081`)

El perfil `localai` delega en un `llama-server` Vulkan local sobre la RX 480 (Qwen3-4B):

```bash
hermes -p localai config set delegation.provider custom
hermes -p localai config set delegation.base_url "http://127.0.0.1:8081/v1"
hermes -p localai config set delegation.model "qwen3-4b-rx480"
hermes -p localai config set delegation.api_key "rx480"
hermes -p localai config set delegation.context_length 65536
hermes -p localai config set delegation.max_concurrent_children 1
hermes -p localai config set model_overrides.custom.qwen3-4b-rx480.context_window 65536
```

El `api_key` puede quedar guardado como `${HERMES_DELEGATION_API_KEY}` (referencia al `.env` del perfil)
aunque pases el literal; comprueba que el valor del `.env` coincide con `--api-key` del servidor
(sin bearer el servidor responde 401) antes de culpar a la configuración. `hermes -p <perfil> config
set` funciona con el gateway del perfil activo (backup previo del `config.yaml`).

## Common Failure Modes

### 1. Connection error after 3 retries

**Symptom**: `delegate_task` returns "API call failed after 3 retries:
Connection error." Subagent transcripts show `status=completed,
api_calls=2, TRUNCATED: hit max_iterations`.

**Cause**: `delegation.base_url` points to a dead port. This happens
after removing LM Studio (port 1235) or changing container ports.
`delegation.base_url` does NOT inherit from `model.base_url` — it must
be set independently.

**Fix**: Verify the local server is alive, then update the URL:
```bash
curl -s http://127.0.0.1:8080/v1/models | head -c 200
hermes config set delegation.base_url "http://127.0.0.1:8080/v1"
```

### 2. Context window too small

**Symptom**: `delegate_task` fails with "Model X has a context window
of 32,768 tokens, which is below the minimum 64,000 required by Hermes
Agent."

**Cause**: llama.cpp caps context at 32768 even when `CTX_SIZE=65536`
is set in the container env (SYCL backend limitation). Hermes enforces
a 64K minimum for subagents too, not just the main model.

**Fix**: Override the context length in config:
```bash
hermes config set delegation.context_length 131072
```

Alternatively, use `model_overrides` (must match exact model name):
```bash
hermes config set model_overrides.custom.ministral-8b-instruct-2410.context_window 131072
```

Note: `hermes config set` warns these are "not recognized config keys"
but saves them anyway. Hermes reads them at runtime.

### 3. Subagent hits max_iterations immediately

**Symptom**: Subagent completes in ~44s with `api_calls=2` and
`TRUNCATED: hit max_iterations — work may be incomplete`.

**Cause**: This was actually the connection error (mode 1 above)
masquerading as an iteration cap. The subagent made 2 API calls (both
failed), consumed 2 of its 50 iterations, and the framework reported
truncation. Fix the connection first.

## Verifying Delegation Works

```bash
# 1. Check the server is running and has the model
curl -s http://127.0.0.1:8090/v1/models

# 2. Check delegation config
hermes config get delegation

# 3. Quick smoke test via delegate_task with a trivial task
#    (use output_schema to get structured result back)

# 4. End-to-end proof from the target profile: main model must call delegate_task
#    and return the RX480 marker (took ~60 s for the 4B on :8081)
hermes -p localai chat -q "Usa delegate_task para pedir a un subagente que responda exactamente: RX480_OK. Luego dime solo lo que responda."
```

Verificar `/v1/models` no basta: requiere un `delegate_task` real para probar que el provider
`custom`, la URL, la clave y el tool-calling del modelo 4B funcionan juntos.

## Proving True Parallelism (engine vs. Hermes concurrency)

`delegation.max_concurrent_children` is only a **Hermes-side cap**. The engine
has its OWN limit (ninfer `--max-concurrency`, llama-server `--parallel`); if
that is lower, surplus subagents queue and you get no real parallelism even with
`max_concurrent_children` bumped.

To prove all N children really ran concurrent, dispatch N parallel leaves each
returning a distinct token, then read the engine log for `req#1..#req#N started`
sharing the same millisecond:
```bash
docker exec ninfer-serve tail -6 /tmp/serve.log   # ninfer engine log lives here
# req#1 started | ...  12:28:42.640
# req#2 started | ...  12:28:42.640   <- same tick = truly concurrent
# req#4 started | ...  12:28:42.640
# req#3 started | ...  12:28:42.646
```
If `running 1 (prefill 1) | waiting N-1` persists instead, the engine cap is
still throttling (ninfer default `--max-concurrency 2`). Raise it to match:
- ninfer: set `max-concurrency` under `[*]` in `ninfer-router.ini`, restart the
  router (no sudo): `./ninfer-router.sh stop && ./ninfer-router.sh`; confirm the
  change via `/v1/models` or the engine log.
- ninfer log timestamps are engine-local time, not host CET — a 13:27 host
dispatch shows as 12:27 in `/tmp/serve.log`; don't let the 1h offset mislead
correlation.

## Model Selection for Delegation

The delegation model needs tool-calling support. Known good models
on llama-sycl (Intel Arc SYCL):

| Model | Tool Calling | tok/s | Good for delegation? |
|-------|-------------|-------|---------------------|
| ministral-8b-instruct-2410 | YES | 7.9 | Yes — best local option |
| qwen2.5-7b-instruct | YES | ~9 | Yes |
| qwen2.5-3b-instruct | YES | 16-17 | Yes — faster, less capable |
| hermes-3-llama-3.2-3b | YES | 16-17 | Yes — needs 500 max_tokens |
| qwen3-4b-instruct-2507 Q4_K_M (llama.cpp Vulkan, RX 480 :8081, ctx 65536) | YES | ~47-53 | Yes — subagente rápido del perfil `localai`; 5.1/8.2 GB VRAM |

See `references/tool-calling-and-sycl.md` for the full test script.

## Current Setup

- **Main model**: deepseek via Nous API (cloud account)
- **Delegation**: qwen3.8-35b-a3b via ninfer-serve (V100, port 8090)
- **max_concurrent_children**: 4 — and the engine `--max-concurrency` is also 4;
they must EACH be 4 or the engine silently queues the surplus
- **context_length override**: 262144 (ninfer advertises 65536 in `/v1/models`;
Hermes reads its own config value)
- Cold load after idle ~67s (20.5 GiB weights); first request pays it. Observed
parallel 4-leaf batch finished in under ~90s wall.
- The Intel Arc iGPU (OVMS :8006, Qwen3-30B-A3B int4, ~20 tok/s) is a slower
fallback delegation backend.
- **Perfil `localai`**: main `qwen4-35b-a3b` en la V100 (`:8090`); delegación
  `qwen3-4b-rx480` en la RX 480 (`:8081`, llama.cpp Vulkan, ctx 65536, 1 hijo).
  Comprobado con un `delegate_task` real que devolvió `RX480_OK` en ~59 s.
  El `rx480-llama.service` se arranca en boot tras `rx480-amdgpu.service`
  (ver `rx480-polaris-ops`). Los puertos antiguos de LM Studio (1235/1234)
  siguen muertos; la RX 480 ya no está retirada.