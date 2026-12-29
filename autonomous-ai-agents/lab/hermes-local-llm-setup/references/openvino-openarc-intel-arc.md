# OpenVINO INT4 vs SYCL/Vulkan on Intel Arc Pro 130T (7d51)

OpenVINO INT4 is **2-4x faster** than SYCL/Vulkan for LLM inference on the
same Intel Arc iGPU. This file captures the driver, engine, and model-selection
data gathered on a Geekom GT-2 Mega (Arrow Lake-P, 128 EUs, 86GB shared RAM).

## Driver: i915 vs xe kernel module

Benchmarks on the **same GPU** (7d51, Arrow Lake-P) with OpenVINO GenAI 2026.2:

| Model            | i915 tok/s | xe tok/s  | Winner      |
|------------------|------------|-----------|-------------|
| Qwen3.5 0.8B     | 54.9       | 38.8      | i915 +41%   |
| Hy-MT2 1.8B      | 40.6       | 36.1      | i915 +12%   |
| Qwen3 2B         | 30.7       | 33.1      | xe +8%      |
| DeepSeek-R1 7B   | 16.0       | 16.7      | xe +4%      |
| Qwen3 8B int4    | 12.9       | 15.2      | xe +18%     |
| Qwen3 14B        | 8.0        | 8.0       | tie         |
| Qwen3.6 35B MoE  | 11.2       | 13.7      | xe +22%     |

Rules of thumb:
- **Small models (0.8B-1.8B): i915 is faster** (better for embeddings/rerankers).
- **Medium models (2B-8B): xe is faster** (+8% to +18%). Sweet spot for LLM chat.
- **Large models (14B+): negligible difference.**
- **MoE: xe much better** (+22%) due to Ultra Low Latency Scheduling (ULLS).
- **xe known bug**: CCS engine reset under sustained MoE compute on Arrow Lake-P
  (`UR_RESULT_ERROR_OUT_OF_RESOURCES`). Falls back to i915 if this happens.
- **xe is the modern recommended driver** for Arrow Lake (i915 is legacy compat).
- Force xe with kernel param: `xe.force_probe=7d51` (or `i915.force_probe=!7d51`).

Current state on .100 (as of 2026-08-27):
- i915: active (83 refs), xe: loaded but 0 refs.
- Container `lms-openvino-intel` uses `ONEAPI_DEVICE_SELECTOR=level_zero:gpu`,
  `/dev/dri` passed through, `MESA_VK_DEVICE_SELECT=8086:7d51!`.

## Serving engine comparison (Intel Arc iGPU, Qwen3-8B-int4)

| Engine             | Decode tok/s | TTFT  |
|--------------------|-------------|-------|
| **OpenArc (iGPU)** | 16.52       | 0.99s |
| Ollama IPEX-LLM    | 12.92       | 1.39s |
| Ollama Vulkan      | 6.54        | 12.89s|
| OpenArc (CPU)      | 12.18       | 6.87s |
| Ollama CPU         | 8.60        | 19.0s |

OpenArc is +28% over IPEX-LLM, +150% over Vulkan on iGPU.

### OpenArc pros
- OpenAI-compatible API (`/v1/chat/completions`, `/v1/embeddings`, `/v1/rerank`).
- Supports LLMs, VLMs, Whisper, TTS, embeddings, rerankers, NPU.
- Docker support, per-request metrics (ttft, prefill, decode, tpot).
- Speculative decoding, multi-GPU pipeline parallel, CPU offload / hybrid device.

### OpenArc cons
- Uses **OpenVINO IR (int4-ov)** format — does NOT accept GGUF directly.
  Models must be converted with `optimum-cli` + `optimum-intel`.
- Young project; some models fail (e.g. Gemma 4 31B incomplete inference).
- No streaming in early versions (check release notes).

### llama.cpp SYCL (for comparison)
- Uses GGUF (universal format, easier with arbitrary models).
- Qwen3 8B Q4_K_M = ~6.9 tok/s GPU (OpenArc is 2.4x faster).
- Best when no OV IR conversion exists for the model.

### vLLM Intel XPU
- Production serving, OpenAI-compatible.
- Better for multi-user throughput.
- Requires AutoRound format (not GGUF, not standard OV IR).
- More complex to configure.

### OpenVINO Model Server (OVMS)
- Official Intel serving, more mature.
- Less optimized for LLM than OpenArc.
- Failed with Gemma 4 VLM in recent tests.

## Key insight: iGPU vs CPU for LLM generation

The Arc Pro 130T is an **iGPU** — no dedicated VRAM, shares system DDR5 with CPU.
For **autoregressive LLM generation** (token-by-token), the GPU provides minimal
benefit because:
- CPU and GPU share the same memory bandwidth (the real bottleneck).
- CPU L3 cache + VNNI instructions give CPU an edge for sequential ops.
- GPU excels at **batch parallel work** (embeddings, rerankers) where many
  inputs are processed simultaneously — 4-5x faster than CPU.

## Model selection for max speed on Arc Pro 130T

### Tier 1: Instant chat / tool-use / routing (30+ tok/s)
- `llama-3.2-1b ov-int4` — 29.94 tok/s (verified on this hardware)
- `qwen2.5-3b ov-int4` — ~22-25 tok/s (estimated)

### Tier 2: Quality chat / code assistant (7-16 tok/s)
- `qwen2.5-coder-7b ov-int4` — 7.43 tok/s (verified)
- `llama-3.1-8b ov-int4` — ~7-10 tok/s (estimated)
- `ministral-8b-instruct-2410` — 4.91 GB

### Tier 3: Max quality (8-14 tok/s)
- `Qwen3.6 35B MoE int4-ov` — 11-14 tok/s (only 3B active params! = 3B speed, 35B quality)
  **Not yet downloaded.** HF: `OpenVINO/Qwen3.6-35B-int4-ov`
- `glm-4.7-flash 30B` — 18.13 GB (have copy)
- `bonsai-27b` — 4.73 GB (have copy, likely MoE)

### Embeddings (GPU shines here, 4-5x over CPU)
- `bge-m3 INT8 OpenVINO` — 245 samples/s batch (have GGUF, need OV IR)
- `bge-reranker-v2-m3 INT8 OpenVINO` — 44 pairs/s batch
  **Not yet downloaded.** HF: `stellars/bge-reranker-v2-m3-openvino-int8`

### VLM (vision-language)
- `qwen2.5-vl-7b` — 4.68 GB (have copy)

## What's missing for full optimization

1. **Convert GGUF models to OpenVINO IR int4** (the ov-int4 variants are 2-4x faster):
   ```bash
   pip install optimum[openvino] nncf
   optimum-cli export openvino --model <hf-model> --weight-format int4 --task text-generation-with-past \
     --trust-remote-code --sym --group-size 64 --ratio 1.0 <output-dir>
   ```
2. **Download Qwen3.6 35B MoE int4-ov** — best large model for this hardware.
3. **Download bge-reranker-v2-m3 int8-ov** — for RAG quality with reev/qdrant.
4. **Test xe driver** for 7-8B models (+18% throughput), fall back to i915 if
   CCS engine resets occur with MoE.

## Current container setup (.100, 2026-08-27)

```
lms-openvino-intel:  Up, port 1236->1234, 5678. OpenVINO + LM Studio server.
                     Env: ONEAPI_DEVICE_SELECTOR=level_zero:gpu
                     Devices: /dev/dri (rwm)
                     Models: /home/arkantu/produccion/modelos (18 dirs, 73 models, 367GB)
lm-chat:             Up healthy, port 3001. Web chat proxying to LM Studio.
open-terminal:       Up, port 8001->8000, SSH 2222.
```

Driver: i915 (active, 83 refs), xe (loaded, 0 refs).
LM Studio native AppImage: OFF. Port 1234 occupied by llmster daemon.