# Benchmarking LLM backends on the Intel Arc iGPU (LM Studio Vulkan vs OVMS)

How to run a fair backend comparison (generation, TTFT/prefill, cold load) on an
iGPU where "VRAM" is system RAM and the host can OOM if the harness is careless.

## Method (the version that produced trustworthy numbers)
1. Inventory first: list models per backend with exact quantization. For LM Studio
   read the GLOBAL `lms ls --json` once and match by `modelKey`; a per-key
   `lms ls <key> --json` errors `has no variants` for keys without variants, and
   inferring quant from file size confuses families (e.g. LFM2 Q5_K_M read as Q4).
   For OVMS int4 models use the identifier as fallback quant.
2. Warm up and EXCLUDE the warmup from measurements: the first request after a
   load includes graph compilation (measured 4.77 s TTFT vs ~0.05 s after warmup).
   Retry the warmup until TTFT stabilizes, then measure.
3. Measure TTFT/prefill and generation separately: short prompt (~400 tok) and
   long RAG-style prompt (~2-4k tok), 3+ repetitions, report mean ± stdev.
4. Cold-load time per backend: for OVMS restart the container before each model
   (`docker stop` + `start`) and time first readiness; LM Studio cold load is
   readable from its load log.
5. Resource guards, hard-gated: abort if `lms ps` still shows a loaded model
   after unload, if swap is inactive, or if `MemAvailable < gguf_size + 6 GB`.
6. Script hygiene: the harness MUST have a `main()` + `if __name__ == "__main__"`
   guard — importing it for inspection or reuse once launched the full benchmark
   run. Append rows to CSV per model so a crash preserves progress; log to a file.
7. Cleanup when done: unload LM Studio models (verify with `lms ps`), then
   `docker stop` the OVMS container (~30 GB freed). If swap stays nearly full
   afterwards with plenty of free RAM, empty it in place:
   `swapoff /swap.img && swapon /swap.img` (takes minutes; only with RAM headroom).

## OVMS (OpenVINO Model Server) quirks
- The container maps `8000 -> 8006` and only answers on the LAN IP
  (`http://<host-lan-ip>:8006`); loopback 127.0.0.1:8006 fails (`http=000`).
- The OVMS image has NO python3 in PATH — `docker exec ... python3 -c` fails.
  Read config via `docker exec ... cat` instead.
- The REST model-management endpoints (`/v2/repository/index`, `/v3/models`) are
  unreliable for scripting here; per-model readiness probes returned 404 during
  graph compilation — retry, do not treat as a broken model.
- There is no usable unload endpoint: the only way to free OVMS memory is
  stopping the container. If a benchmark script auto-restarts the container per
  model, a manual `docker stop` will NOT stick — stop the script first.
- The container cgroup limits Memory/MemorySwap (~44 GiB); that cap, not the
  host, OOMs it first.

## Measured headline (Intel Arc iGPU, 2026-10)
- Generation: OVMS int4-ov beats LM Studio Vulkan GGUF across the board —
  Qwen3-30B-A3B 21.7/18.3 t/s (short/long) vs 10.1/9.9 Vulkan Q4_K_M (~2x);
  LFM2-8B-A1B 34.7/29.5 vs 28.4/27.6; Qwen3-4B 17.3/16.0 vs 13.7/12.2.
- Vulkan wins cold load (Qwen3-30B: 13.3 s vs 30.9 s) and reports much higher
  prefill throughput (long-prompt prefill ~20k tok/s); OVMS streaming responses
  do not expose TTFT/prefill — compare prefill via Vulkan or lm_eval-style
  timing only.
- Dense vs MoE routing claims need the same quant on both backends before
  attributing differences to MoE routing or bandwidth.
- llama.cpp OpenVINO backend is NOT a third option for MoE: the intel_gpu plugin
  fails MoE models at prefill (GatherMatmul error); dense models work.

The reusable harness lives in the session scratch (`bench_all.py`); rewrite it
fresh per run but keep the guards, warmup and CSV append pattern from step 5-6.

# Benchmarking every preset a single-node router serves (llama.cpp `--models-preset`)

When the comparison is between MODELS served by one router process (one model
resident at a time), the question shifts from "which backend" to "which preset
should this node serve". `scripts/bench-router-presets.py` is the harness; the
method below is what makes its numbers comparable.

1. **Silence every probe that pins a model.** Health watchdogs typically warm or
   infer against one fixed model name. With a single resident slot, any request
   for another name triggers `unload_all` + `load_model`, so the watchdog inserts a
   60-80 s reload into the middle of the measurement (it shows up as one absurdly
   slow point, not as an error). `systemctl stop` the watchdog(s) and the
   gpu-watchdog for the run; restart with `start` (not `restart`) afterwards and
   confirm the production preset is the one left warm.
2. **Cold load = wall time of the first request to that name**, measured right
   after the previous model was evicted. Keep it separate from throughput.
3. **Decode**: short prompt, 256 tokens, `temperature 0`, and a unique nonce in the
   prompt so the prompt cache cannot serve the prefill. Read
   `timings.predicted_per_second`, not the client-side average.
4. **Prefill ladder per model, capped by its own `ctx-size`**: the same token
   sizes for every model that fits, plus one extra rung for the model with a large
   window. Report `timings.prompt_per_second` and TTFT
   (`timings.prompt_ms`) separately.
5. **One tool-call turn per model** (two function schemas + a system prompt that
   demands tool use). Record `finish_reason` and the chosen function: a model that
   answers from memory looks fine on tok/s and is unusable as an agent.
6. **Telemetry per point**: temperature and `mem_info_vram_used`, plus an abort if
   the device leaves the bus. One request per point is enough for a model
   comparison; reserve 3+ repetitions for clock/stability work.

## Launching the harness on a remote node
`ssh host 'nohup python3 bench.py out.json > bench.log 2>&1 < /dev/null &'` **does
not return** even though the job is detached (the inherited descriptors keep the
channel open) — the call dies on its own timeout while the benchmark keeps
running. Treat that timeout as normal: launch, then poll in separate short calls
(`sleep 60; ssh host 'tail -n 40 bench.log; ls -l out.json'`) until the log names
the output file.

## Measured example (Pi5 + RX480 8 GB, Vulkan, 608 MHz cap, temp 0)
| preset | ctx | cold load | decode | prefill 1k/3k/6k | VRAM | tool call |
|---|---|---|---|---|---|---|
| qwen3-0.6b | 4096 | 7.6 s | 75.3 | 1029 / 860 / — | 0.85 GB | ok |
| lfm2.5-1.2b-instruct | 8192 | 13.9 s | 72.8 | 611 / 664 / 608 | 0.95 GB | ok |
| lfm2.5-8b-a1b | 8192 | 81.1 s | 52.9 | 290 / 304 / 302 | 5.08 GB | ok |
| qwen3-4b-instruct-2507 | 16384 | 8.5 s | 28.0 | 193 / 169 / 139 | 4.78 GB | ok |
| granite-4.0-h-tiny | 65536 | 31.5 s | 32.5 | 215 / 260 / 269 | 4.55 GB | ok |

Two lessons this table carries: an A1B MoE (~1B active of 8B) doubles the decode
of a dense 4B at +0.3 GB VRAM (the cost is cold load, 81 s), and a hybrid
Mamba2/attention model (36 of 40 layers without attention) keeps prefill flat as
context grows — 269 tok/s at 5.5k and 268 at 11k — while a dense model loses a
third of its prefill across the same range.
