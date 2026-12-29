---
name: openvino-genai
description: "Use when serving LLMs on Intel GPUs via OpenVINO GenAI."
version: 1.1.0
author: Hermes Agent
license: MIT
dependencies:
  - openvino
  - openvino-genai
  - "optimum[openvino]"
  - nncf
platforms: [linux]
metadata:
  hermes:
    tags: [OpenVINO, GenAI, Intel Arc, iGPU, Xe2, INT4, quantization, LLM serving, Level-Zero, SYCL, LM Studio, LMLink, plugin]
---

# OpenVINO GenAI — LLM Inference on Intel GPUs

Use this skill when serving LLMs on Intel GPUs (Arc iGPU Xe2, discrete Arc, or CPU fallback) via OpenVINO GenAI. Covers model conversion from HuggingFace to OpenVINO IR INT4, server optimization, multi-model preloading, benchmarking, and exposing models in LM Studio Desktop.

## When to use

- Convert HuggingFace models to OpenVINO IR INT4 for Intel GPU inference
- Serve LLMs with OpenVINO GenAI LLMPipeline (OpenAI-compatible HTTP API)
- Optimize inference on Intel Arc iGPU (Xe2 128EU or similar) with large system RAM
- Preload multiple models in RAM for a multi-model inference server
- Benchmark Intel GPU vs AMD/NVIDIA GPUs
- Expose OpenVino IR models in LM Studio Desktop via custom plugin

## When to use alternatives

- **vLLM** (skill: `serving-llms-vllm`): NVIDIA/AMD GPUs, high-throughput multi-user, PagedAttention
- **llama.cpp** (skill: `llama-cpp`): GGUF on CPU/edge, single-user, broad hardware support
- For llama.cpp's separate OpenVINO backend, use the [validation workflow](references/llama-cpp-openvino-backend.md); do not conflate it with this skill's OpenVINO GenAI `LLMPipeline`.
- OpenVINO GenAI is best for: Intel-only hardware (especially iGPU with large shared RAM), low-power inference, scenarios where CUDA/ROCm are unavailable

## Model conversion: HuggingFace → OpenVINO IR INT4

### The correct method (one step)

```bash
optimum-cli export openvino \
  --model "Qwen/Qwen2.5-3B-Instruct" \
  --weight-format int4 \
  --group-size 32 \
  --ratio 0.8 \
  /path/to/output_dir
```

This does export + INT4 quantization in a single step. The output directory will contain `openvino_model.xml`, `openvino_model.bin`, tokenizer files, and config.

### Requirements

- `nncf` package MUST be installed: `pip install nncf` (without it, `optimum-cli export` fails silently or produces empty output)
- `optimum[openvino]` must be installed
- Sufficient RAM: conversion of a 14B MoE uses ~33-37GB RAM

### Pitfalls (confirmed by experience)

1. **CL_OUT_OF_RESOURCES on iGPU with batched inference**. The Intel Arc iGPU (Xe2 128EU) has limited internal memory for OpenCL intermediate buffers. Sending a batch of 16+ texts to the embedding server (or any OpenVINO GPU inference) crashes the OpenCL backend with `RuntimeError: [GPU] CL_OUT_OF_RESOURCES exception`, which can OOM-kill the host. Fix: (a) sub-batch internally — split incoming batches into chunks of `GPU_SUB_BATCH_SIZE=4` and process sequentially; (b) serialize ALL GPU inference with a `threading.Lock` so no two batches hit the GPU concurrently. This applies to both LLM generation and embedding workloads. See [embedding-server-subbatching.md](references/embedding-server-subbatching.md).

2. **OVModelForCausalLM.from_pretrained(export=True) + compress_weights does NOT persist INT4 quantization**. `save_pretrained` writes an empty/tiny directory. Always use `optimum-cli export` with `--weight-format int4` instead.

3. **optimum-cli export WITHOUT --weight-format produces FP32** with an empty quantization config. The resulting model cannot be re-quantized afterwards. Always specify `--weight-format int4` (or `int8`) in the initial export command.

4. **nncf missing → silent failure**. If `optimum-cli export` produces an empty directory or fails with a cryptic error, check `pip show nncf`. Install with `pip install nncf`.

5. **`docker exec -d` with `bash -c` heredoc dies silently**. For long-running conversions inside containers, write the script to a file first (`docker cp script.py container:/tmp/`) then run `docker exec container python3 /tmp/script.py`. Never rely on `docker exec -d bash -c '...'`.

6. **MoE models (e.g. Qwen1.5-MoE-A2.7B, 60 experts) are extremely slow on iGPU Xe2**: ~1.4 tok/s vs 21 tok/s for dense 7B. The many small expert matrices are inefficient on Xe2 EU array. Avoid MoE on iGPU; use dense models or offload MoE to a discrete GPU.

7. **Models requiring HF auth (Llama, Mistral)** cannot be converted without a HF token. Stick to public models (Qwen, DeepSeek, Phi) or set `HF_TOKEN` env var.

### Conversion host: CPython 3.12 + runtime-version match

- Build the conversion venv on **CPython 3.12**, not the distro interpreter: OpenVINO
  wheels lag new CPython releases, and a venv on a too-new base installs nothing while
  `pip install` grinds for many minutes. Known-good recipe:

  ```bash
  uv venv --python 3.12 ~/venvs/ov312
  VIRTUAL_ENV=~/venvs/ov312 uv pip install --index-strategy unsafe-best-match \
    --index-url https://pypi.org/simple \
    --extra-index-url https://download.pytorch.org/whl/cpu \
    "torch==2.8.0+cpu" "openvino==2026.4.1" "openvino-genai==2026.4.1" \
    "optimum-intel[openvino]" nncf transformers accelerate
  ~/venvs/ov312/bin/python -c "import openvino, openvino_genai; print(openvino.__version__)"
  ```

  Verify the import BEFORE downloading weights: a venv that looks installed but has
  three packages in `pip list` costs an hour of false starts.
- **Match runtime to converter.** An IR exported by 2026.4.x segfaults (bare exit 139, no
  traceback) when loaded by an older 2026.3 runtime still present system-wide. Benchmark
  and serve a fresh export with the same-version venv interpreter, or upgrade the OVMS
  image. A segfault on load of a just-converted model means version skew, not a bad export.
- **A compiled `openvino_tokenizer.xml` from a runtimes-newer optimum/transformers also
  segfaults bare-139 — but at encode, so it can LOAD and even construct the pipeline, then
  die on the first `generate()`. Fix: regenerate the tokenizer with the RUNNING runtime's
  own openvino-tokenizers — `convert_tokenizer(hf_tokenizer, with_detokenizer=True)` then
  `ov.save_model(...)`. Two non-obvious gotchas: the call raises "No transformers
  library" unless `import transformers` ran first (its guard is literally
  `if "transformers" not in sys.modules`), and it rejects a path — pass the tokenizer
  OBJECT (`AutoTokenizer.from_pretrained(...)`).
- **Version skew also shows up as garbage decode, not only segfault.** An
  optimum-intel/transformers pair NEWER than the serving runtime can build an IR whose
  KV-cache path decodes repeating garbage ("A B C…", "( ( ( …") under genai `generate()`,
  while the SAME IR run as a raw recompute loop (feed the full sequence every step, read
  last-token logits) gives CORRECT text. genai-garbage + raw-correct means export/runtime
  skew, not a broken model.
- **Raw recompute loop is only a correctness probe, not a serving path.** It feeds the
  whole sequence each step and reads last-token logits — O(seq) per generated token
  (quadratic total), and a tiny int4 model degenerates under greedy AND sampling
  ("SafetySafety…"). Use it to prove a graph is valid; never as the production decoder.
- **Smoke-test the toolchain on a 0.5B model before spending tens of GB on a candidate:**
  `optimum-cli export openvino --model Qwen/Qwen2.5-0.5B-Instruct --weight-format int4
  --group-size 32 --ratio 0.8 /tmp/smoke-qwen05`, then check the output size (~379 MB for
  0.5B; 0.6-0.8 GB per billion params) and load it on GPU. Directory size is the cheap
  proof that INT4 really applied.
- **Screen the architecture before downloading.** Count layer types in the candidate's
  `config.json` (`mamba`, `linear_attn`, `expert`). A hybrid MoE that is mostly SSM layers
  (36/40 mamba2) has no GPU-plugin support here and is not a candidate regardless of how
  it benchmarks elsewhere.
- Budget ~33-37 GB RAM for a 14-16B MoE conversion, and check free space on the target
  volume first — the bf16 download dominates (a 16B-A1.4B model is ~32 GB).

## Server optimization for Intel Arc iGPU

### Key environment variables

```bash
# Device selection
export ONEAPI_DEVICE_SELECTOR="level_zero:*"
export ZE_AFFINITY_MASK=0          # pin to GPU 0

# Performance (GenAI pipeline config)
# PERFORMANCE_HINT=THROUGHPUT → use for batch/multi-stream
# PERFORMANCE_HINT=LATENCY → use for single-request interactive (BEST for iGPU)
```

### LLMPipeline configuration (Python)

```python
from openvino_genai import LLMPipeline

pipe = LLMPipeline(model_dir, device="GPU", config={
    "PERFORMANCE_HINT": "LATENCY",
    "KV_CACHE_PRECISION": "f16",
    "USE_MMAP": False,        # models are in RAM already
})
```

### Optimization findings (Intel Arc Xe2 128EU, 2x48GB DDR5-5600)

- **LATENCY hint is best for single-request** interactive API: ~13-21 tok/s for 7B INT4
- **THROUGHPUT hint** was slightly worse for single-request LLMPipeline (~11.8 tok/s) and in the OVMS mediapipe graph **can crash OVMS on long prompts** (Qwen3-4B/LFM observed) — keep `LATENCY`; only trial THROUGHPUT on a throwaway instance.
- **CPU fallback**: ~2.4 tok/s for 7B INT4 (5-8x slower than iGPU)
- **ContinuousBatchingPipeline does NOT give real parallelism** on iGPU — `step()` serializes. Use HTTP server for concurrency instead.
- **NUM_STREAMS=2 is rejected** by OpenVINO GenAI for GPU device
- **MAX_BATCH_SIZE is read-only** on GPU
- **KV cache f16** helps because iGPU uses shared system memory (DDR5) — bandwidth is the bottleneck
- **SDPA** and **dynamic quantization g32** are safe optimizations
- **Aggregate throughput DOES scale with real continuous batching**: OVMS measured 21.6 tok/s at n=1, ~41.5 at n=3, 87.6 at n=8, per-request latency flat. What does NOT scale is a hand-rolled server that serializes (`ContinuousBatchingPipeline.step()` or a `threading.Lock`), OR splitting requests across **two separate OVMS containers sharing the same iGPU** (cannot batch across processes, duplicates weights/KV cache, and measured 27% slower cold / 60% slower warm for 2 concurrent `Qwen3B-4B-int4-ov` requests). Match `--max_num_seqs` to the orchestrator's real concurrency (`--max_num_seqs 2` outperformed `4` for `n=4` warm on `Qwen3B-4B-int4-ov`).

### GPU compilation cache

OpenVINO compiles models to GPU-specific kernels on first load. This is slow:
- 3B model: ~14 seconds
- 7B model: 2-3 minutes
- 14B MoE: ~20 minutes

**Persist the compilation cache** with a Docker volume at `/tmp/ov_cache` (or set `OV_CACHE_DIR`). On restart, the cache is reused and load time drops dramatically (e.g. 3 models in 25 seconds vs 21 minutes cold).

### Multi-model preloading

Preload models sorted by size (smallest first) so the server can start serving small models while large ones compile:

```python
import os
models = ["qwen2.5-3b-int4-ov", "qwen2.5-7b-int4-ov", "qwen2.5-coder-7b-int4-ov"]
models_sorted = sorted(models, key=lambda m: os.path.getsize(f"/models/{m}/openvino_model.bin"))
```

Keep pipelines in a dict for reuse. Use threading.Lock per model for thread-safe generation.

### RAM budgeting

- INT4 model weights: ~0.5-0.6 GB per billion parameters
- KV cache + compilation artifacts: ~2-4 GB per loaded model
- Example: 4 dense models (3B + 7B + 7B + MoE 14B) = ~20 GB weights + ~16 GB overhead = ~36 GB total
- With 91 GB system RAM, 3-4 models fit comfortably with room for OS + other services

### Prompt budget decides TTFT (agentic / MCP clients)

In agentic use the prompt, not the model, sets TTFT — and the tool schemas are usually
most of it. Measured on this iGPU (Qwen3-30B-A3B int4): 43 MCP tools = 11 438 prompt
tokens = **95 s** before the first token; the same tool set trimmed to 9 tools with
capped descriptions = 2 821 tokens = **17-21 s**. Repeating the identical request is
0.8 s because OVMS reuses the prefix cache, so never judge from the warm second call.

Rules:
- Measure with `max_tokens:1` + the client's real `tools` payload and read
  `usage.prompt_tokens`; ~3.9 chars/token for JSON schemas lets you estimate first.
- Cap tool and parameter descriptions and cut the tool list to the ones the task needs
  (a filtering proxy in front of the MCP server is the client-agnostic way; see the
  reference below).
- The dynamic KV cache is sized from free VRAM at load: with another model resident in
  GTT it collapsed to ~100 MB (~11k tokens) and thrashed as soon as tool results came
  back. Unload the other model before serving the 30B.
- Never trust timings from a backend that just restarted or hung; check `dmesg` for
  `GPU HANG` / `context reset` first.

See **[mcp-tool-prompt-budget.md](references/mcp-tool-prompt-budget.md)**.

## OVMS: switching models at runtime (no container restart)

> Detalle completo en `references/ovms-switching-models-at-runtime-no-container-restart.md` (movido 2026-12-18, aligerado).
>
> OVMS (2026.4 tested) re-reads its config file on `POST /v1/config/reload`: models

## HTTP server pattern

Build an OpenAI-compatible FastAPI/uvicorn server wrapping LLMPipeline. Key endpoints:
- `POST /v1/chat/completions` — chat with `model` field selecting from preloaded pipelines
- `GET /v1/models` — list loaded models
- `GET /health` — status + loaded model list (useful for readiness checks)
- SSE streaming via `stream: true` parameter

Run with uvicorn. Note: **GPU compilation blocks the event loop** (synchronous, 98% CPU). Preload during startup before accepting requests. With `ov_cache` persisted, restart compilation is fast.

### Admin dashboard (LM Studio-style GUI)

A management GUI can be added to the existing server without replacing the tuned
backend. A single `admin_dashboard.py` defines a FastAPI `APIRouter` imported by
`server.py`, providing a SPA at `/admin` and management API under `/v1/admin/*`
(load/unload models, GPU monitoring via sysfs, system info, benchmarks, logs).
The existing tuning (LATENCY, KV f16, SDPA, LRU cache, NPU embeddings) is
preserved — the dashboard only adds control over the existing cache.

Key design lesson: the user wants charts that accumulate ALL history on screen
without scroll — bars shrink dynamically (`flex: 1 1 0; min-width: 1px`) rather
than using a rolling window or horizontal scroll.

See **[admin-dashboard.md](references/admin-dashboard.md)** for architecture
decisions, endpoint table, sysfs GPU monitoring paths, integration code, and
pitfalls.

## OVMS del stack (restaurado 2026-12-22, `ia-gpu-intel-openvino`, :8006)

El servicio vive en `~/produccion/ia-services-stack/docker-compose.yml` (imagen
`openvino/model_server:latest-gpu`, `/models` = `/mnt/data/modelos/openvino/ir`,
config `/models/servables.json`). Sirve mediapipe `Qwen3-4B-64k-int4-ov`, `Qwen3-1.7B-int4-ov` y
`LFM2.5-350M-int8-ov` en la iGPU Xe2 y por `model_config_list` los OCR
(`ocr-db-detect`, `ocr-parseq-rec`). Arrancar con `docker compose create` + `docker start`
(no `up -d` desde Hermes: lo bloquea el guard de procesos). Verificar `/v1/config`
(todos AVAILABLE) y una generación real; `/v1/models` solo lista `model_config_list`
hasta que los mediapipe terminan de inicializar.

Medido (Qwen3B-4B-int4-ov, 200 tok/req, temperature 0): n=1 14,7 tok/s; n=2 23,1;
n=4 42,5 agg (10,6 tok/s/req); tool-calling devuelve `finish_reason: tool_calls`
correcto con `--jinja`-style chat template de OVMS. Es un motor independiente de la
V100 y de la RX480 (`:8081`, 4 slots, 80 tok/s agg). En Hermes perfil `localai`:
proveedor `arc-ovms`, alias `arc-4b` (ctx 40960).

**Optimización OVMS/Arc**: la palanca medida es un modelo más pequeño del mismo
fabricante: `Qwen3-1.7B-int4-ov` (wrapper mediapipe con `chat_template.jinja` +
`graph.pbtxt` clonado de la 4B) da ~2,2× decode y ~1,8× concurrencia sobre la 4B.
`max_num_batched_tokens: 4096` va **solo** en LFM2.5-350M (corrige su crash con
prompts >~500 tok), no en Qwen (baja el decode); `max_num_seqs: 8` en Qwen es estable
pero sin mejora medible; `PERFORMANCE_HINT=THROUGHPUT` crashea. `auto` enruta ligeras
sin tools a `rx480-17` → `rx480` → `arc-17` (`Qwen3-1.7B-int4-ov` en OVMS, cap 8,
soft 4, ctx 32768) → `arc`; con tools o >16k sigue en V100. Detalle y A/B en
`references/intel-arc-tuning.md`; bench reproducible en `xukrutdonut/ovms-arc-bench`.

**Contexto máximo**: OVMS lo lee de `max_position_embeddings` del `config.json` del IR; no hay
opción de servidor para subirlo (editar el JSON no basta, requiere reexportar con YaRN/RoPE).
En disco: `Qwen3B-4B-int4-ov` 40 960, `Qwen3-30B-A3B-Instruct-2507-int4-ov` 262 144,
`LFM2.5-350M-int8-ov` 128 000. OVMS no expone MTP/DFlash/DSpark; para ~40 tok/s en iGPU
solo `LFM2.5-8B-A1B-int4-ov` (41-43 tok/s, penaliza por turno corto su reasoning) o aceptar
~21 tok/s del 30B. Detalle en `references/intel-arc-tuning.md`.

Uso como **backend de subagentes Hermes** (`delegate_task` desde otro perfil, p.ej.
`zotero`): el servidor anuncia 40.960 tokens y Hermes exige mínimo 64.000, así que hay
que añadir `model_overrides` (`custom` y `arc-ovms`) con `context_window: 65536` y
`compression_threshold_tokens: 20000` en el perfil — el override pasa el gate y el
techo de compresión evita desbordar los 40.960 reales. Funciona (verificado
`OK-ARC`), pero `Qwen3B-4B-int4-ov` tarda ~55 s en una tarea trivial por el thinking
del 4B; si el perfil tiene delegación por defecto a este backend conviene
`enable_thinking=false` o un modelo no-reasoning.

NPU: `npu-embeddings.service` (systemd --user, habilitado) sirve
`qwen3-embedding-0.6b-int4-ov` en :8012, forma estática 1×512, last-token pooling,
1024 d; ~0,7 s/texto y serializado (1 petición a la vez). No intercambiar vectores
con el embedding de OVMS (pooling CLS ≠ last-token). El `ov_cache` del contenedor
es volumen `ia-services-stack_ov_cache`: si se recrea, el primer arranque recompila.

NPU para grafos diminutos (un matmul, un MLP de control): compila y da paridad fp16
correcta, pero hay un **suelo de ~590 µs por inferencia** independiente del tamaño
(1×256 cuesta casi lo mismo que 64×1024), así que la NPU queda por detrás de CPU
(512 µs) y muy lejos de la iGPU (149 µs) para ese tamaño; y no hay kernels propios
posibles, solo grafos estáticos vía compilador de OpenVINO. Antes de portar algo a la
NPU, medir el tamaño del grafo y la latencia por llamada; ver
`references/npu-integration.md`. Para portar una etapa fp16 pequeña a la iGPU con
OpenVINO crudo (no GenAI) y para **higiene de benchmarks** en este host
(`OPENBLAS_NUM_THREADS=4`: con 16 hilos un matmul 64×1024 tarda 15–24 ms en vez de
0,68 ms; comprobar `uptime`/`pgrep -c cc1` antes de medir; carga de OVMS en la misma
iGPU multiplica por ~2,5 la etapa), ver `references/tiny-graph-acceleration.md`.

## Docker deployment

> Detalle completo en `references/docker-deployment.md` (movido 2026-12-18, aligerado).
>
> The current container uses `python:3.11-slim` as base (NOT `openvino/ubuntu24.10_runtime`).

## Benchmarking

> Detalle completo en `references/benchmarking.md` (movido 2026-12-18, aligerado).
>
> time curl -s http://localhost:8006/v1/chat/completions \

## Coding agents (pi / Zotero Agent) against OVMS

> Detalle completo en `references/coding-agents-pi-zotero-agent-against-ovms.md` (movido 2026-12-18, aligerado).
>
> OVMS speaks OpenAI-compatible chat on `http://127.0.0.1:8006/v1` (host port; `8000` inside the container), so a coding agent needs no plugin/bridge — just a provider block. In `~/.…

## Exposing OpenVino IR models in LM Studio Desktop

> Detalle completo en `references/exposing-openvino-ir-models-in-lm-studio-desktop.md` (movido 2026-12-18, aligerado).
>
> *LMLink does NOT support OpenVino IR models** — LM Studio only indexes GGUF

## Kernel and GRUB configuration for dual-GPU hosts

When documenting or troubleshooting the kernel/GPU configuration on a dual-GPU Intel+AMD host,
see **[dual-gpu-kernel-config.md](references/dual-gpu-kernel-config.md)** for the full
reference: GRUB parameters and rationale, module versions, render node mapping, kernel
config flags, firmware, graphics stack versions, and the actual running Docker compose
with all Level-Zero/SYCL environment variables.

Key points:
- `intel_iommu=off iommu=off` required for i915 + amdgpu coexistence
- `pcie_aspm=off` prevents RX480 PCIe bus timeouts
- `amdgpu.runpm=0` keeps RX480 awake (sleep/wake hangs on Ellesmere)
- Render nodes follow PCI bus order: renderD128=AMD, renderD129=Intel — always verify with `ls -la /dev/dri/by-path/`
- Container base image is now `python:3.11-slim` (not `openvino/ubuntu24.10_runtime`); Intel Compute Runtime installed from Intel apt repo

### Pitfall: git operations on NAS-mounted working trees

If the working directory is on a NAS mount (e.g. `/mnt/pi-nas/raid-hdd/...`), `git status`
and other git commands may hang (timeout exit 124) due to slow I/O. A hung git process leaves
a stale `.git/index.lock` that blocks all subsequent git operations. Fix:
```bash
rm -f .git/index.lock   # remove stale lock before retrying
```
Also: before committing, check `git diff --cached` for pre-staged changes from prior sessions
— a blanket `git add <file>` followed by `git commit` will sweep up anything already staged,
mixing unrelated deletions/additions into your commit.

## References

- **[npu-integration.md](references/npu-integration.md)** — Intel NPU (AI Boost) integration: driver/compiler libs for pip containers, fixed-shape rules, what does NOT compile (generative decoders, MoE), and the ~590 µs per-call launch floor that makes NPU slower than CPU on tiny graphs
- **[tiny-graph-acceleration.md](references/tiny-graph-acceleration.md)** — Porting a tiny fixed-shape fp16 stage (matmul/MLP) to the iGPU/NPU with raw OpenVINO: graph recipe, persistent buffers and 1-D/2-D view compatibility, device-choice table (iGPU vs NPU vs CPU incl. OVMS-contention numbers), and benchmark hygiene (OpenBLAS thread oversubscription, compile-storm load check, median/p95 over the whole window)
- **[zotero-rag-indexing-pipeline.md](references/zotero-rag-indexing-pipeline.md)** — Embedding-backed document index build: architecture, Hailo OCR fallback, large-document cost, and the vector-space parity check + client-concurrency rules that decide throughput (pair with `scripts/index-progress.py`, which reports Chroma chunks/items/rate/ETA without loading chromadb)
- **[igpu-speed-ceiling-and-backends.md](references/igpu-speed-ceiling-and-backends.md)** — "Can it go faster?": bandwidth-ceiling arithmetic, stack-currency checks, measured OV/OVMS/Vulkan/SYCL comparison, knobs proven neutral on MoE int4, and the llama.cpp SYCL env fix (pair with `scripts/bench-ov-genai.py` for TTFT/decode splits)
- **[mcp-tool-prompt-budget.md](references/mcp-tool-prompt-budget.md)** — Why TTFT explodes in agentic/MCP use: measuring prefill vs decode, token cost of tool schemas (43 tools = 11.4k tokens = 95 s), prefix-cache warm repeats, a filtering+compacting JSON-RPC proxy recipe, dynamic KV cache sizing under GTT pressure, and the GPU-hang check before any timing
- **[model-inventory-depuration.md](references/model-inventory-depuration.md)** — Safe OVMS model inventory and pruning: resolve actual mounts/config, confirm exact retention scope and consumers, distinguish chat models from embeddings, and verify the service after deletion
- **[multi-backend-benchmark.md](references/multi-backend-benchmark.md)** — Unified dual-GPU harness (`benchmark/bench_both_gpus.py`) on the host: invocation, per-model crash-retry pattern for a mid-run GPU hang, TTFT/tok-s metric definitions, model-name mapping across backends, RX480 Vulkan incompatibilities, and LM Studio auth/unload quirks
- **[dual-gpu-kernel-config.md](references/dual-gpu-kernel-config.md)** — Full kernel/GRUB/GPU configuration for khazad-dum: boot parameters, module params, render nodes, kernel config, firmware, Mesa/Vulkan versions, actual Docker compose with all env vars
- **[intel-arc-igpu-notes.md](references/intel-arc-igpu-notes.md)** — Session-specific details: conversion commands, server.py architecture, debugging path, Docker config, and performance measurements from khazad-dum host
- **[multi-backend-proxy-integration.md](references/multi-backend-proxy-integration.md)** — Integrating an LM Studio-native chat frontend (lm-chat) with OpenVINO GenAI: API format translation table, SSE event mapping, model routing by `-int4-ov` suffix, history reconstruction from DB, and pitfalls (thinking blocks, synthetic response_id, first-chunk null content). **Deprecated** — superseded by open-webui-multi-backend.md
- **[open-webui-multi-backend.md](references/open-webui-multi-backend.md)** — Open WebUI as unified frontend for multiple OpenAI-compatible GPU backends: validated docker-compose service, OPENAI_API_BASE_URLS syntax, ENABLE_PERSISTENT_CONFIG pitfall, verification commands, and migration from lm-chat
- **[lm-studio-plugin-bridge.md](references/lm-studio-plugin-bridge.md)** — Creating a custom LM Studio plugin to expose OpenVino IR models via OpenAI-compatible API proxy: plugin structure, file-by-file customization, build steps, lms dev registration, and UI configuration steps
- **[admin-dashboard.md](references/admin-dashboard.md)** — LM Studio-style management GUI for the OpenVINO GenAI server: SPA dashboard at /admin, management API (/v1/admin/*), sysfs GPU monitoring paths, chart design lessons, and integration into server.py via FastAPI router

## Intel Arc iGPU tuning / benchmarking (OVMS)

Profundidad de tuning y benchmarking en la iGPU Arc: bounds físicos del decode (TOPS trap), cómo medir las dos mitades, palancas que pagan vs no pagan (medidas), receta A/B con una segunda instancia OVMS sin tocar producción, números de referencia (Arrow Lake-H), modelos bimodales nativos no servibles por mediapipe, techo físicamente imposible >100 tok/s, RAM del host drenada por la iGPU (shmem) y cómo cargar el LLM cuando el check de RAM lo rechaza: `references/intel-arc-tuning.md`.

## Resources

- OpenVINO docs: https://docs.openvino.ai
- OpenVINO GenAI: https://github.com/openvinotoolkit/openvino.genai
- Optimum Intel: https://github.com/huggingface/optimum-intel
- NNCF (quantization): https://github.com/openvinotoolkit/nncf