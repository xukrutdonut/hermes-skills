# OVMS: switching models at runtime (no container restart)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


OVMS (2026.4 tested) re-reads its config file on `POST /v1/config/reload`: models
deleted from the JSON are retired — `state: END`, memory released — and new ones load
in place (LFM2-24B-A2B int4: ~13 s with a warm OV cache). Endpoints:

- `POST /v1/config/reload` → 200, body already carries the resulting per-model state.
- `GET /v1/config/reload` → 406 `Unsupported method`; `/v1/config/reload/status` → 400.
  There is no separate status route: poll `GET /v1/config` until every entry is
  `AVAILABLE` or `END`.
- The config path is whatever `--config_path` points to, so the HOST file is the source
  of truth: a container restart boots into the variant currently installed.

Pattern for "one more model on demand": keep `config.all-models.json` (every LLM +
embeddings) plus `config.default.json`, and drive them with
`~/.local/bin/ovms-model {status|off|on|only <id>|reload}` — it regenerates
`config.json` from the master file (always keeping the embedding models), POSTs the
reload and waits for the states. `on` keeps two large LLMs; `only <id>` serves a
single one. It refuses to act when `MemAvailable` < 22 GB. Clients that list a model
OVMS is not serving (e.g. pi's `models.json`) just get 404 until the switch is run.

Hard rule on this iGPU: **never two large MoE LLMs resident at once** (Qwen3-30B-A3B +
LFM2-24B-A2B, both int4). GTT is shared with the CPU, the total crosses what the driver
can pin and the GPU hangs with `CL_OUT_OF_RESOURCES` (ocl_stream.cpp:395), taking the
container down with it. Verify the toggle with a real completion after each switch, not
just `/v1/models`.

### One container, both config lists: LLM (mediapipe) + classic models (OCR) in one servables.json

A single `servables.json` accepts `mediapipe_config_list` (chat LLMs, each needs its
`graph.pbtxt`) AND `model_config_list` (classic single-graph models — OCR DB/PARSeq,
embeddings) at the same time. This is how you fuse the OCR containers back into the
LLM server instead of running a second OVMS process (two containers on one iGPU do
not batch together, duplicate weights and measure slower — see the aggregate
throughput finding above). Shape used and verified on this stack:

```json
{
  "model_config_list": [
    {"config": {"name": "ocr-db-detect",  "base_path": "/models/ocr-db-detect",  "target_device": "GPU"}},
    {"config": {"name": "ocr-parseq-rec", "base_path": "/models/ocr-parseq-rec", "target_device": "GPU"}}
  ],
  "mediapipe_config_list": [
    {"name": "Qwen3B-4B-int4-ov",     "base_path": "/models/Qwen3B-4B-int4-ov"},
    {"name": "LFM2.5-350M-int8-ov",  "base_path": "/models/LFM2.5-350M-int8-ov"}
  ]
}
```

Rules that made it work:
- Classic models go in `model_config_list` with `"target_device": "GPU"`; the
  mediapipe LLMs stay in their list without device (they inherit the container env).
- The models tree is shared — OCR dirs already present under `/models` need no extra
  volume, just the config entry.
- **Write `servables.json` atomically.** OVMS can read the file at any moment
  (startup or a manual `/v1/config/reload`), and if it sees an empty/truncated
  document the process aborts with `*** longjmp causes uninitialized stack frame
  ***: terminated` and exit 255 — no GPU hang, no OOM, `dmesg` clean; the container
  just dies and stays `Exited (255)` until restarted. So: backup the current file,
  then write the new content in one operation (write_file / single redirection), and
  never hand-edit it with a series of partial writes or a `cp` over the live tree.
  Restart the container to apply; both lists come up `AVAILABLE` independently
  (`GET /v1/config` shows all four).
- The old standalone OCR container (a bare `docker run`, not in compose) can be
  stopped once its models are served by the fused one.
- The NPU embedding model stays OUT of the fused config as chat; it belongs in
  `model_config_list` with `"target_device": "NPU"` (see the NPU reference) — the
  container already maps `/dev/accel/accel0`.

### `prompt_lookup` (built-in, no draft model) is NEUTRAL on this iGPU

OVMS exposes prompt-lookup decoding as a pipeline option: `plugin_config: {"prompt_lookup": true}`
(docs recommend pairing it with `dynamic_split_fuse: false` + a higher `max_num_batched_tokens`).
On Qwen3-30B-A3B int4 / Arc 140T it was measured A/B today and bought nothing:

| config | eco de codigo 400 tok | prosa 300 tok |
|---|---|---|
| base | 23.1 tok/s | 23.9 tok/s |
| `prompt_lookup` solo | 24.6 tok/s | 23.4-21.6 tok/s |
| `prompt_lookup` + `dynamic_split_fuse:false` + `max_num_batched_tokens:4096` | 22.8 tok/s | 23.8 tok/s |

All within noise, and the first request after each restart is a warm-up outlier (17-22 s).
Conclusion: do not bother with OVMS speculative knobs on a MoE int4 iGPU; the same failure mode
as the draft-model experiment below. The real numbers to beat are ~23-28 tok/s decode and
~220 tok/s prefill (3388-token prompt in 15.3 s), with prefix caching already on by default
(`enable_prefix_caching` defaults to true in the 2026 graph config; repeat of the same 3388-token
prompt = 0.09 s). Decode moves ~38 GB/s of the ~70-100 GB/s DDR5 available, so the ceiling is
not pure bandwidth either — it is the int4 expert gather.

### Speculative decoding (draft model): measure at real context length or ship a regression

On a bandwidth-bound iGPU a draft model only helps if verification cost < accepted-token
gain. Measured on Qwen3-30B-A3B int4 (3.6B active) with Qwen3-0.6B int4 as draft, both on
GPU, `max_tokens 110`:

- short prompt: 13.5 tok/s — looks like a +5% win, inside the noise band
- 6.7k-token prompt: 9.4-9.8 tok/s vs 13.0-14.0 without the draft — ~30% regression

Rules:
- Never accept or reject a draft from a short prompt. Run the SAME ~4k+ prefix that the
  real client sends (agentic/MCP workload), three calls each way; only calls after the
  first are comparable because OVMS reuses the prefix cache.
- Removal is `draft_models_path` + `draft_device` deleted from the LLM node options in
  `graph.pbtxt` (back up the file first), then `docker restart <container>`.

### LFM2 repeats the same tool call on turn 2: it is the chat template, not the parser

Symptom: with OVMS `tool_parser` working fine, the model emits a correct tool call on
turn 1 but calls the SAME tool again on turn 2 instead of answering with the tool result
(measured: 1/2 and 2/4 scenarios). The OpenAI tool_call reaches the client, so the parser
is not the problem.

Root cause: the `chat_template.jinja` shipped inside the OpenVINO-org IR repo does not
render `assistant.tool_calls` back into the history. On turn 2 the model sees an EMPTY
assistant message followed by a `tool` message and concludes its call was never made.

Fix: replace the model's `chat_template.jinja` with the one from the upstream HF repo
(`https://huggingface.co/<vendor>/<model>/raw/main/chat_template.jinja` — for LFM2-24B-A2B
it is ~125 lines and renders `<|tool_call_start|>[fn(args)]<|tool_call_end|>` in history).
No OVMS change, no `--tool_parser` flag, no `graph.pbtxt` edit.

```bash
cd /models/LFM2-24B-A2B-int4-ov
cp chat_template.jinja chat_template.jinja.bak-ovms-$(date +%Y%m%d-%H%M%S)
curl -sL https://huggingface.co/LiquidAI/LFM2-24B-A2B/raw/main/chat_template.jinja -o chat_template.jinja
docker restart <ovms-container>   # the template is read at model load
```

Verified after the swap: 0/9 repetitions across 3 scenarios x 3 rounds, 1.75 s/turn,
tool args correct. Reverting to the backup reproduces the repeat immediately — always A/B
it that way instead of trusting a single run. Note `tokenizer_config.json` from the
vendor can carry an EMPTY `chat_template` (LFM2 does): the template lives only in
`chat_template.jinja`, so fetch that file, not the JSON.

Generic lesson: when a tool call succeeds once and then loops, diff the model's chat
template against upstream before touching the server. OVMS renders history through the
template, and most converted IR repos carry a simplified copy.

### Prefix cache: default `cache_size` (~256 MB) silently kills long agentic prompts

`enable_prefix_caching: true` is not enough. Without an explicit `cache_size` the static
cache holds only ~256 MB, so a real agentic prefix (6.7k tokens) is never retained and
every turn pays full prefill. Measured on Qwen3-30B-A3B int4, `max_tokens 110`, identical
6.7k prefix, after adding `cache_size: 8` next to `enable_prefix_caching: true` inside the
LLM node options of `graph.pbtxt`:

| call | TTFT | effective prefill | decode |
|---|---|---|---|
| A (cold) | 49.3 s | 136 tok/s | 17.0 tok/s |
| B (same prefix) | 0.45 s | ~14 900 tok/s | 14.8 tok/s |
| C (same prefix) | 0.47 s | ~14 200 tok/s | 14.6 tok/s |

`cache_size` is in GB. Set it explicitly whenever agents/MCP clients reuse a long system
prompt + tool schema block; without it every turn looks like a cold 50 s prefill and the
model appears unusable.

### Readiness after restart: `/v1/models` answers 200 before the LLM is loaded

`GET /v1/models` returns `{"data":[]}` with HTTP 200 while the LLM servable is still
compiling, so a "wait for HTTP 200" loop exits instantly and the first completion fails
with 404. Poll until `data` is NON-empty and give up loudly: with a warm OV cache the 30B
int4 needs ~1-2 min, cold several minutes — budget 7-8 min, not 30 s.

### Adding a new chat model: OpenVINO-org `.int4-ov` exports need a `graph.pbtxt`

An `OpenVINO/<model>-int4-ov` repo pulled from HF is a **classic single-graph export**
(one `openvino_model.xml` + tokenizers) — it does NOT ship the MediaPipe LLM wrapper that
OVMS needs to serve it as chat. Drop it into `/models`, register it in the config, and OVMS
will either treat it as an **embeddings servable** (log line `Pooling mode was not specified…
Defaulting to CLS pooling`) or leave `GET /v1/config` at `model_version_status: []` forever —
never `AVAILABLE` and never erroring. Diagnose by comparing the working LLMs: they carry a
`graph.pbtxt` (HttpLLMCalculator node) that the plain exports lack.

Fix by authoring the graph: copy the `graph.pbtxt` from a model that serves and change only
`models_path` to the new dir (keep `device: GPU`, `enable_prefix_caching: true`, and a
`schema.cache_size` if the chat reuses a long system/tool prefix). Then `docker restart` —
**a `POST /v1/config/reload` does NOT retry a model that already failed to initialize**, so
if you registered it before adding the graph, its `model_version_status` stays `[]` / non-
`AVAILABLE` across every 200-returning reload until the container restarts. Verify with an
actual completion, not just `/v1/config` state.

All Qwen3-family models on OVMS default to **thinking mode**: with modest `max_tokens` the
response comes back with `content: ""` and `reasoning_content` full — looks like a broken
model. Force direct output with `"chat_template_kwargs": {"enable_thinking": false}`.

### Finding alternative models without wasting downloads

`https://huggingface.co/api/models?author=OpenVINO&filter=text-generation&limit=40&sort=downloads`
enumerates the org's OV-ready catalog (dozens of entries, not thousands); filter names on
`int4-ov`. Decode speed follows ACTIVE parameters, not total: 3B-active ≈13-15 tok/s,
2B-active ≈25 tok/s for this iGPU, so a swap inside the same active-parameter class buys
quality or tool-calling, never speed, and a dense 14B is strictly slower than a 30B-A3B.
Before pulling ~12 GB, confirm the deployed OVMS build knows the chat template/parser:
`strings /ovms/lib/libopenvino_genai* /ovms/bin/ovms | grep -iE 'gpt_oss|harmony|reasoning_parser'`.

