# Standalone llama.cpp SYCL Docker Container (No llmster)

Simpler alternative to the llmster Docker approach. Bundles pre-compiled
llama-server SYCL binaries in a Docker image, mounts oneAPI and models
read-only, and passes model/config via environment variables.

## Architecture

- **Base image**: Ubuntu 26.04 (CRITICAL: host glibc 2.43; Ubuntu 24.04 has glibc 2.39 and crashes)
- **llama-server binaries**: Pre-compiled SYCL build, bundled in `/opt/llama-server/`
  - `llama-server` binary + shared libs (`libllama.so`, `libggml-sycl.so`, etc.)
- **oneAPI**: Mounted read-only from host `/opt/intel/oneapi` → container `/opt/intel/oneapi`
- **Models**: Mounted read-only from host `~/.lmstudio/models` → container `/models`
- **GPU access**: `/dev/dri` device + render group 992
- **Network**: Port 8080 exposed

## Dockerfile

```dockerfile
FROM ubuntu:26.04

RUN apt-get update && apt-get install -y --no-install-recommends \
    bash ocl-icd-opencl-dev level-zero intel-level-zero \
    intel-igc intel-igc-open intel-igc-mm igdgmm \
    && rm -rf /var/lib/apt/lists/*

COPY llama-server-bin/ /opt/llama-server/
COPY entrypoint.sh /opt/llama-server/entrypoint.sh
RUN chmod +x /opt/llama-server/entrypoint.sh

ENTRYPOINT ["/opt/llama-server/entrypoint.sh"]
```

## entrypoint.sh

```bash
#!/bin/bash
set -e
source /opt/intel/oneapi/setvars.sh --force 2>/dev/null
export ONEAPI_DEVICE_SELECTOR="level_zero:gpu"
export ZES_ENABLE_SYSMAN=1
export UR_L0_ENABLE_RELAXED_ALLOCATION_LIMITS=1
export LD_LIBRARY_PATH="/opt/llama-server:$LD_LIBRARY_PATH"

MODEL="${MODEL:-/models/ministral-8b-instruct-2410-q4_k_m.gguf}"
CTX_SIZE="${CTX_SIZE:-65536}"
N_GPU_LAYERS="${N_GPU_LAYERS:-999}"
PORT="${PORT:-8080}"
THREADS="${THREADS:-6}"
BATCH_SIZE="${BATCH_SIZE:-512}"
UBATCH_SIZE="${UBATCH_SIZE:-256}"
FLASH_ATTN="${FLASH_ATTN:-on}"

exec /opt/llama-server/llama-server \
    --model "$MODEL" \
    --host 0.0.0.0 \
    --port "$PORT" \
    --ctx-size "$CTX_SIZE" \
    --n-gpu-layers "$N_GPU_LAYERS" \
    --parallel 1 \
    --batch-size "$BATCH_SIZE" \
    --ubatch-size "$UBATCH_SIZE" \
    --flash-attn "$FLASH_ATTN" \
    --threads "$THREADS" \
    --cache-type-k f16 \
    --cache-type-v f16 \
    --jinja \
    --no-webui
```

## docker-compose.yml

```yaml
services:
  llama-sycl:
    build: .
    container_name: llama-sycl
    restart: unless-stopped
    ports:
      - "8080:8080"
    volumes:
      - /opt/intel/oneapi:/opt/intel/oneapi:ro
      - /home/arkantu/.lmstudio/models:/models:ro
    devices:
      - /dev/dri:/dev/dri
    group_add:
      - "992"  # render group
    environment:
      - ONEAPI_DEVICE_SELECTOR=level_zero:gpu
      - ZES_ENABLE_SYSMAN=1
      - UR_L0_ENABLE_RELAXED_ALLOCATION_LIMITS=1
      - MODEL=/models/matrixportalx/Ministral-8B-Instruct-2410-Q4_K_M-GGUF/ministral-8b-instruct-2410-q4_k_m.gguf
      - CTX_SIZE=65536
      - N_GPU_LAYERS=999
      - PORT=8080
      - THREADS=6
      - BATCH_SIZE=512
      - UBATCH_SIZE=256
      - FLASH_ATTN=on
    ipc: host
    shm_size: 16g
```

## Key env vars for model switching

| Env var | Default | Purpose |
|---------|---------|---------|
| `MODEL` | ministral-8b path | Path to GGUF file inside `/models` |
| `CTX_SIZE` | 65536 | Context window (llama.cpp caps to 32768) |
| `N_GPU_LAYERS` | 999 | GPU offload layers (999 = all) |
| `FLASH_ATTN` | on | Flash attention (must be on for SYCL) |
| `BATCH_SIZE` | 512 | Prompt processing batch |
| `UBATCH_SIZE` | 256 | Physical batch size |
| `THREADS` | 6 | CPU threads for non-GPU layers |

## Benchmark script pattern

To benchmark multiple models on the same container:

1. **Discover the actual image name** — `docker images | grep llama` shows the
   compose-generated tag (e.g. `llama-sycl-llama-sycl:latest`), NOT `llama-sycl:latest`.
   This is the #1 gotcha: scripts using `docker run llama-sycl` fail with
   "pull access denied / repository does not exist".

2. **For each model**:
   - `docker stop llama-sycl && docker rm llama-sycl`
   - `docker run -d --name llama-sycl [volume/device/env flags] <IMAGE_NAME>`
     with `MODEL` env pointing to the model's GGUF path
   - Poll `http://localhost:8080/health` until the server is ready
   - Send a test prompt via `/v1/chat/completions` (stream=False)
   - Read `usage` from the response for token counts and timing
   - Record results, save partial JSON after each model

3. **Restore the default model** at the end via `docker compose up -d`.

### Model path discovery

Models are under `~/.lmstudio/models/<publisher>/<model-dir>/<file>.gguf`.
The container mounts this at `/models/`, so paths become
`/models/<publisher>/<model-dir>/<file>.gguf`.

### Hermes integration

Alias in config.yaml (top-level `model_aliases`, not nested `model.aliases`):

```yaml
model_aliases:
  intel8:
    model: ministral-8b-instruct-2410-q4_k_m
    provider: custom
    base_url: http://127.0.0.1:8080/v1
```

`hermes -z -m intel8` works. Note: `hermes chat -q -m intel8` does NOT resolve
direct aliases (CLI bug — uses short-form aliases only).

### Known performance (Intel Arc Pro 130T, SYCL, Q4_K_M)

| Model | Size | tok/s gen | Notes |
|-------|------|-----------|-------|
| ministral-8b-instruct-2410 | ~5GB | 7.9 | Default model, flash-attn on |
| (larger models >8GB may fail VRAM) | - | - | Arc Pro has limited VRAM |

Context capped at 32768 by llama.cpp even when CTX_SIZE=65536. For Hermes
main use, cloud model is recommended due to SYCL SIGSEGV on large prompt
prefill (>766 tokens).