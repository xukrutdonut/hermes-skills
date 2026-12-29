# 2c. `contextWindow` and the compaction knobs move together

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


`contextWindow` in `models.json`, the server's `--ctx-size`/`-c`, and
`compaction.reserveTokens`/`keepRecentTokens` in `settings.json` are one number
split three ways, and any mismatch degrades quietly instead of erroring:

- `contextWindow` **larger** than the server's real window ⇒ pi sends requests the
  server cannot prefill and the model looks broken mid-turn. Set it to the server's
  actual `--ctx-size`; when you change one, change the other in the same commit (a
  reference `server/<unit>.service` in the repo is the place to keep it).
- `contextWindow` **smaller** than the server window is legitimate — and required when
  the hardware has a prompt ceiling below the context limit (a GPU that drops off the
  bus past ~7.5k tokens of prefill). Declare the reason (`server.reason` in the spec)
  and scale compaction so `contextWindow − reserveTokens` stays under the cliff; then
  make `verify` assert only `contextWindow <= n_ctx`, never equality — an equality check
  turns correct configs into FAILs and tempts you to raise the window past the cliff.
  Watch for a router (`--models-preset`): the real per-model `n_ctx` lives in
  `models.ini`, `/props` reports none, and the unit has no `--ctx-size` at all, so
  the only honest window is the one for the preset that is loaded — compare the
  default model's `contextWindow` against that, never against the largest window
  declared in the profile.
- Compaction defaults (16384 reserve / 20000 keep) are **larger than an 8k
  window**, so compaction never triggers and the request overflows instead.
  Scale them with the window — but see the next bullet, because the obvious
  scaling is still broken.
- **`CONTEXT_SAFETY_TOKENS` (4096) is taken out of every request.**
  `clampMaxTokensToContext()` computes
  `max_tokens = min(maxTokens, max(1, contextWindow − estimateContextTokens(ctx) − 4096))`.
  A window of 8192 therefore has ~4096 usable tokens, and once the conversation
  reaches that point pi sends **`max_completion_tokens: 1`**: the model answers
  with one empty token, `stopReason: "length"`, and the UI shows *"response was
  truncated before completion"* forever after (each `continua` adds ~7 tokens and
  returns nothing). It looks like a server/hardware fault and is purely arithmetic.
- **The chars/4 estimator undercounts the server's real tokenizer by ~18%** (Qwen
  on llama.cpp): a session the server counts at 65.5k tokens was estimated by pi
  (`estimateProjectedContextTokens`, used by `shouldCompact`) at 55.3k. The
  threshold trigger `contextWindow − reserveTokens` then never fires even though
  the server is at its hard limit, and the session dies with `out=1,
  stopReason="length"` (max_completion_tokens clamped to 1 by CONTEXT_SAFETY_TOKENS)
  followed by `400 prompt is too long` — no `compaction_start` ever in the
  session jsonl. Budget the trigger *below* the real server window with headroom:
  on a 65536 window with a ~32k prompt floor (heavy package dir), `reserveTokens
  8192` (trigger 57344) left the session overflowing; `reserveTokens 16384`
  (trigger 49152) compacts with margin. Reproduce before/after by running
  `buildSessionProjection` + `estimateProjectedContextTokens` from the package's
  own `dist/` against the failing session jsonl and comparing against
  `contextWindow − reserveTokens`.
- Budget with the reserve: guaranteed output at the compaction threshold is
  `reserveTokens − 4096`, and usable context is `contextWindow − 4096`. So assert in
  `verify` (all three are real failures, not style): `reserveTokens >= contextWindow`
  (never compacts), `reserveTokens + maxTokens >= contextWindow` (no room), and
  **`reserveTokens < 4096 + maxTokens`** (goes mute at the threshold).
  Equality is the tightest valid setting. The compaction trigger is
  `contextWindow − reserveTokens`, which is a *different* number from the reserve:
  for a 12288 window, `reserveTokens 6144`, `keepRecentTokens 2048`, `maxTokens 2048`
  compacts at 6144 with 2048 of output always available; the same 6144/2048 on a
  16384 window compacts at 10240. 8192/2048/2048 fails the third rule on 12288.

Budget what the floor leaves: 8192 − ~1.4k floor − 2048 reserve ≈ 4.6k of real
conversation. Below ~4k of usable room, trim another package before lowering
`maxTokens` — a 4B writing code needs the output room more than the history.

### A `write` that "hit the output token limit" is the model's maxTokens, not the tool

Symptom: the UI shows `Tool call "write" was not executed: the response hit the
output token limit, so its arguments may be truncated` and `argumentsError:
Unterminated string in JSON...`. Root cause is purely arithmetic: when the model
writes a large file it emits the whole `content` in ONE tool-call completion, and
if that exceeds the model's `maxTokens` the turn ends with `stopReason:"length"`;
pi then deliberately rejects **every** tool call in that turn
(`failToolCallsFromTruncatedMessage` — the guard exists precisely so a truncated
write cannot scribble a half file), so the file is never created. It is not a
server fault and the `write` tool has no size cap of its own. Diagnose by reading
`usage.output` on the failing assistant row in the session `.jsonl`: it equals the
model's `maxTokens` exactly (e.g. 4096). Fix = raise `maxTokens` on that model in
`models.json` (schema default is 16384, no ceiling) to comfortably cover one
large file's worth of tokens — a 4B writing a 10 KB script got cut at 4096 and
fit with 16384. The clamp `min(maxTokens, ctx − est − 4096)` only binds on small
contexts; a 786432-window model is unaffected. Remember the change only applies to
NEW pi sessions — a live bridge keeps the old cap until restarted.

### pi shows "contexto a 4k" / context at 4096: pi never sends ctx, the serve lazy-loads models at default 4096

pi's openai-completions provider sends ONLY `max_tokens` (clamped from
`model.contextWindow`) in the chat body — it has NO ctx param (verified in the
bundle: `max_tokens: options?.maxTokens??model.maxTokens`). rustingstrata/Strata
allocates the KV cache at load time from `n_ctx`; a fresh chat request for a model
that isn't resident triggers a lazy load with the serve's DEFAULT ctx (4096) and
pi then errors "contexto a 4k" (its clamped max_tokens exceeds the 4k KV). Symptom
in `docker logs rs-serve`: `settings: ctx 4096 (default)` on load. The serve DOES
honor pxper-request ctx via `POST /api/load` body
`{"model":"<subdir>/<file>.gguf","options":{"ctx":N,"mtp":0}}` — that is the
canonical workflow ("`/api/load` alterna"), because only ONE model fits the 32 GB
V100 at a time and pi can't set ctx itself. So preload the model you want active at
its trained ctx: Flash-Next → `ctx 32768`; Qwen3.8-35B-A3B-Distill → `ctx 262144`
(n_ctx_train, sweet spot 256k f16). After `POST /api/load`, `/v1/models` shows the
resident model with `meta.n_ctx` set (the others stay `n_ctx=None`). Switching pi to
the OTHER model means running its `/api/load` first, or it drops to 4k again. Never
bake `--ctx` globally (see rustingstrata-v100-ops pitfalls: it hangs on lower-ceiling
models).

### A model in pi's models.json that "won't load" is usually not in the serve's /models mount

If a model id is present in `~/.pi/agent/models.json` under a rustingstrata provider
but `/v1/models` never lists it and every request 404s, check what the serve can
actually see: `docker inspect rs-serve --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'`
then `docker exec rs-serve ls -R /models`. On this homelab the container mounts
`/home/arkantu/modelos-local` as `/models`, NOT `/mnt/data/modelos/gguf` where most
GGUFs (Flash-Next ~84 GB shards, Inkling, etc.) physically live — so those models
are invisible and unloadable no matter what pi's models.json says. Bring a model
into scope with a symlink into the mounted dir
(`ln -s /mnt/data/modelos/gguf/flash-next /home/arkantu/modelos-local/flash-next`) —
bind mounts follow the symlink on the host FS, no container recreate. Note
`/v1/models` does NOT live-rescan after the symlink (its index is built at startup),
but the serve lazy-loads by request id, so pi's direct chat request with the id
will resolve it anyway. Also check the model's `contextWindow` in pi's models.json:
for an 84 GB offload model like Flash-Next it MUST be ~32768 (its trained ctx), not
the 262144 copied from the resident Distill, or the load OOMs/`prefill chunk leaves
too little VRAM`. Finish by flagging: Flash-Next is a thinking model — behind pi it
needs `--think false` on the serve CMD or it will fall into the thinking-loop bug.

### Degenerate token repetition is a DIFFERENT loop than re-polling; fix it in samplingParams

`Tool call \"write/bash\" ... outputs may be truncated / Unterminated string` can also
come from the model producing a LOCAL degenerate repetition inside a single tool
argument — e.g. building a `grep -E 'CFG->theme|CFG->theme|CFG->theme...'` pattern by
alternating the SAME substring ~100+ times. This is token-level repetition, not a
re-poll loop and NOT a budget problem: raising `maxTokens` only gives it more room to
repeat, so it keeps truncating itself. Symptom in the session JSONL: one assistant
row with a giant `argumentsError` whose received-string shows a repeated fragment;
with Qwen-style models the output budget is split between `reasoning_content` and
`content`, so reasoning + the degener ate pattern together blow `maxTokens`. Diagnose
by dumping the raw assistant row (`argumentsError` + `usage.output`). Fix is
`samplingParams` on each affected model in `models.json`: pi merges it straight into
the OpenAI-completions body (`samplingParams && Object.assign(params, samplingParams)`)
and forwards `frequency_penalty`/`presence_penalty` verbatim — validate the engine
accepts them with a tiny chat-completions call (no 4xx) before relying on it; a
Strata/llama.cpp V100 endpoint accepts them. `{"temperature":0,"top_p":1,
"frequency_penalty":0.3,"presence_penalty":0.3}` is a sane starting guard; a mild
frequency penalty kills the repeated-substring spiral while barely distorting long
written file content (temperature 0 alone does NOT stop "aaaa..." locking).

### pi has no runaway tool-loop guard; the "verification poll" loop is model behavior

pi 1.8.0 ships NO per-task tool-call ceiling or loop limiter (grep of the bundle and
settings schema for loop/iteration/maxCalls/ToolLimit turns up only Vertex's
`outputTokenLimit` and tool-declaration dup checks — false positives). So if a turn
ends in a successful single tool call (exit 0), pi executes it, feeds back the
result, and calls the model again, indefinitely, until the model emits final text or
hits `stopReason:"length"`. A model can therefore ghost forever: read → identical
result → same read again. Classic symptom in pi session JSONL: 20-40 consecutive
`bash` rows with identical truncated output and identical `arguments`, zero assistant
`text` rows, usage.output small (the loop is one-vs-one turns, NOT a maxTokens cut).
Reads that earn it: the re-read returns the SAME value (e.g. a `mdl_config` row) and
exit 0, so it's successful — it is not a fail, and a fail-once rule never catches it.
Fix levers: there is no config switch, so guard at the instruction level in the
agent's `SYSTEM.md` (or host brief): (1) never re-run a read that returns the same
value twice — act (change config / purge cache / curl the page / query another
table) or give the verdict; (2) drop an umbrella rule ~3 tool passes without final
text and no state change → stop and report. Changes to SYSTEM.md apply only to NEW
pi sessions; a live bridge keeps the old prompt until restarted.

### "The provider doesn't appear" is usually a search problem, not a config problem

The model selector (Ctrl+L) shows each model as `<id> [<providerId>]` plus a `Model Name:` line — it never shows `baseUrl`. A provider identified by address (`192.168.0.80:1235`) is therefore invisible to a search for `1235` or `192.168` unless the model's `name` carries it; put the address in `name` (`"name": "qwen3-4b-rx480 192.168.0.80:1235"`). Check with a pty probe before touching config: fork `pi` in a pty, wait, send `\x0c`, then type the search term and grep the raw buffer — if `[<providerId>]` is there, the config is fine and the user was reading the wrong list (or an already-running session from before the edit). Also remember each agent dir has its own `models.json`: a provider added to `~/.pi/agent` is absent from `~/.pi/<embedded-profile>`, which is where an app-embedded agent actually looks.

