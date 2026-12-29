# Dual-GPU Benchmark Container (Intel Arc vs AMD RX480 via LM Studio HTTP API)

## Context

On the khazad-dum homelab node (Intel Arc Xe2 iGPU + AMD RX480 dGPU),
LM Studio runs in two places:

- **Intel Arc**: LM Studio host process directly on the host (port 1234).
  Models include OpenVINO IR variants and GGUF models.
- **AMD RX480**: LM Studio inside `lms-amd-rx480` Docker container
  (port 1235, mapped to internal 1234). Vulkan backend.

A third endpoint exists: `intel-gemma4-optimum` container (port 1237)
running OpenVINO GenAI directly (not LM Studio) — better perf on Intel
but different API shape.

## Architecture

The benchmark container (`ia-dual-gpu-benchmark:latest`) is a Python
slim image that runs `benchmark_dual_gpu.py`. It uses `network_mode: host`
so it can reach both LM Studio endpoints on 127.0.0.1.

```
docker-compose.yml excerpt:

  dual-gpu-benchmark:
    profiles: ["benchmark"]
    build:
      context: ./benchmark
      dockerfile: Dockerfile
    image: ia-dual-gpu-benchmark:latest
    container_name: dual-gpu-benchmark
    network_mode: host
    volumes:
      - /home/arkantu/produccion/benchmark-results:/output
    environment:
      - INTEL_URL=http://127.0.0.1:1234
      - AMD_URL=http://127.0.0.1:1235
      - BENCHMARK_OUTPUT_DIR=/output
    deploy:
      placement:
        constraints:
        - node.hostname == khazad-dum
```

Dockerfile is minimal:

```dockerfile
FROM python:3.12-slim
LABEL description="Benchmark dual-GPU simultaneo (Intel Arc vs AMD RX480) via LM Studio HTTP API"
WORKDIR /app
COPY benchmark_dual_gpu.py /app/benchmark_dual_gpu.py
RUN mkdir -p /output
ENTRYPOINT ["python3", "/app/benchmark_dual_gpu.py"]
```

No GPU device mappings needed — the container only makes HTTP calls to
the LM Studio endpoints. The GPUs are accessed by the LM Studio
processes, not by the benchmark container itself.

## Key Technique: HTTP API Auto-Load

LM Studio's `/api/v0/models` endpoint lists all models with
`state=not-loaded`. The `lms load` CLI command is buggy (fails with
"system resources observer restart failed" on some setups). However,
the `/v1/chat/completions` endpoint **auto-loads the model on first
request** — no explicit load step is needed.

This means the benchmark script can simply POST to `/v1/chat/completions`
with any model name from the model list, and LM Studio will load it
on-the-fly. The first request has a longer TTFT (model load time), so
the script should either:

1. Do a warmup request per model before measuring, OR
2. Report TTFT separately (which includes load time on first run).

## Benchmark Script Design (benchmark_dual_gpu.py)

The script:
1. Connects to both endpoints, lists available models.
2. For each model in the test set:
   a. Cleans up stale models on both GPUs (unload previous models).
   b. Launches simultaneous streaming requests to both endpoints.
   c. Measures TTFT (time to first token) and tok/s from SSE chunks.
   d. Reports per-model comparison and overall summary.
3. Saves results as JSON to `/output/benchmark_dual_<timestamp>.json`.

CLI args: `--models <name1> <name2> ...`, `--max-tokens N`.

## Cleanup Between Runs

LM Studio holds loaded models in VRAM. Before benchmarking a new model,
unload the previous one from both endpoints to avoid VRAM contention:

```
POST /api/v0/models/{model_id}/unload
```

This is critical on the RX480 (8GB VRAM) — leaving a 7B model loaded
while trying to load another will cause OOM or slowdowns.

## Sample Results (2026-09-14, 100 tokens)

| Model                     | Intel tok/s | AMD tok/s | Winner  |
|---------------------------|-------------|-----------|---------|
| llama-3.2-1b-instruct     | 24.9        | 100.8     | AMD +306%|
| llama-3.2-3b-instruct     | 15.3        | 44.8      | AMD +192%|

The RX480 (dedicated 8GB GDDR5) outperforms the Intel Arc iGPU (shared
DDR5) significantly in LM Studio's Vulkan backend. For Intel Arc, the
OpenVINO GenAI container (`intel-gemma4-optimum`, port 1237) provides
better performance due to native OpenVINO optimization — but it uses a
different API and cannot be benchmarked through the same LM Studio
script.

## Pitfalls

- **amdgpu crash during benchmark**: If the RX480 crashes mid-benchmark
  (device lost from bus), all processes enter D state and the host must
  be rebooted. See `references/amdgpu-runtime-crash-dstate.md`. Ensure
  the Vulkan ICD isolation (Layer 0 in SKILL.md) is in place before
  running benchmarks to minimize crash risk.

- **Port 1234 socat proxy**: On this host, socat (pid 4241) proxies
  192.168.0.100:1234 -> 127.0.0.1:1234. The benchmark container with
  `network_mode: host` reaches 127.0.0.1:1234 directly, bypassing the
  socat proxy. This is correct — the proxy is for external access.

- **Model name mismatches**: The Intel endpoint has OpenVINO variants
  (e.g. `intel-arc-qwen2.5-coder-7b-instruct`) and GGUF variants
  (e.g. `qwen2.5-coder-7b-instruct`). The AMD endpoint has GGUF only.
  Use model names that exist on BOTH endpoints for fair comparison, or
  benchmark them separately with endpoint-specific model names.

## Files

- Script: `/home/arkantu/produccion/ia-services-stack/benchmark/benchmark_dual_gpu.py`
- Dockerfile: `/home/arkantu/produccion/ia-services-stack/benchmark/Dockerfile`
- Docker Compose: `/home/arkantu/produccion/ia-services-stack/docker-compose.yml` (profile: benchmark)
- Results: `/home/arkantu/produccion/benchmark-results/`