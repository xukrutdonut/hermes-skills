# Zotero RAG Indexing Pipeline — Full-Scale Run

Session: indexing 4434 Zotero PDF documents into a ChromaDB vector
store using Intel Arc iGPU (OpenVINO embedding server) with Hailo-8L
OCR fallback for scanned PDFs. Final result: 429,533 chunks indexed.

## Architecture

```
Zotero PDFs (4434 docs)
    |
    v
PyMuPDF (fitz) -- vector text extraction (CPU)
    |               |
    | text          | empty (scanned PDF)
    v               v
Chunking         Hailo-8L OCR (192.168.0.80:8000)
    |               |
    v               v
gpu_embedder.py -- HTTP POST to OpenVINO 8013
    |
    v
OpenVINO embedding server (Intel Arc iGPU, qwen3-embedding 1024D)
    |  GPU_SUB_BATCH_SIZE=4, _gpu_lock
    v
ChromaDB (zotero_gpu_library, cosine space)
```

## Components

### OpenVINO Embedding Server (port 8013)

- systemd service `openvino-embedding`
- Model: `qwen3-embedding` (1024D, INT4 OpenVINO IR)
- Device: Intel Arc iGPU (Xe2 128EU)
- GPU_SUB_BATCH_SIZE=4 (prevents CL_OUT_OF_RESOURCES)
- _gpu_lock serializes all GPU inference calls
- Endpoint: POST http://127.0.0.1:8013/v1/embeddings (OpenAI-compatible)

### Zotero RAG App (Docker container, port 8000)

- `docker-compose.yml` env vars:
  - `EMBED_API_URL=http://127.0.0.1:8013/v1`
  - `EMBED_MODEL=qwen3-embedding`
  - `HAILO_OCR_URL=http://192.168.0.80:8000/ocr`
  - `HAILO_OCR_MAX_PAGES=50`
- Volume mount: `.:/app` (code changes without rebuild)
- Endpoints:
  - `POST /api/index` with `{"max_docs": N}` (omit for all docs)
  - `GET /api/stats` — is_indexing, current, total, indexed_chunks
  - `POST /api/search` with `{"query": "...", "top_k": N}`

### Hailo-8L OCR Server (192.168.0.80:8000)

- PaddleOCR Spanish .hef models on Hailo-8L chip
- FastAPI POST /ocr (PDF multipart)
- SSH: user `arkantu`, host 192.168.0.80
- Must run with `ulimit -n 65536` (default 1024 causes "Too many open files")
- Log: `/tmp/ocr-hailo.log`

## Hailo OCR Integration in zotero_reader.py

### Logic: only trigger OCR if NO page has vector text

```python
def extract_pdf_chunks(file_path, ...):
    doc = fitz.open(file_path)
    total_pages = len(doc)

    # First pass: try vector text on all pages
    all_text = []
    any_text = False
    for page in doc:
        text = page.get_text("text")
        all_text.append(text)
        if text.strip():
            any_text = True

    # If no page has text, try Hailo OCR (if within page limit)
    if not any_text and total_pages <= HAILO_OCR_MAX_PAGES:
        ocr_text = _hailo_ocr_fallback(file_path)
        if ocr_text:
            # process ocr_text into chunks
            ...

    # If no text at all, skip document
    if not any_text and not ocr_text:
        return []  # progress_callback NOT called — fix: call it
```

### Pitfalls fixed during integration

1. **Per-page Hailo calls**: initial implementation called Hailo for
   each empty page, generating 500+ HTTP requests for a large scanned
   book. Fix: `hailo_attempted` flag, single call per PDF.

2. **Scanned cover triggering OCR on vector-text book**: "Inborn Errors
   of Development" has a scanned cover (no text on page 1) but 1106
   pages of vector text. Original logic checked only the first page.
   Fix: check ALL pages for text before triggering Hailo.

3. **Large PDFs overwhelming Hailo**: 1000+ page scanned books would
   take hours on Hailo-8L. Fix: `HAILO_OCR_MAX_PAGES=50` skip threshold.

4. **Hailo "Too many open files" (500)**: default ulimit 1024 exhausted
   by PaddleOCR file handles. Fix: `ulimit -n 65536` before uvicorn.

5. **Missing progress_callback on empty extraction**: `rag_engine.py`
   line 60 `continue` on empty extraction skips progress_callback,
   causing the indexing loop to appear stuck. Fix: call
   progress_callback even when skipping a document.

## Large Document Bottleneck

"Inborn Errors of Development" (1107 pages, 156MB, 9698 chunks):
- Vector text (not scanned) — no Hailo needed
- 9698 chunks / 4 (GPU_SUB_BATCH_SIZE) / 8 (batch) = 1212 GPU calls
- 1212 calls x ~300ms = ~363s = ~6 min (with 8-text batches)
- Or 2425 calls x ~300ms = ~727s = ~12 min (with 4-text sub-batches)
- Indexing appeared "stuck" at doc 5 for 12 minutes, then jumped to
  9927 chunks and resumed normal speed on small docs.

This is NOT a hang — it's the expected cost of processing a 10K-chunk
document on an iGPU with sub-batching. Small docs (7-24 pages,
15-129 chunks) process in 2-5 seconds each.

## Full Indexing Run Results

- Total documents: 4434
- Total chunks: 429,533
- Documents skipped (scanned, >50 pages, no vector text): 3
  - 978-1-4614-7786-0.pdf (281p)
  - 0-387-31217-x.pdf (348p)
  - Continuum Casos clinicos - Patologia Neurologica.pdf (216p)
- GPU errors (CL_OUT_OF_RESOURCES): 0
- Indexing completed successfully

## Crash Cascade (Previous Attempt)

The original crash that prevented indexing was:
1. OpenVINO embedding server received full batch (16+ texts) to GPU
2. CL_OUT_OF_RESOURCES exception (iGPU memory exhausted)
3. OpenCL backend hung, process unkillable
4. OOM killer killed the host process
5. EXT4 filesystem corruption on sdb2 (USB removable) from unclean shutdown
6. System rebooted

Root cause fix: GPU_SUB_BATCH_SIZE=4 + _gpu_lock (see
embedding-server-subbatching.md). After fix, 429K embeddings generated
with zero GPU errors.

## Low similarity scores: check the vector space, not the model

Negative or ~0.2 scores with qwen3 are usually not a missing query/passage prefix. Before
touching the model or the prompt, prove that the store and the query engine share one
vector space: take one stored chunk (`collection.get(limit=1,
include=['embeddings','documents'])`), POST that exact document to the live
`/v1/embeddings`, and compute the cosine.

- `1.000` (and stored norm 1.0) → index and queries come from the same model/config; the
  score scale is just what qwen3-embedding-0.6b gives for long chunks vs a short query
  (~0.2 for the correct hit, negative for junk). Judge retrieval by whether the matched
  passage is on topic, not by a threshold.
- Low cosine (~0.26 measured) → the collection was built against a different embedding
  server and must be rebuilt. Never mix two servers in one collection and never repoint
  `base_url` without this check; a second local server scored 0.94 cosine between two
  completely unrelated texts (broken pooling), so "it answers 200 OK" proves nothing.
- A prefix applied only at query time (or only at index time) creates the same mismatch.
  Whatever the embedding server does, it must do it identically on both sides.

## Throughput: raise client concurrency, not server batch size

The embedding server serializes inference (`_gpu_lock`, plus sub-batching to protect iGPU
memory), so per-request latency is fixed and only the number of in-flight requests raises
aggregate throughput.

- A client that embeds one chunk per HTTP round trip caps at `1/latency`. Measured on the
  NPU-backed `zotero-mcp` path (`semantic_search.embedding_config.
  max_parallel_requests`, default 1, next to `request_batch_size`): 0.5 chunks/s at
  concurrency 1, 3.4 chunks/s at 8 (5.3 → 22.5 items/min) with no change on the server.
  Back the config up first and keep `api_key` intact.
- Bigger POSTs buy nothing while the server loops its inputs under the lock. Raise batch
  size only when the server compiles a static batch shape — OpenVINO needs fixed shapes,
  so `model.reshape(ov.PartialShape([BATCH, SEQ_LEN]))` is a mandatory pairing with a
  batch env var; reshaping to `[1, SEQ_LEN]` silently forces one inference per row.
- Measure progress from the vector store, never from the client's progress line: the
  printed counter can freeze for minutes while chunks keep landing. For Chroma,
  `select count(*) from embeddings` and
  `select count(distinct string_value) from embedding_metadata where key='item_key'`
  (item coverage needs the real library size as denominator).
- Long builds belong in a systemd user unit with `Restart=on-failure` plus a timer that
  restarts it when the chunk count has not moved for ~20 min — "process is alive" is not
  liveness, the indexer stays resident while doing nothing.

`scripts/index-progress.py` prints chunks, distinct items, coverage, rate and ETA from a
Chroma `chroma.sqlite3` in one call.