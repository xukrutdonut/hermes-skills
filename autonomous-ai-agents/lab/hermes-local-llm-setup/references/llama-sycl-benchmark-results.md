# Intel Arc Pro 130T SYCL: Benchmark and A/B Optimization Results

## Full model benchmark (10 models, same prompt, max_tokens=512, ctx=65536)

| Model | Size | tok/s gen | Estado |
|-------|------|-----------|--------|
| Llama-3.2-1B-Instruct | 0.8GB | 37.0 | OK |
| Qwen2.5-3B-Instruct | 1.8GB | 17.0 | OK |
| Hermes-3-Llama-3.2-3B | 1.9GB | 16.2 | OK |
| Qwen2.5-7B-Instruct | 4.4GB | 9.0 | OK |
| Qwen2.5-Coder-7B-Instruct | 4.4GB | 8.8 | OK |
| Llama-3.1-8B-Instruct | 4.6GB | 7.6 | OK |
| Ministral-8B-Instruct-2410 | 4.6GB | 8.1 | OK |
| Llama3.1-Hermes3-SuperNova-8B | 4.4GB | 7.5 | OK |
| gemma-4-E4B-it | 5.0GB | --- | ERROR_SERVER (no carga) |
| GLM-4.7-Flash-17GB | 17.0GB | 3.9 | OK (partial GPU offload) |

## A/B optimization (20 configs tested, Ministral-8B Q4_K_M)

### Optimal config

**threads=8, ubatch=512, batch=1024, ctx=32768, f16 KV, flash-attn on**

Result: ~10.7 tok/s prompt eval, ~9.9 tok/s gen
Baseline (threads=6, ubatch=256, batch=512, ctx=65536): 9.6/9.3 tok/s
Improvement: +11% prompt eval, +6% generation

### Findings (ranked by impact)

1. **threads=8 is optimal** for Ultra 9 285H (6P+8E+2LP cores).
   - threads=6 (baseline): 9.6 tok/s prompt
   - threads=8: 10.7 tok/s prompt (+11%)
   - threads=12: 9.6 tok/s prompt (empeora — demasiados hilos compiten por memoria)
   - threads=4: 10.3 tok/s prompt (similar a 8)

2. **ubatch=512** with batch=1024 gives best prompt eval.
   - ubatch=256 (baseline): 9.6 tok/s
   - ubatch=512: 10.3-10.7 tok/s
   - ubatch=1024: 10.1 tok/s
   - ubatch=2048: 10.6 tok/s (marginal, no vale la pena VRAM extra)

3. **KV cache quantization WORSENS performance on iGPU** — ALL variants:
   - q8_0 KV: 9.3 tok/s (peor que f16)
   - q5_0 KV: 9.7 tok/s (peor que f16)
   - bf16 KV: 9.5 tok/s (peor que f16)
   - Razon: el overhead de convert/deconvert en SYCL supera el ahorro de
     ancho de banda. **Siempre usar f16 en Intel Arc iGPU.**

4. **mlock does not improve speed** — no swapping was occurring. Only useful
   to prevent memory eviction under pressure.

5. **flash-attn ON helps** prompt eval slightly (~5%). Keep on for SYCL.

6. **Reducing ctx from 65536 to 32768** frees cache RAM with negligible
   speed change. Good tradeoff for production use.

7. **The bottleneck is DDR5 shared memory bandwidth**, not configurable.
   - iGPU reports 86GB total shared RAM, ~8.7GB free (system uses ~15GB shared)
   - To go faster, use a dGPU with dedicated GDDR
   - RX 480 is ~3x faster: 28 vs 9 tok/s on 8B models

## Applied to docker-compose.yml

The optimal config is now in the production docker-compose.yml:

```yaml
environment:
  - CTX_SIZE=32768        # was 65536
  - THREADS=8             # was 6
  - BATCH_SIZE=1024       # was 512
  - UBATCH_SIZE=512       # was 256
  - FLASH_ATTN=on         # unchanged
  # KV cache stays f16 (quantizing worsens on iGPU)
```

## Benchmark scripts

- `/home/arkantu/workspace/docker/llama-sycl/benchmark.py` — multi-model benchmark
- `/home/arkantu/workspace/docker/llama-sycl/ab_benchmark.py` — A/B config v2
- `/home/arkantu/workspace/docker/llama-sycl/ab_benchmark_v3.py` — A/B config v3 (final)
- Results: `benchmark_results.json`, `ab_results.json`, `ab_results_v3.json`

## Comparison: Intel Arc vs AMD RX 480

| Model | Arc Pro (SYCL) | RX 480 (Vulkan) | RX 480 advantage |
|-------|----------------|-----------------|-------------------|
| Qwen2.5-3B | 17.0 tok/s | ~58 tok/s | 3.4x |
| Qwen2.5-Coder-7B | 8.8 tok/s | ~28 tok/s | 3.2x |
| Ministral-8B | 8.1 tok/s | ~28 tok/s | 3.5x |
| Llama-3.1-8B | 7.6 tok/s | ~25 tok/s | 3.3x |

The RX 480 with dedicated GDDR5 is ~3x faster despite being older. The Arc
Pro's shared DDR5 bandwidth is the fundamental bottleneck.