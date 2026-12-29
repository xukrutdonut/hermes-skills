# OpenVINO GenAI 2026.3 Optimization on Intel Arc iGPU (Xe2 128EU)

## OVMS serving (Mediapipe `graph.pbtxt`) — what matters for agent workloads

OVMS (`openvino/model_server`, port 8006) is slower per prompt token than the
raw GenAI pipelines above because the cost moves to **prefill of long agent
prompts**. Measured with `scripts/prefill-ttft-probe.py` on Qwen3-30B-A3B
Instruct 2507 int4 (`max_num_seqs 8`, `enable_prefix_caching true`,
`cache_size 8` GB):

| Prompt | Cold TTFT | Warm TTFT | Effective prefill |
|---|---|---|---|
| ~500 tok | 3.2s | 0.11s | ~158 tok/s |
| ~3k tok | 12.4s | 0.84s | ~242 tok/s |
| ~12k tok | 91.8s | 0.24s | ~131 tok/s |

So: prefill 130-240 tok/s, decode 20-25 tok/s, prefix cache effectively free
when the prefix repeats. A 20-26k-token Hermes prompt therefore costs minutes
per cold turn — fix it on the Hermes side (tool surface), not by tuning OVMS:
`prompt_lookup`, `dynamic_split_fuse` and batch knobs are neutral for single
MoE int4 requests on this iGPU.

`graph.pbtxt` is read ONLY at container start (a `POST /v1/config/reload`
rereads `config.json` only), so `enable_prefix_caching`/`cache_size` changes
need a `docker restart`. OVMS does not cancel generation when the client
disconnects; orphaned prefills keep the scheduler busy and ruin any concurrent
measurement.

Tested on khazad-dum: iGPU Intel Arc Xe2 128EU, 2x48GB DDR5-5600 dual-channel
(92GB shared RAM), OpenVINO GenAI 2026.3, container `intel-gemma4-optimum`
(port 1237). All tests with `qwen2.5-7b-instruct` int4-ov unless noted.

## Properties tested and results

| Property / Technique | Result | Notes |
|---|---|---|
| `PERFORMANCE_HINT=LATENCY` | **Best for single request** (~13.1 tok/s, 300 tok) | ~10% faster than THROUGHPUT |
| `PERFORMANCE_HINT=THROUGHPUT` | ~11.8 tok/s (300 tok) | Internally manages NUM_STREAMS; slower for single req |
| `NUM_STREAMS=2` (forced) | **ERROR** — OpenVINO rejects for GenAI | THROUGHPUT hint handles streams internally |
| `MAX_BATCH_SIZE=N` (set) | **ERROR** — read-only on GPU | Cannot be set via properties dict |
| `DYNAMIC_QUANTIZATION_GROUP_SIZE=32` | No gain | Model already int4; DYN_QUANT is for FP16 weights |
| `KV_CACHE_PRECISION=f16` | OK, recommended | Reduces KV cache memory vs FP32 |
| `INFERENCE_PRECISION=f16` | OK | Use with SDPA |
| `OFFLOAD_RATIO=0.3` (CPU+GPU hybrid) | ~13.1 tok/s, no improvement | CPU doesn't help — GPU is the bottleneck, not memory |
| CPU-only (16 threads) | ~2.4 tok/s | 5x slower than GPU — GPU is essential |
| `PERFORMANCE_HINT_NUM_REQUESTS` | No effect on single request | Only relevant for concurrent batch |

## ContinuousBatchingPipeline behavior

`ContinuousBatchingPipeline` was tested as an alternative to `LLMPipeline` for
batch concurrent serving. Key findings:

- Constructor: `ContinuousBatchingPipeline(models_path, scheduler_config, device, properties={})`
- `add_request()` + `step()` API: `step()` completes the entire request in 1
  iteration — it does NOT process incrementally token-by-token.
- Real concurrent batch (multiple requests in flight, interleaved decode) does
  NOT work as expected. The pipeline processes one request at a time to
  completion.
- Throughput is identical to `LLMPipeline` for single requests (~13 tok/s).
- **Conclusion**: ContinuousBatchingPipeline in OpenVINO GenAI 2026.3 does not
  provide real continuous batching on GPU for this workload. Use `LLMPipeline`
  with `PERFORMANCE_HINT=LATENCY` instead.

## What does NOT help (dead ends)

1. **Forcing NUM_STREAMS** — rejected by GenAI, THROUGHPUT manages it internally.
2. **Setting MAX_BATCH_SIZE** — read-only on GPU device.
3. **DYN_QUANT on int4 models** — only useful for FP16 models being quantized
   on-the-fly. Already-int4 models get no benefit.
4. **OFFLOAD_RATIO (CPU+GPU hybrid)** — the iGPU shares system RAM already, so
   CPU offload doesn't add memory bandwidth. GPU compute is the bottleneck.
5. **ContinuousBatchingPipeline for concurrent serving** — step() doesn't
   interleave requests as expected.

## What DOES help (recommended config)

```python
properties = {
    "PERFORMANCE_HINT": "LATENCY",      # ~10% faster than THROUGHPUT for single req
    "KV_CACHE_PRECISION": "f16",        # Halves KV cache memory
    "INFERENCE_PRECISION": "f16",       # f16 inference precision
    "USE_FLASH_ATTENTION": "SDPA",      # Flash attention via SDPA
}
```

Environment variables (container):
```bash
ONEAPI_DEVICE_SELECTOR=level_zero:*
ZE_AFFINITY_MASK=0
```

## The 92GB RAM advantage

The large system RAM (2x48GB DDR5 dual-channel) does NOT improve tok/s — the
iGPU compute is the bottleneck, not memory capacity. The RAM advantage is:

1. **Large KV cache** — supports very long context windows (128K+ tokens) for
   all loaded models simultaneously without OOM.
2. **Multiple models in memory** — several int4 models can stay resident.
3. **Batch concurrent via HTTP** — the HTTP server can handle multiple
   simultaneous requests (each gets its own LLMPipeline or the server
   serializes them). True GPU-level batching is not available.

## Benchmark: OpenVINO GenAI vs LM Studio (same iGPU)

| Model | OpenVINO GenAI (tok/s) | LM Studio IPEX/SYCL (tok/s) |
|---|---|---|
| qwen2.5-7b-instruct (100 tok) | 26.8 | 12.1 |
| qwen2.5-7b-instruct (300 tok) | 13.1 | 8.5 |
| qwen2.5-coder-7b (300 tok) | ~13 | 8.5 |

OpenVINO GenAI is ~1.5-2x faster than LM Studio's IPEX/SYCL backend on the
same iGPU for 7B int4 models. The gap narrows at longer generations.

## Dual-GPU benchmark: Intel Arc iGPU vs AMD RX480 (LM Studio HTTP)

Both GPUs benchmarked via LM Studio HTTP API (not OpenVINO), 300 tokens,
simultaneous inference. RX480 is a dedicated 8GB GDDR5 GPU (Polaris10).

| Model | Intel Arc (tok/s) | AMD RX480 (tok/s) | Ratio |
|---|---|---|---|
| llama-3.2-1b | 40.7 | 98.8 | AMD 2.4x |
| llama-3.2-3b | 14.4 | 44.2 | AMD 3.1x |
| qwen2.5-3b | 14.8 | 44.1 | AMD 3.0x |
| qwen2.5-coder-7b | 8.5 | 24.2 | AMD 2.8x |
| meta-llama-3.1-8b | 8.1 | 23.3 | AMD 2.9x |
| ministral-8b | 8.0 | 23.4 | AMD 2.9x |
| qwen1.5-moe-a2.7b | 15.0 | ERROR | MoE not supported in ROCm on RX480 |

The RX480 (dedicated VRAM, wider memory bus) is 2.4-3.1x faster than the iGPU
for all models it can run. The iGPU's advantage is zero-cost (no separate GPU),
large shared memory for long contexts, and no driver/power issues.

## Pitfall: qwen1.5-moe-a2.7b fails on AMD RX480

The MoE model returns HTTP 400: "Failed to load model. Error: Engine protocol
rocm no soportado para MoE en RX480". ROCm on Polaris (RX480) does not support
MoE architectures. Use Intel Arc or CPU for MoE models.

## Recommended server.py optimization path

For the `intel-gemma4-optimum` container serving OpenVINO GenAI:

1. Use `LLMPipeline` (not ContinuousBatchingPipeline) with LATENCY hint.
2. Set KV_CACHE_PRECISION=f16, INFERENCE_PRECISION=f16, USE_FLASH_ATTENTION=SDPA.
3. Do NOT set NUM_STREAMS or MAX_BATCH_SIZE (read-only / rejected).
4. Implement HTTP-level concurrency (async/await, multiple requests queued).
5. Enable prefix caching at the application level for repeated prompt prefixes.
6. Maximize KV cache size to leverage 92GB RAM for long contexts.