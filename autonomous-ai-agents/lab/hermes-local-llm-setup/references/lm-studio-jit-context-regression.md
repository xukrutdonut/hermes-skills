# LM Studio JIT context regression (exceed_context_size_error)

Session: 2026-10-02 — `ia-gpu-amd-rx480` (LM Studio in Docker, Vulkan, RX480),
consumed by OpenWebUI.

## Symptom

Every long conversation in OpenWebUI failed with:

```
400 Engine protocol predict request returned 400:
{"error":{"code":400,
 "message":"request (8744 tokens) exceeds the available context size (8192 tokens), try increasing it",
 "type":"exceed_context_size_error","n_prompt_tokens":8744,"n_ctx":8192}}
```

The entrypoint already ran `lms load qwen3-1.7b-instruct --gpu max -c 32768`.
And it *half* worked: right after a clean boot the model really was loaded at
32768. So the report "we already fixed this and it regressed after restart"
was accurate but the cause was not a missing `-c` flag.

## Root cause: two independent context paths

LM Studio has **two** code paths that decide the context length, and they read
**different** settings:

| Path | Trigger | Context source |
|------|---------|----------------|
| Explicit `lms load -c N` | entrypoint startup | the `-c` flag (respects 32768) |
| **JIT auto-load** | any request when no model is loaded | `defaultContextLength` in `~/.lmstudio/settings.json` |

`http-server-config.json` had `"justInTimeModelLoading": true`. So after the
model hit its TTL (`jitModelTTL`, 3600s) or was unloaded when another model was
requested, the next API call made LM Studio auto-load the model **by itself** —
and that path ignored `-c 32768` entirely, using `settings.json` instead, which
held:

```json
"defaultContextLength": { "type": "custom", "value": 4096 }
```

The llama-server wrapper in the entrypoint normalizes `--ctx-size` to a minimum
of 8192, so the chain was:

```
4096 (settings.json)  ->  8192 (wrapper floor)  ->  --ctx-size 8192
```

Hence "8192 tokens" in the error, not 4096 and not 32768. The server log tells
the whole story if you read it as a timeline:

```
05:09:51  n_ctx_slot = 32768   <- entrypoint's explicit lms load
05:13:06  n_ctx_slot = 4096    <- JIT reload of another model
05:23:27  --ctx-size 8192      <- JIT reload of qwen3-1.7b via settings.json
```

`lms ps` only shows the *current* load, and it also re-lists with the JIT value,
so it can show 32768 and 8192 within minutes of each other. Do not trust a
single `lms ps` reading as proof of a stable config.

## Fix: set defaultContextLength, idempotently, in the entrypoint

Write `defaultContextLength` before the llmster daemon starts. llmster reads
`settings.json` live, so an already-running server picks up the change without a
restart — which is what makes a live fix possible. Patch into the entrypoint so
it survives recreates/reboots:

```bash
SETTINGS_JSON=/root/.lmstudio/settings.json
NODE_BIN=/root/.lmstudio/.internal/utils/node
export SETTINGS_JSON
if [ -f "$SETTINGS_JSON" ] && [ -x "$NODE_BIN" ]; then
    "$NODE_BIN" -e '
        const fs = require("fs");
        const p = process.env.SETTINGS_JSON;
        const j = JSON.parse(fs.readFileSync(p, "utf8"));
        const cur = j.defaultContextLength && j.defaultContextLength.value;
        if (cur !== 32768) {
            j.defaultContextLength = { type: "custom", value: 32768 };
            fs.writeFileSync(p, JSON.stringify(j, null, 2));
            console.log("  defaultContextLength: " + cur + " -> 32768 (actualizado)");
        } else {
            console.log("  defaultContextLength ya era 32768 (sin cambios)");
        }
    '
fi
```

Notes that matter:

- `node` is **not** on PATH in the container. The only reliable interpreter is
  LM Studio's own bundled one: `/root/.lmstudio/.internal/utils/node`. There is
  no `python3` or `jq` in the image either.
- Pass the path via an exported env var (`env -e SETTINGS_JSON=...` or `export`).
  Do not inline the path into the JS — quoting through `sh -c` and `docker exec`
  is where this breaks.
- Keep it idempotent and print which branch ran. That output is what lets you
  prove the fix took effect on a clean boot, because the volume usually already
  holds the corrected value after a live fix.
- The node in `settings.json` is the right lever, NOT
  `justInTimeModelLoading: false`. Leaving JIT on is fine once the default is
  correct, and the default applies to *every* model loaded by JIT, not just the
  one the entrypoint loads explicitly.

## Verification that actually proves it

A live fix is not proof of persistence. The test that proves the entrypoint
works is a **clean boot from the broken state**:

1. Reset the lever to the broken value inside the container:
   ```bash
   docker exec -e SETTINGS_JSON=/root/.lmstudio/settings.json ia-gpu-amd-rx480 \
     /root/.lmstudio/.internal/utils/node -e '...value=4096...'
   ```
2. `docker compose up -d --force-recreate <service>`.
3. Confirm the boot log shows the correcting branch:
   `defaultContextLength: 4096 -> 32768 (actualizado)`.
4. Confirm the *real* llama-server process, not just `lms ps`:
   `docker exec <c> grep -o -- "--ctx-size [0-9]*" /tmp/llama-server-wrapper.log | tail -1`
   -> `--ctx-size 32768`.
5. Replay boundary cases over HTTP.

If step 3 prints "ya era 32768 (sin cambios)", you have **not** tested the fix —
the volume was already correct. That is the trap: a passing recreate proves
nothing unless you first break the lever.

## Boundary test results (qwen3-1.7b-instruct, ctx 32768)

| Prompt | Result | Correct? |
|--------|--------|----------|
| 8744 tokens (the original failure) | HTTP 200 | yes |
| ~15000 tokens | HTTP 200 | yes |
| ~31000 tokens | HTTP 200 | yes |
| 36009 tokens | HTTP 400 `exceeds ... (32768)` | yes — genuinely over |

A 400 at the new limit is a *pass*, not a regression. Sanity-check
`n_prompt_tokens` in the error body: if it is larger than the reported `n_ctx`,
the limit is working as intended.

## Per-model ceilings still apply

Raising `defaultContextLength` does not raise a model above its own training
context. In the same container:

- `qwen3-1.7b-instruct` — `max_context_length` 40960, so 32768 is reachable.
- `OLMoE-1B-7B-Instruct` — `max_context_length` 4096. llama.cpp caps it with
  `the slot context (8192) exceeds the training context of the model (4096) - capping`
  and loads at 4096 no matter what you ask for.
- `qwen3-0.6b-instruct` — 32768 max.

Check `/api/v0/models` for each model's `max_context_length` before assuming a
new default will take effect. This is a model property, not a config bug.

## Diagnostic one-liners worth keeping

```bash
# Real context the backend process is running with (ground truth)
docker exec <c> grep -o -- "--ctx-size [0-9]*" /tmp/llama-server-wrapper.log | tail -1

# Loaded-state view including max vs loaded context per model
docker exec <c> curl -s http://localhost:1234/api/v0/models

# Timeline of every (re)load, to catch JIT reloads degrading the context
docker exec <c> grep -nE "load_model|n_ctx_slot|initializing|capping" \
  /root/.lmstudio/server-logs/$(date +%Y-%m)/*.log

# Is JIT even on?
sudo cat /var/lib/docker/volumes/<vol>/_data/.internal/http-server-config.json
```

The JIT reloads are invisible in `docker logs` — they only appear in LM Studio's
own server log and in the wrapper log.
