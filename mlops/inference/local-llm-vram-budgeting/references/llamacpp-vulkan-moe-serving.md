# Serving large MoE GGUFs on the RX 480 with llama.cpp (Vulkan)

Pattern: stack that clones the `ia-gpu-amd-rx480` container (by-path device mapping
with `permissions: rwm`, anti-freeze Vulkan env `GGML_VK_MAX_NODES_PER_SUBMIT=1 /
GGML_VK_DISABLE_ASYNC=1 / GGML_VK_FORCE_MAX_ALLOCATION_SIZE`, `MESA_VK_DEVICE_SELECT=1002:67df!`)
and runs `llama-server` with the Vulkan backend.

## The --cpu-moe pattern (experts in RAM, dense on GPU)
- `--cpu-moe` puts ALL expert tensors in host RAM (91 GB host); attention/dense
  layers stay in VRAM via `--n-gpu-layers 999`. With 8 GiB VRAM this is the only
  way to run 80B-class MoE Q4 quants (~48 GB file).
- `--n-cpu-moe N` is the tuning lever: keep the experts of the first N layers on
  GPU. With ctx 16k on 8 GiB there is very little headroom — measure before raising.
- Decode speed is bound by RAM bandwidth over the ACTIVE params, not by GPU:
  measured Qwen3-Next-80B-A3B Q4_K_M (3B active) ~5.4 tok/s; OLMoE-1B-7B (1.4B
  active) ~26.5 tok/s. Estimate roughly 1.5-2 tok/s per GB of active params on DDR4.
  Prefill only benefits from the GPU (~8 tok/s cold; much faster with cached prompt).
- Reduce batch/ubatch (256/64) to avoid Vulkan ring timeouts.

## llama-server flag pitfalls (new builds)
- **Always pass `--host 0.0.0.0` in containers.** Recent llama-server defaults to
  127.0.0.1, so a `-p 8082:8082` port map gets connection-refused even though the
  server logs "listening".
- **`--no-webui` ALSO disables `--path` static serving.** To serve a custom web UI
  (e.g. a copied GUI) do NOT add `--no-webui`; just `--path /webui` serves both the
  static tree and the API on the same port, and `/` returns its index.html.
- **KV quantization requires flash attention.** `--cache-type-k/v q8_0` with
  `--flash-attn off` fails at context creation, not at load. On Polaris, FA is
  unstable -> run without KV quant and accept fp16 KV cost in the VRAM budget.
- `--load-mode none` speeds tensor-overrides-to-CPU loads, but with mmap the
  default is fine; loading a ~48 GB GGUF takes ~2-3 min and the server answers
  503 `{"message":"Loading model"}` until warmup completes — poll `/health`.

## Verification (same recipe as the main skill)
Confirm the Vulkan device log line ("Vulkan0: AMD Radeon RX 480 ... (RADV POLARIS10)"),
wait for `listening`, then run ONE real generation and read `timings` from the
response body (predicted_per_second) — do not report tok/s without a measured run.
