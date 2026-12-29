# Embedding Server Sub-Batching — CL_OUT_OF_RESOURCES Fix

Session detail: OpenVINO embedding server on Intel Arc iGPU (Xe2 128EU)
crashed with `CL_OUT_OF_RESOURCES` when processing batched embedding
requests for a Zotero RAG indexing pipeline (4434 documents, ~10k chunks
per large book).

## Root cause

The Intel Arc iGPU has limited internal memory for OpenCL intermediate
buffers. When the embedding server receives a batch of 16+ texts, the
GPU tries to allocate all intermediate tensors at once and hits the
OpenCL memory limit, raising:

```
RuntimeError: [GPU] CL_OUT_OF_RESOURCES exception
```

This crash can cascade into an OOM-kill of the host process.

## Fix: sub-batching + GPU lock

In the embedding server (`serve.py`), two changes:

### 1. Internal sub-batching

```python
GPU_SUB_BATCH_SIZE = int(os.getenv("GPU_SUB_BATCH_SIZE", "4"))

class EmbeddingServer:
    def embed(self, texts, model_name=None):
        # Split incoming batch into GPU-safe sub-batches
        results = []
        for i in range(0, len(texts), GPU_SUB_BATCH_SIZE):
            sub = texts[i:i + GPU_SUB_BATCH_SIZE]
            emb = self._embed_gpu(sub)  # sequential, not parallel
            results.extend(emb)
        return results
```

### 2. Serialize ALL GPU inference with a lock

```python
import threading
_gpu_lock = threading.Lock()

# In the manual OV path or any GPU inference call:
with _gpu_lock:
    # ... GPU inference ...
```

This prevents concurrent GPU calls from two HTTP threads both allocating
intermediate buffers and exceeding the iGPU memory.

## Performance impact

- Batch of 16 texts: ~300ms with sub-batching (4×4), vs crash without
- Batch of 8 texts: ~250ms
- Single text: ~180ms
- For 9698 chunks (large book): 1212 batches × 300ms ≈ 6 minutes
- Small docs (7-24 pages, 15-129 chunks): 2-5 seconds each

The sub-batch overhead is negligible compared to the crash recovery cost.

## Embedding model used

- Model: `qwen3-embedding` (1024D vectors, INT4 OpenVINO IR)
- Server: systemd service `openvino-embedding` on port 8013
- Device: Intel Arc iGPU (Xe2 128EU)
- Endpoint: `POST http://127.0.0.1:8013/v1/embeddings` (OpenAI-compatible)

## ChromaDB dimension pitfall

When switching embedding models (e.g. 384D nomic → 1024D qwen3-embedding),
ChromaDB collections must be deleted and recreated. Existing collections
with a different dimension will reject upserts with a dimension mismatch
error. The collection must be created with `cosine` space for normalized
embeddings.