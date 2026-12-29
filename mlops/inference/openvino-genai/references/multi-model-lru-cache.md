# Multi-Model LRU Cache for OpenVINO GenAI Server

Implementation details for managing many models (11+) with limited VRAM
(8GB shared iGPU) using an LRU eviction cache in the OpenVINO GenAI server.

## Problem

The iGPU Xe2 has 8GB shared VRAM (GTT mapping from system RAM). Loading
all 11 models simultaneously would exceed available memory. Each model
needs GPU compilation artifacts + KV cache space on top of weights.

## Solution: OrderedDict LRU Cache

### Pipeline cache (replaces plain dict)

```python
from collections import OrderedDict
import os

MAX_CACHED_MODELS = int(os.environ.get("MAX_CACHED_MODELS", "3"))
_pipeline_cache: OrderedDict[str, LLMPipeline] = OrderedDict()
_pipeline_locks: dict[str, threading.Lock] = {}

def get_or_load_pipeline(model_id: str, model_path: str) -> LLMPipeline:
    if model_id in _pipeline_cache:
        _pipeline_cache.move_to_end(model_id)  # mark as recently used
        return _pipeline_cache[model_id]

    # Load new model
    pipe = LLMPipeline(model_path, device="GPU", config=GPU_CONFIG)

    # Evict LRU if cache is full
    while len(_pipeline_cache) >= MAX_CACHED_MODELS:
        evicted_id, _ = _pipeline_cache.popitem(last=False)  # FIFO = LRU
        if evicted_id in _pipeline_locks:
            del _pipeline_locks[evicted_id]
        # Pipeline cleanup happens via Python GC

    _pipeline_cache[model_id] = pipe
    _pipeline_locks[model_id] = threading.Lock()
    return pipe
```

### Auto-discover models by size (smallest first)

```python
def discover_models(models_dir: str) -> list[tuple[str, int]]:
    """Discover all model directories, sorted by size (smallest first)."""
    models = []
    for entry in os.listdir(models_dir):
        model_dir = os.path.join(models_dir, entry)
        if not os.path.isdir(model_dir):
            continue
        size = _model_size(model_dir)
        if size > 0:
            models.append((entry, size))
    return sorted(models, key=lambda x: x[1])

def _model_size(model_dir: str) -> int:
    """Get model size from .bin file. Handles both standard and multimodal."""
    # Standard: openvino_model.bin
    # Multimodal: openvino_language_model.bin
    for bin_name in ["openvino_model.bin", "openvino_language_model.bin"]:
        path = os.path.join(model_dir, bin_name)
        if os.path.exists(path):
            return os.path.getsize(path)
    return 0
```

### Multimodal model detection

```python
def _resolve_model_path(model_dir: str) -> str | None:
    """Find the XML file that LLMPipeline can load."""
    # Standard text model
    xml = os.path.join(model_dir, "openvino_model.xml")
    if os.path.exists(xml):
        return xml
    # Multimodal: use language submodel
    xml = os.path.join(model_dir, "openvino_language_model.xml")
    if os.path.exists(xml):
        return xml
    return None
```

Note: multimodal models that use `inputs_embeds` instead of `input_ids`
(e.g. gemma-3-4b-it) are NOT compatible with LLMPipeline even when
pointing to the language submodel. Use text-only model variants instead.

### Preload with size limit

```python
def preload_all_models(models_dir: str):
    """Preload up to MAX_CACHED_MODELS, smallest first, excluding embeddings."""
    discovered = discover_models(models_dir)

    for model_id, size in discovered:
        if len(_pipeline_cache) >= MAX_CACHED_MODELS:
            break
        # Skip embedding models from GPU preload
        if is_embedding_model(model_id):
            continue
        try:
            model_path = _resolve_model_path(os.path.join(models_dir, model_id))
            if model_path:
                get_or_load_pipeline(model_id, model_path)
        except Exception as e:
            print(f"Failed to preload {model_id}: {e}")
```

### Embedding model detection

Embedding models are excluded from GPU preload because they're lightweight
and load on demand. Detect them by checking for embedding-specific files:

```python
def is_embedding_model(model_id: str) -> bool:
    return "embed" in model_id.lower() or "minilm" in model_id.lower()
```

## docker-compose.yml environment

```yaml
environment:
  - PRELOAD_MODELS=           # empty = auto-discover all
  - MAX_CACHED_MODELS=3       # max simultaneous loaded models
  - EMBEDDING_MODEL_NAME=all-MiniLM-L6-v2-ov
  - EMBEDDING_MODEL_NAME_2=nomic-embed-text-v1.5-ov
```

## Measured cold load times (iGPU Xe2, no eviction)

| Model | Size | Cold load time |
|---|---|---|
| llama-3.2-1b-instruct | 897MB | 5.8s |
| llama-3.2-3b-instruct | 2.2GB | 8.9s |
| meta-llama-3.1-8b-instruct | 5.4GB | 24.7s |
| gemma-2-2b-it | 1.9GB | ~7s |

With persisted ov_cache volume, warm reload of 3 models: ~25s total.

## Models deployed (11 total, September 2026)

Chat models (8):
- llama-3.2-1b-instruct-int4-ov (897MB)
- llama-3.2-3b-instruct-int4-ov (2.2GB)
- gemma-2-2b-it-int4-ov (1.9GB)
- qwen2.5-3b-instruct-int4-ov (2.1GB)
- qwen2.5-7b-instruct-int4-ov (4.2GB)
- qwen2.5-coder-7b-instruct-int4-ov (4.2GB)
- meta-llama-3.1-8b-instruct-int4-ov (5.4GB)
- gpt-oss-20b-int4-ov (12GB)

MoE (1, unusable on iGPU):
- qwen1.5-moe-a2.7b-chat-int4-ov (9.2GB)

Embeddings (2, CPU/low-priority):
- all-MiniLM-L6-v2-ov (89MB)
- nomic-embed-text-v1.5-ov (134MB)

## Conversion commands used (successful)

### Standard text models
```bash
docker exec -d intel-gemma4-optimum bash -c 'optimum-cli export openvino \
  -m "unsloth/Llama-3.2-1B-Instruct" \
  --weight-format int4 --group-size 32 --ratio 0.8 \
  --cache_dir /tmp/hf_cache \
  /models/.openvino-ir/llama-3.2-1b-instruct-int4-ov > /tmp/convert.log 2>&1'
```

### Embedding models (nomic-embed)
```bash
docker exec -d intel-gemma4-optimum bash -c 'optimum-cli export openvino \
  -m "nomic-ai/nomic-embed-text-v1.5" \
  --library sentence_transformers \
  --weight-format int8 \
  --trust-remote-code \
  --cache_dir /tmp/hf_cache \
  /models/.openvino-ir/nomic-embed-text-v1.5-ov > /tmp/convert.log 2>&1'
```

Requires: `einops` installed, `sentence_transformers==3.3.1` (NOT newer,
which breaks transformers), `--trust-remote-code` flag.

## Failed conversions (do NOT retry)

- **DeepSeek-V2-Lite-Chat**: MoE dynamic routing, tracer verification fails
  ("Scalars are not close! Expected 1.0 but got 1e-06")
- **DeepSeek-Coder-V2-Lite-Instruct**: same MoE tracer failure
- **gemma-3-4b-it**: exports as multimodal (inputs_embeds), incompatible
  with LLMPipeline. Use gemma-2-2b-it instead.
- **Ministral-8b**: all HF mirrors gated. Use OpenVINO/Mistral-7B-Instruct-v0.3-int4-ov.

For all these, use pre-converted models from OpenVINO/ organization on HuggingFace.