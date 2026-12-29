# Intel Arc iGPU Notes — Session Detail

Session-specific details from configuring OpenVINO GenAI on khazad-dum host
(Intel Arc iGPU Xe2 128EU, 2x48GB DDR5-5600, AMD RX480 8GB dedicated).

## Host configuration

- Host: khazad-dum
- RAM: 91GB (2x48GB DDR5-5600 dual-channel)
- Intel Arc iGPU: Xe2 128EU, shared system memory (no dedicated VRAM)
- AMD RX480: 8GB GDDR5, PCIe 01:00.0, GRUB `intel_iommu=off iommu=off`
- OpenVINO GenAI version: 2026.3
- Container: `intel-gemma4-optimum` (port 8006 -> 8000 internal)
- Image: `ia-services-stack-lms-optimum-intel:latest`
- Base image: `openvino/ubuntu24.10_runtime:latest`

## Conversion commands used

### Qwen2.5-3B-Instruct (success, 2.1GB INT4)

```bash
docker exec intel-gemma4-optimum optimum-cli export openvino \
  --model "Qwen/Qwen2.5-3B-Instruct" \
  --weight-format int4 \
  --group-size 32 \
  --ratio 0.8 \
  /models/qwen2.5-3b-instruct-int4-ov
```

RAM: ~8GB, time: ~3 minutes.

### Qwen1.5-MoE-A2.7B-Chat (success, 9.2GB INT4)

```bash
docker exec intel-gemma4-optimum optimum-cli export openvino \
  --model "Qwen/Qwen1.5-MoE-A2.7B-Chat" \
  --weight-format int4 \
  --group-size 32 \
  --ratio 0.8 \
  /models/qwen1.5-moe-a2.7b-chat-int4-ov
```

RAM: 33-37GB, CPU: ~94%, time: several minutes. 60 experts.

### Pre-existing models (converted in prior session)

- qwen2.5-7b-instruct-int4-ov: 4.2GB
- qwen2.5-coder-7b-instruct-int4-ov: 4.2GB

## Dead-end conversion attempts (do NOT repeat)

1. `OVModelForCausalLM.from_pretrained(export=True)` then `compress_weights()` then `save_pretrained()` — produces empty directory (4KB). INT4 weights are not persisted.

2. `docker exec -d container bash -c 'python3 << EOF ...'` — process dies silently, no output, no files. Always use file-based execution.

3. `optimum-cli export openvino --model "..." /output` (without `--weight-format`) — produces FP32 model with empty quantization config. Cannot be re-quantized afterwards.

## server.py architecture

File: `/home/arkantu/produccion/ia-services-stack/intel-gemma4-optimum/server.py`

Key design:
- FastAPI + uvicorn on port 8000 (mapped to 8006 externally)
- Global dict `PIPES: dict[str, LLMPipeline]` for preloaded models
- `threading.Lock` per model for thread-safe generation
- `PRELOAD_MODELS` env var (comma-separated model directory names)
- Preload sorted by `openvino_model.bin` size (smallest first)
- OpenAI-compatible endpoints: `/v1/chat/completions`, `/v1/models`, `/health`
- SSE streaming support via `stream: true`
- `OV_CACHE_DIR=/tmp/ov_cache` for persistent GPU compilation cache

Pipeline config:
```python
pipe = LLMPipeline(model_dir, device="GPU", config={
    "PERFORMANCE_HINT": "LATENCY",
    "KV_CACHE_PRECISION": "f16",
    "USE_MMAP": False,
})
```

## Docker compose configuration

File: `/home/arkantu/produccion/ia-services-stack/docker-compose.yml`

Key environment:
```yaml
environment:
  - ONEAPI_DEVICE_SELECTOR=level_zero:*
  - ZE_AFFINITY_MASK=0
  - PRELOAD_MODELS=qwen2.5-3b-instruct-int4-ov,qwen2.5-7b-instruct-int4-ov,qwen2.5-coder-7b-instruct-int4-ov
  - OV_CACHE_DIR=/tmp/ov_cache
volumes:
  - ./modelos/.openvino-ir:/models:ro
  - ./intel-gemma4-optimum/server.py:/app/server.py:ro
  - ./intel-gemma4-optimum/entrypoint.sh:/app/entrypoint.sh:ro
  - ov_cache:/tmp/ov_cache
devices:
  - /dev/dri:/dev/dri
```

## Performance measurements

### OpenVINO optimized (LATENCY hint, INT4, iGPU Xe2 128EU)

| Model | Size | tok/s (single) | tok/s (4 concurrent) |
|---|---|---|---|
| qwen2.5-3b | 2.1GB | 35.1 | ~18 (aggregate) |
| qwen2.5-7b | 4.2GB | 21.3 | ~18 (aggregate) |
| qwen2.5-coder-7b | 4.2GB | 17.1 | ~18 (aggregate) |
| qwen1.5-moe-a2.7b | 9.2GB | 1.4 | N/A (unusable) |

### LM Studio baseline (same iGPU, GGUF)

| Model | tok/s |
|---|---|
| qwen2.5-3b | 14.8 |
| qwen2.5-7b | 8.5 |
| qwen2.5-coder-7b | 12.4 |

### AMD RX480 (ROCm, GGUF, 8GB GDDR5)

| Model | tok/s |
|---|---|
| qwen2.5-3b | 44.1 |
| qwen2.5-7b | 24.2 |
| qwen2.5-coder-7b | ~22 |
| qwen1.5-moe | HTTP 400 (ROCm does not support MoE) |

### CPU fallback (OpenVINO, INT4)

- qwen2.5-7b: 2.4 tok/s (5-8x slower than iGPU)

## GPU compilation times (cold, no cache)

| Model | Compilation time |
|---|---|
| 3B dense | ~14 seconds |
| 7B dense | 2-3 minutes |
| 14B MoE (60 experts) | ~20 minutes |

With `ov_cache` volume persisted: 3 models load in ~25 seconds on warm restart.

## RAM usage

- 3 dense models loaded: ~26GB (weights + KV cache + compilation artifacts)
- 4 models (with MoE): ~37GB
- System total: 91GB, comfortable headroom

## nncf installation note

`nncf` is NOT included in the base `openvino/ubuntu24.10_runtime` image. It must be installed:
```bash
docker exec intel-gemma4-optimum pip install nncf
```

The Dockerfile has been updated to include `nncf` in the pip install, but the image has NOT been rebuilt yet (build was cancelled due to slow torch+cuda download). nncf is installed in the running container at runtime. If the container is recreated, nncf must be reinstalled.

## Pending items

- Rebuild Docker image with nncf persistent: `docker compose build intel-gemma4-optimum`
- Convert DeepSeek-V2-Lite-Chat and DeepSeek-Coder-V2-Lite-Instruct to OpenVINO IR INT4
- Llama models (1B, 3B, 8B, ministral) require HF token for conversion