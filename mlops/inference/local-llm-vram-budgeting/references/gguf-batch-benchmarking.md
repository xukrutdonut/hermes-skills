# Batch-benchmarking a queue of GGUFs on one GPU

Ranking candidate models by prefill and decode on a single card, with the
downloads still running and the box's own model server still in use by somebody
else. Numbers must be comparable across rows: same harness, same flags, mode
recorded per row.

## Harness shape

- One wrapper `bench.py <label> <gguf>`; FlashAttention mode from the environment
  (`FA=0|1|both`) so a single run produces both variants.
- Command: `llama-bench -m <gguf> -ngl 99 -fa <0|1> -p 512,4096 -n 128 -r 3 -o json`.
  `-p 512,4096` separates short-prompt from real-context prefill; a single
  `-p 512` hides both the FA and the batching effects.
- Append one JSON line per (label, fa) with `label`, `fa_arg`,
  `runs[{test: pp512|pp4096|tg128, ts, sd}]`, `n_cpu_moe`, `model_size_gib`,
  `n_params` and a `gpu{vram_peak, clocks_sm, temp, power}` block. Print a compact
  line per test too, so the log is readable without parsing.
- MoE with experts in RAM: llama-bench spells the flag `-ncmoe <n>` (llama-server:
  `--n-cpu-moe`). Verify it exists in the build (`llama-bench --help`,
  `strings bin/llama-bench | grep n-cpu-moe`) before scheduling a job that needs it.

## Guards that keep the numbers honest

- Free-VRAM gate per job: `need_mib = shard1_bytes/2**20 * 1.06 + 1200`; skip the
  job when `nvidia-smi --query-gpu=memory.free` is below it. 6% covers mmap and
  metadata, 1200 MiB covers context and compute buffers.
- Check `lms ps` BEFORE unloading anything: a model in `PROCESSING` is genuinely
  serving a user and `lms unload --all` cuts their answer off. Unload only when
  `IDLE`. Setting `justInTimeModelLoading=false` in
  `~/.lmstudio/.internal/http-server-config.json` does not stop another client
  from loading a model, and that reload mid-run kills llama-bench with
  `cudaMalloc failed` / rc=1.
- When a job fails, read `nvidia-smi --query-compute-apps=pid,used_memory` before
  blaming the model or the flags: a foreign 24 GB model is the usual cause.
- Re-running a label appends duplicates: dedupe by (label, fa) keeping the last
  row, and drop rows whose `runs` is empty so an OOM run does not read as a
  measurement.
- Kill your own scripts with a loop that excludes `$$` and `$PPID`;
  `pkill -f bench.py` matches the shell whose command line contains the pattern.

## Expert offload cost on this card (`--n-cpu-moe`), measured

Qwen3.6-35B-A3B UD-Q4_K_XL, ctx 32768, KV q8_0, `--parallel 1`, prompt 2239 tok,
greedy 128 tok, native sm_70 `llama-server`:

| n-cpu-moe | VRAM | prefill | decode |
|---|---|---|---|
| 0 | 21.7 GB | 880 tok/s | 89.2 tok/s |
| 8 | 18.2 GB | 346 | 33.4 |
| 16 | 14.5 GB | 243 | 24.0 |
| 24 | 10.8 GB | 179 | 16.7 |
| all (`--cpu-moe`) | 3.3 GB | 131 | 12.5 |

Decode collapses long before VRAM is meaningfully freed: 3.4 GB costs 2.7x, 11 GB
costs 7x. The CPU is the bottleneck, not PCIe. Compare with a MoE-aware engine
before writing offload into a config: the same move on ik_llama.cpp cost ~2x
(7.9 GB offloaded -> 41 vs 80 tok/s).

Same model on the same box: KV q8_0 vs f16 at 32k saves only **284 MB** (hybrid
stack, few attention layers) — KV quant is not the lever there; slot count is
(`--parallel 2` -> 24.0 GB, KV duplicated per slot).

## Candidate notes: Nemotron 3.5 Bolt 74B-A9B "24GB"

- 74B total / 9B active, hybrid Mamba-Transformer, vision+text, experts at
  IQ2_XXS (2.06 bits) => ~24 GB file. NVIDIA's own target is >=80 TPS on a 24 GB
  consumer card; it ships a separate speculative drafter (LiLiCorr).
- Verify architecture support per engine: `strings <bin> | grep -i nemotron` ->
  `llama_model_nemotron_h` in the custom sm_70 build, `nemotron_h_moe` in the
  LM Studio 2.71 engine.
- Expect it at or below the 3B-active Q4 MoE, never above (~1.35x the active
  bytes/token plus IQ2 dequant cost on Volta). Sizing it as "a faster model" is
  wrong; it is a bigger one that costs the whole card.
- `runai` fetches only the main .gguf: no `mmproj`, no drafter, so vision and
  speculative decoding do not work under its runtime (default ctx 4096). Reuse the
  file from `~/.runai/models` with the engine that has the architecture.

## Orchestration across downloads

- One loop: for each job, wait until the main shard exists at the expected size
  and no `.incomplete` remains, then bench. Results are append-only, so a restart
  resumes where it stopped instead of redoing the work.
- Let the downloads run; HF Xet sizes grow in bursts (see
  `resumable-data-downloads`), so judge progress over minutes, not seconds, and
  do not kill a stream that looks stalled after a short window.

## Measured reference — 1x Tesla V100 32 GB, sm_70, native sm_70 build

| model | quant | fa | pp512 | pp4096 | tg128 |
|---|---|---|---|---|---|
| Qwen3.6-35B-A3B (MoE, 3B active) | UD-Q4_K_XL | 0 | 843 | 800 | 99.6 |
| same | | 1 | 845 | 803 | 99.2 |
| Qwen3.8-27B (dense) | UD-Q6_K_XL | 0 | 929 | 882 | 23.5 |
| same | | 1 | 905 | 523 | 10.9 |

Reading: for a dense model on this card prefill survives FA but decode does not;
for an A3B MoE the dense compute is not the bottleneck, so FA is neutral. Decode
scales with the bytes read per token, i.e. with active parameters, not with total
ones.

## KV per token on a 32 GB card, computed from each config.json (f16)

| model | KV/token | consequence |
|---|---|---|
| Qwen3.8-27B dense | 64 KiB (16 attn layers, 4 KV heads x 256) | 128k = 8.6 GB, 4.3 GB with q8 KV: fits beside 23.5 GiB of weights |
| Gemma4-31B | 160 KiB (10 attn layers, 16 KV heads x 256) + 0.8 GB sliding buffer | with 27.5 GB of weights only ~30-40k of context fit, not the trained window |
| Nemotron-3.5-Lightning-30B-A3B | 6 KiB (only 6 of 52 layers are attention) | context is nearly free; the cap is RAM for experts |
| Devstral-Small-2-24B | 160 KiB (40 attn layers, 8 KV heads x 128) | ~79k with the weights resident |
| Qwen3.5-122B-A10B | 24 KiB (12 attn layers, 2 KV heads x 256) | 128k = 3.1 GB; the weights are what does not fit |
