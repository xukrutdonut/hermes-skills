---
name: local-llm-vram-budgeting
description: Fit a local GGUF model's context and KV cache into VRAM.
---

# Local LLM VRAM budgeting (context, KV cache, quantization)

Sizing `--ctx-size` and KV quantization for a model served on a GPU with fixed
VRAM, especially when a launcher/wrapper rewrites the engine's argv.

## When to use
- A prompt is rejected with a context-overflow error and you must raise context
  on a fixed-VRAM card.
- Deciding whether a model + context fits an 8-16 GB GPU.
- A wrapper (LM Studio entrypoint, custom shim, supervisor) rewrites
  `--ctx-size` / `--cache-type-*` and you need per-model behavior.
- A long prompt makes the server error out, hang, or take the GPU off the bus
  (`ErrorDeviceLost`, `amdgpu: ttm finalized`, errno `-19`) and you must find the
  real ceiling: `references/prefill-ceiling-and-device-loss.md`.
- You are asked to install/try a NEW inference engine or container and must say
  whether it can actually serve on this card before downloading tens of GB.

## Core arithmetic — do this BEFORE changing anything
```
KV bytes/token = n_layer * n_kv_heads * head_dim * 2(K+V) * bytes_per_element
```
- f16 = 2 B; q8_0 ~= 1 B (+negligible scales). Use **n_kv_heads** (GQA!), not n_heads.
- **`n_layer` means ATTENTION layers, not `num_hidden_layers`.** Hybrid stacks
  (mamba/SSM + a few attention layers) list every layer in `num_hidden_layers`
  but publish the real types in `layer_types`: count only the attention entries
  (full/sliding). A 52-layer Nemotron-lightning stack has 6 attention layers
  (2 KV heads x 128 dim) => **6 KiB/token**, nine times less than the naive
  count; the mamba layers add a constant state (tens of MB) that does not grow
  with context. Same trap for sliding-window layers: the last `sliding_window`
  tokens are cached in full while older ones rotate, so budget
  `n_sliding * 2 * kv*hd * 2B * window` once, not `n_sliding * ctx`.
- Weights: read the GGUF size (Q4_K_M 7B ~= 4.0 GB).
- Total ~= weights + KV(ctx) + compute/logits buffers (0.3-1.0 GB; Vulkan builds
  reserve extra per buffer).
- Worked example: 16 layers x 16 KV heads x 128 dim = **128 KB/token** -> 1.0 GB
  at 8 k, 4.0 GB at 32 k. A 7B Q4 + 32 k of that KV does not fit 8 GB.

## Rules that survive contact with reality
1. **`n_ctx_train` is a hard quality limit, not a config value.** Serving above it
   does not error (llama.cpp only warns `n_ctx_seq > n_ctx_train -- possible
   training context overflow`); it extrapolates RoPE and degrades. Raising context
   buys "the request is no longer rejected", not "usable long context". If the
   workload needs real long context, pick a model with a larger trained window.
2. **Without `--flash-attn`, only K is quantizable** (`-ctk q8_0`). V quantization
   requires FA. So halving K saves only 25% of KV, not 50%.
3. **KV quantization is the lever** that makes a marginal context fit (turned a
   failing 32 k load into a working one: 4.0 -> 3.0 GB KV).
4. **A failed Vulkan allocation does not wedge the card.** The engine just fails
   to handshake; a failed load attempt is a cheap experiment. Still confirm the
   device is alive afterwards before continuing.
5. **Estimate -> verify. Never assert a fit from arithmetic alone.** A 25% error
   in KV/token is easy (wrong n_kv_heads / head_dim / element size) and flips
   "entra justo" into "engine aborts". Only the measured number counts.
6. **Choose a model by verified GGUF size, not by parameter count.** Total vs
   active params (the MoE selling point) does not tell you the file size — the
   smallest available quant of an attractive big-MoE can still exceed the budget
   (e.g. Qwen3-30B-A3B: smallest quant is 9.04 GB, > 8 GiB before any KV). Read the
   real quant sizes from the HF blobs API
   (`GET /api/models/{repo}?blobs=true`) and fit the KV math against the smallest
   quant that leaves headroom.
7. **Vet the engine's device table before downloading weights.** A new engine
   (container or native) either lists our PCI id in its card table or silently
   falls back to reading the PCI aperture — which on an integrated GPU is a
   256 MB prefetch window, so the planner sizes the whole model against 0.25 GB.
   Read `/sys/class/drm/card0/device/resource` (BAR2), take the model size from the
   launcher's dry-run (`--plan`), and read the engine's own refusal condition
   (no host/SSD expert tier => VRAM + pinned RAM mirror must cover the model)
   BEFORE pulling a single GB. Full gate order, container verification ladder and
   GHCR tag lookup: `references/engine-container-vetting.md`.
8. **Free VRAM at the moment of failure proves VRAM is not the cause.** If the
   card had GBs of headroom when the request died (measured 5.22 GB of 8 used,
   ~2.7 GB free), stop trying KV quantizations — q8_0 with ctx 8192 (3.46 GB
   resident) fails exactly the same. Measure the CONTEXT ceiling instead, and
   read whether the device merely errored (driver-level, recoverable) or left the
   PCIe bus (`ttm finalized`, `-19`: only a reboot fixes it).
9. **A prefill ceiling must be measured with a COLD cache and applied to the
   ACCUMULATED context.** The KV lives in the server process, so sequential
   probes reuse it and the point measures nothing; and the same prompt dies
   earlier with a warm cache than a cold one, so a ceiling expressed in "tokens
   of this request" is wrong. Restart between points and validate `timings.prompt_n`
   plus `cache_n` in the response body before recording a number. Method, measured
   table and the two-threshold proxy pattern: `references/prefill-ceiling-and-device-loss.md`.
10. **Check that the bigger card does not already dominate the candidate.** Before
    downloading anything for the small card, run the candidate head-to-head against
    what the other box serves today. A model that is newer or nominally "better"
    loses if the small card runs it slower than the big card runs its own: 8B Q4_K_M
    on the RX480 measured pp 98 / tg 17.8 versus pp 136 / tg 17-19 for a 30B-A3B int4
    on the iGPU. Same speed, four times less model — no reason to run it. The small
    card only earns its place with SMALL models (high prefill, high decode), or with
    specialists co-loaded beside the resident one.
11. **Hybrid thinking models lie about tool support until you disable thinking.**
    Qwen3-8B answered a tool request with `tool_calls: None` and empty `content`
    under a normal system prompt; with `/no_think` in the system message it returned
    `finish_reason: tool_calls` and correct arguments. Do not conclude "this model
    cannot call tools" from the first result — re-run with thinking off (or the
    template's non-thinking switch) before writing it off.

12. **FlashAttention's sign flips with model size on Volta (sm_70) — never carry
    a `-fa` setting between models.** Same V100, same session: on a 35B-A3B MoE
    `-fa 1` changed nothing (99.6 -> 99.2 tok/s), on a 27B dense Q6_K_XL it cut
    prefill at 4k by 41% (882 -> 523 tok/s) and decode 4.2x (23.5 -> 10.9), while
    a 0.5B Q4 goes the other way (10.5 -> 56.7). The FA kernels do not cover every
    head-dim/GQA path. Run `-fa 0` and `-fa 1` for each candidate and record which
    one you used in every row: a table mixing both modes is unreadable.

13. **Expert offload to system RAM is the LAST lever, not a free way to free VRAM.**
    On the V100 box (mobile-class 16-thread CPU) every GB moved to `--n-cpu-moe`
    costs roughly half the decode rate: 0/8/16/24 groups in RAM measured
    89.2 / 33.4 / 24.0 / 16.7 tok/s while VRAM fell 21.7 -> 10.8 GB (table in
    `references/gguf-batch-benchmarking.md`). Before proposing it, price the
    alternative: a step-down quant (UD-IQ4_XS vs Q4_K_XL frees ~3.4 GB at no speed
    cost) or `--parallel 1` (halves duplicated KV) beat offload on a box where the
    model already fits. Offload only pays with a wide-memory server CPU and a
    MoE-aware engine (ik_llama.cpp: ~2x cost, not ~3x).
    Measured lever ranking on that box, cheapest first: `--parallel 2 -> 1`
    (~2.4 GB), step-down quant UD-IQ4_XS instead of Q4_K_XL (~3.4 GB, no speed
    cost), ctx 32k -> 16k (~1 GB), KV f16 -> q8_0 at 32k (~0.3 GB — far less than
    the arithmetic predicts once the stack is partly hybrid). Confirm the offload
    flag exists in the binary you will actually run (`llama-bench --help |
    grep -i cmoe`): the same string inside LM Studio's webpack bundle only proves
    the GUI knows the name, not that the engine parses it.

14. **Decode speed tracks ACTIVE bytes per token, so a bigger model is never the
    answer to "give me more tok/s".** tok/s ~= effective bandwidth / (active
    params x bytes per weight). A 74B MoE with 9B active at 2 bits reads about the
    same bytes per token as a 35B with 3B active at 4.5 bits, so it lands at or
    below the current model while eating most of the VRAM — the win a 2-bit big
    MoE buys is quality and one model for text+vision, not throughput. Do the
    division and say it is an estimate until measured; do not spend a 25 GB
    download on the assumption that newer/bigger means faster.

## Verification recipe (never skip)
1. Change ONE config value.
2. Restart the service; wait for health.
3. Make a real request **twice** (see pitfall 1), then read the EFFECTIVE args
   from the wrapper log (`grep MODIFIED <wrapper.log>`) - not from your config
   file. The running process's argv is the only proof. When the test is a context
   or prefill ceiling, "twice" is wrong: restart the server between points so the
   KV is empty, and check `timings.cache_n` really is 0.
4. Read live VRAM: `/sys/class/drm/cardN/device/mem_info_vram_used` (bytes;
   total `8589934592` = 8 GiB exactly). Compute headroom and state it explicitly.
5. Only then report success.

## Pitfalls
- **iGPU (TTM/GTT) models are system RAM, so a "VRAM" benchmark can OOM the host.**
  On Intel Arc with `ttm pages_limit` raised (e.g. 16M pages ~ 61 GB), every
  Vulkan model maps into GTT which is the same physical RAM. A benchmark that
  swaps models without really unloading them stacks llama-servers until global
  OOM kills the desktop (evidence: multiple `llama-server` PIDs, each with tens of
  GB VIRT, plus `constraint=NONE global_oom`). Mitigations: keep swap ACTIVE
  (`swapon --show` — an ext4 `/swap.img` created by copy fails with
  `swapon: skipping - it appears to have holes`, recreate with `dd`), and require
  `MemAvailable > gguf_size + 6 GB` before each load.
- **`lms unload` does NOT accept `-y`** (only `-a/--all`). `lms unload --all -y`
  exits 2 and unloads nothing; if the caller captures output it fails silently and
  the next model loads on top of the previous one. Always check rc AND verify with
  `lms ps` before loading; note `lms ps` writes its "No models are currently
  loaded" line to **stderr**. Belt and braces: load with `--ttl 900`.
- **LM Studio `justInTimeModelLoading: true`** (`~/.lmstudio/.internal/http-server-config.json`)
  loads an extra engine whenever a request names a model that is not currently
  resident — including a slightly different identifier than the one you loaded.
  Turn it off for scripted benchmarks.
- **Single-instance killers race.** Launchers/wrappers enforcing "one model
  resident" can SIGTERM the instance they just started during the boot race.
  Symptom: first request after a model swap returns HTTP 400
  `{"error":"terminated"}` while the effective args look perfect. **Retry once or
  twice before concluding a config is broken** - verifying "failed" on the first
  post-restart request is a false negative.
- **Floors/caps need to be per-model.** A launcher may request a context derived
  from the GGUF's `max_context_length` (e.g. OLMoE -> 4096), smaller than what the
  consuming app sends. A blanket floor then hits models that do not want it:
  keep embedding models pass-through (forcing 16 k on them only burns VRAM).
  Make the floor model-selective and document the mapping in the wrapper.
- **Arg order matters when intercepting argv.** An injected value must be decided
  after the flag that parameterises it. Dump the launcher's real command line
  first: e.g. `--ctx-size` precedes `--cache-type-k`, so a ctx-derived flag can
  drive a later KV-quant decision. Also consume the flag's existing value
  (`SKIP_NEXT`) or you emit `--flag new old`.
- **Get quantization from `lms ls --json` (global), matched by `modelKey`.**
  Per-key queries fail with `has no variants` for variant-less keys, and
  size-based heuristics confuse model families. For OVMS int4 the model
  identifier itself is the quant.
- **OVMS memory only frees via container stop.** There is no usable unload
  endpoint and the image lacks python3; a benchmark that restarts the container
  per model will undo any manual `docker stop` — stop the script first. End the
  run by stopping the container (~30 GB) and, if swap stayed full with free RAM,
  empty it in place with `swapoff /swap.img && swapon /swap.img`.
- **Do not silently shrink a resource limit to silence a warning.** Lowering a
  context floor to respect `n_ctx_train` removed a harmless warning and broke
  OpenWebUI/OpenInterpreter (prompts >4096 rejected). A warning that reflects a
  deliberate trade-off belongs in a comment plus a doc section, not in a config
  change. Ask who consumes the model before touching its limit.
- **Treat the trade-off as a user decision.** Present measured options
  (ctx value -> VRAM used -> free headroom -> result) and let the user choose;
  then implement the largest one that verifiably works, and say what the margin is.

## Reporting
State measured numbers, not adjectives: `config -> VRAM used -> free headroom ->
result`. Write that table into the repo doc beside the config so the next session
does not re-derive it, and commit it with the config change. If the limit is one a
client can exceed (prompt size, context, concurrency), also commit the verification
script that reproduces the boundary, and make the server enforce it (reject with a
machine-readable HTTP 400) rather than trusting the caller: a limit that lives only
in a README gets crossed and costs an outage.

Benchmarking two backends head-to-head on this iGPU (LM Studio Vulkan vs OVMS
int4): method, guards and measured comparison —
`references/igpu-backend-benchmark-method.md`. That file also carries the method
for benchmarking every preset a single-node llama.cpp router serves (one resident
model, watchdogs stopped for the run) and the ready-to-run harness
`scripts/bench-router-presets.py`.
Benchmarking a QUEUE of candidate GGUFs on one card while their downloads are
still running (harness shape, VRAM guard, keeping the machine's own model server
from contaminating the run, measured V100 table):
`references/gguf-batch-benchmarking.md`.
Serving a big MoE on this GPU with llama.cpp/Vulkan (`--cpu-moe`, flag pitfalls,
measured tok/s): `references/llamacpp-vulkan-moe-serving.md`.

Deciding whether a brand-new engine/container is even viable on this box before
committing to a 60-100 GB download: `references/engine-container-vetting.md`.

When a long prefill kills the GPU instead of merely not fitting (device lost, card
off the PCIe bus, prefill proxy thresholds, clock pinning that survives resets,
watchdog that does not kill long prefills):
`references/prefill-ceiling-and-device-loss.md`.