# Intel NPU (AI Boost) Integration — Session Detail

Session-specific details from integrating Intel Meteor Lake NPU 3720 into the
`intel-gemma4-optimum` OpenVINO GenAI container on khazad-dum host.

## Hardware

- NPU: Intel AI Boost (Meteor Lake), platform 3720
- PCI: 00:0b.0
- Device: /dev/accel/accel0
- Firmware: vpu_37xx in /lib/firmware/intel/vpu/ (host)
- Host OS detects NPU fine with OpenVINO pip (python3.14)

## The core problem

OpenVINO 2026.3 installed via pip in a `python:3.11-slim` container does NOT
ship the NPU compiler plugin. The `libopenvino_intel_npu_plugin.so` that
ships with openvino is a frontend stub — it can't compile or run models on
the NPU without the **compiler** libs from the Intel NPU driver stack.

The host's snap `intel-npu-driver` package contains all the needed libs.

**Exception — the official OVMS image needs none of this.** `openvino/model_server:latest-gpu`
carries the full NPU compiler stack in its own `/lib/x86_64-linux-gnu`
(`libopenvino_intel_npu_compiler_loader.so`, `libopenvino_intel_npu_compiler.so`,
`libze_intel_npu.so.1` — verified with `docker exec <c> ldconfig -p | grep npu`). So an
embedding model can be served on the NPU by the SAME fused OVMS container that does the
LLMs: just register it in `servables.json` `model_config_list` with
`"target_device": "NPU"` and a fixed shape, map `/dev/accel/accel0` (already in the
compose), set `NPU_PLATFORM=3720`. The snap-libs dance below is only for pip-built
OpenVINO containers, never for the OVMS binary image.

## Solution: copy snap libs into the container

### Step 1 — Extract libs from the snap

```bash
# Find the snap on the host
ls /snap/intel-npu-driver/current/usr/lib/x86_64-linux-gnu/

# Copy the key libs (146MB total)
mkdir -p npu-drivers/
cp /snap/intel-npu-driver/current/usr/lib/x86_64-linux-gnu/libopenvino_intel_npu_compiler_loader.so npu-drivers/
cp /snap/intel-npu-driver/current/usr/lib/x86_64-linux-gnu/libopenvino_intel_npu_compiler.so npu-drivers/
cp /snap/intel-npu-driver/current/usr/lib/x86_64-linux-gnu/libze_intel_npu.so* npu-drivers/
cp /snap/intel-npu-driver/current/usr/lib/x86_64-linux-gnu/libze_loader.so* npu-drivers/
cp /snap/intel-npu-driver/current/usr/lib/x86_64-linux-gnu/libze_tracing_layer.so* npu-drivers/
```

### Step 2 — Dockerfile: COPY libs into openvino/libs

```dockerfile
# Copy NPU driver libs from snap into OpenVINO's plugin directory
COPY npu-drivers/ /usr/local/lib/python3.11/site-packages/openvino/libs/
```

The libs must land in `openvino/libs/` because that's where OpenVINO's plugin
loader searches for `libopenvino_intel_npu_*.so`.

### Step 3 — docker-compose: device + env

```yaml
services:
  intel-gemma4-optimum:
    devices:
      - /dev/dri:/dev/dri
      - /dev/accel/accel0:/dev/accel/accel0
    environment:
      - NPU_PLATFORM=3720
    group_add:
      - 992   # render group (adjust to host: stat -c %g /dev/accel/accel0)
```

### Step 4 — entrypoint.sh: env vars

```bash
export NPU_PLATFORM=${NPU_PLATFORM:-3720}
export LD_LIBRARY_PATH=/usr/local/lib/python3.11/site-packages/openvino/libs:$LD_LIBRARY_PATH
```

## Critical pitfalls (all confirmed by experience)

### 1. Level-Zero version mismatch (zeInit error 0x78000002)

The compute-runtime apt package installs `libze_tracing_layer.so.1` v1.20.6.
The snap's `libze_loader.so` is v1.28.2. These are **incompatible** —
`zeInit` returns `ZE_RESULT_ERROR_UNINITIALIZED` (0x78000002) and
`zeDriverGet` returns 0 drivers.

**Fix**: The snap's `libze_tracing_layer.so.1` (v1.28.2) must REPLACE the
apt-installed one. Copying all snap libs into `openvino/libs/` and ensuring
`LD_LIBRARY_PATH` prioritizes that directory fixes this.

### 2. NPU_PLATFORM must be set explicitly

Without `NPU_PLATFORM=3720`, OpenVINO tries `AUTO_DETECT` and fails with
"Unsupported platform: 'AUTO_DETECT'". The NPU cannot auto-detect its
platform in a container.

### 3. NPU does NOT support dynamic shapes

Models with dynamic sequence length (e.g. embedding models exported with
`{-1, -1}` input shape) fail with "Dynamic shapes are not supported".

**Fix**: Reshape the model to fixed `[1, 128]` (batch=1, seq_len=128) before
compiling:

```python
import openvino as ov
core = ov.Core()
model = core.read_model("/path/to/openvino_model.xml")
input_key = model.input(0).get_any_name()
model.reshape({input_key: ov.Shape([1, 128])})
core.save_model(model, "/tmp/fixed/openvino_model.xml")
```

### 4. SIGBUS (exit 135) when saving models to NAS

`ov.save_model()` (or `core.save_model()`) writing to a NAS mount causes
SIGBUS because mmap of the .bin file on the network filesystem crashes.

**Fix**: Always save to tmpfs (`/tmp` inside the container) first, then
copy the result to the NAS:

```bash
# Inside container: reshape + save to /tmp (tmpfs)
docker exec intel-gemma4-optimum python3 -c "
import openvino as ov
core = ov.Core()
m = core.read_model('/models/.openvino-ir/all-MiniLM-L6-v2-ov/openvino_model.xml')
m.reshape({m.input(0).get_any_name(): ov.Shape([1, 128])})
core.save_model(m, '/tmp/minilm-fixed/openvino_model.xml')
"
# Then copy out
docker cp intel-gemma4-optimum:/tmp/minilm-fixed/ /path/on/host/
```

### 5. OpenVINO auto-detects wrong frontend for IR models

When a model directory contains both OpenVINO IR files (`openvino_model.xml`)
and HuggingFace/transformers files (`config.json`, `tokenizer.json`, etc.),
`core.read_model(directory_path)` may try the TensorFlow frontend and fail
with "Could not open saved_model.pb".

**Fix**: Always pass the explicit `.xml` path, not the directory:

```python
model = core.read_model(os.path.join(model_path, "openvino_model.xml"))
```

### 6. openvino_tokenizers has no load_tokenizer in 2026.3

The `load_tokenizer` function does not exist in `openvino_tokenizers` 2026.3.
The OV tokenizer .xml files are for LLM pipeline internals, not standalone use.

**Fix**: Use `transformers.AutoTokenizer` for tokenization, then pass
numpy tensors to the OpenVINO model:

```python
from transformers import AutoTokenizer
tokenizer = AutoTokenizer.from_pretrained(model_path)
inputs = tokenizer(text, padding="max_length", max_length=128,
                   truncation=True, return_tensors="np")
```

### 7. NAS volume mount caching — container sees stale server.py

When server.py is bind-mounted from a NAS path, `docker restart` is needed
for the container to pick up changes. The file appears unchanged inside the
container even after the host file is modified, until the container restarts.

## Embedding model setup (all-MiniLM-L6-v2)

### Conversion

```bash
docker exec intel-gemma4-optimum optimum-cli export openvino \
  --model sentence-transformers/all-MiniLM-L6-v2 \
  /models/.openvino-ir/all-MiniLM-L6-v2-ov
```

Output: ~89MB (openvino_model.xml + openvino_model.bin + tokenizer files).

### Reshape for NPU

See pitfall #3 above. Reshape to [1, 128] in /tmp, then copy to NAS.

### Embedding extraction code

```python
import openvino as ov
import numpy as np
from transformers import AutoTokenizer

# Load
core = ov.Core()
model = core.read_model(os.path.join(path, "openvino_model.xml"))
compiled = core.compile_model(model, "NPU", {"NPU_PLATFORM": "3720"})
tokenizer = AutoTokenizer.from_pretrained(path)

# Infer (one text at a time — batch=1 fixed)
inputs = tokenizer(text, padding="max_length", max_length=128,
                   truncation=True, return_tensors="np")
result = compiled({input_key: inputs["input_ids"]})
# Mean pooling over non-pad tokens
token_embeddings = result[compiled.output(0)]
mask = inputs["attention_mask"].astype(bool)
masked = token_embeddings * mask[..., None]
embeddings = masked.sum(axis=1) / mask.sum(axis=1, keepdims=True)
# L2 normalize
embeddings = embeddings / np.linalg.norm(embeddings, axis=1, keepdims=True)
```

## NPU performance

| Metric | Value |
|---|---|
| Device | Intel NPU 3720 (Meteor Lake) |
| Model | all-MiniLM-L6-v2 (22.7M params, 384 dim) |
| Compilation time | 0.66s (first load) |
| Inference latency | 11ms avg, 12.4ms P95 |
| Output dimensions | 384 (correct for MiniLM-L6) |
| Batch size | 1 (fixed, NPU doesn't support dynamic) |

## Verification commands

```bash
# Check NPU is visible
docker exec intel-gemma4-optimum bash -c \
  "LD_LIBRARY_PATH=/usr/local/lib/python3.11/site-packages/openvino/libs:\$LD_LIBRARY_PATH \
   NPU_PLATFORM=3720 python3 -c 'import openvino as ov; print(ov.Core().available_devices)'"
# Expected: ['CPU', 'GPU', 'NPU']

# Test embeddings endpoint
curl -s http://localhost:8006/v1/embeddings \
  -H "Content-Type: application/json" \
  -d '{"model":"all-MiniLM-L6-v2","input":"Hello world"}'
# Expected: {"data":[{"embedding":[...384 floats...],...}],...}
```

## What does NOT work on NPU

- Dynamic shapes (any dimension that's not fixed at compile time)
- MoE models (too many small expert matrices, same issue as iGPU)
- Large LLMs (NPU is for small models: embeddings, tiny classifiers, etc.)
- Batch > 1 (must process one input at a time)
- Models exported with `optimum-cli` without explicit shape pinning
- **Generative (autoregressive) LLM decoders do not compile, even fully static.** Confirmed
  on Intel AI Boost (Core Ultra 200, subdevice 0x7270): a Qwen3Guard `text-generation-with-past`
  export reshaped to fixed shapes is rejected by the vcl compiler in SILENCE
  (`vclAllocatedExecutableCreate4` / `ZE_RESULT_ERROR_INVALID_ARGUMENT`, empty compiler message),
  and `openvino_genai.LLMPipeline("NPU")` segfaults. There is no config that fixes it — the vcl
  compiler gives no reason. The NPU is a **one-forward-pass accelerator**: ms-speed encoders,
  embeddings, and classifiers, not autoregressive generation.

Rule when a task demands a guardrail/moderation model on this NPU: do NOT pick a generative
variant (Qwen3Guard-**Gen**). Pick a **classification-head** variant that emits its verdict in a
single forward pass — e.g. Qwen3Guard-**Stream**, whose per-token safety head scores the input
like the embedding model that already runs on the NPU. Match the workload to the accelerator;
reserve generative guards for a KV-cached LLM runtime on a real GPU.

## Latency floor: NPU is launch-bound, not compute-bound

Measured on Khazad-dum (Core Ultra 9 285H, AI Boost PCI 8086:7d1d, OpenVINO 2026.3/4,
`available_devices=[CPU, GPU, NPU]`), a standalone fp16 MatMul+ReLU graph compiled with
`core.compile_model(model, "NPU")` and benchmarked with `req.infer([x])` in a warm loop:

| Graph | NPU | CPU (OV) | GPU (OV) |
|---|---:|---:|---:|
| 64×1024 × 1024×1024 fp16 | 634 µs (LATENCY hint; ~1000 µs default) | 512 µs | 149 µs |
| 1×256 × 256×256 fp16 tile | 598 µs | 33 µs | — |

- **A ~590 µs per-call floor sits on NPU regardless of tensor size** (the 1×256 tile
  costs almost the same as the 64×1024 one). NPU only wins for models whose compute per
  call is well above ~1 ms; for tiny controllers/classifiers (one 1024×1024 layer, a
  matvec, a small MLP) CPU or the iGPU is faster. `PERFORMANCE_HINT=LATENCY` was the best
  of the tried configs; `NPU_COMPILER_TYPE=DRIVER` and `PERFORMANCE_HINT=THROUGHPUT` were
  worse, and 4 pipelined async requests gave ~720 µs/call — overhead is in the graph
  launch, not queuing.
- NPU compile of a tiny graph is ~0.1 s once the compiler cache is warm (first compile of
  a new graph ~2 s); `FULL_DEVICE_NAME` = `Intel(R) AI Boost`,
  `OPTIMIZATION_CAPABILITIES` = `[FP16, INT8, EXPORT_IMPORT]`.
- **The Intel NPU has no user-kernel path**: only the OpenVINO graph compiler produces an
  executable (static shapes, fp16/int8). Level Zero exposes no VPU compute ISA, so porting
  a custom accelerator runtime (e.g. Apple ANE via libane/ANEC program submission) to the
  NPU means rewriting the workload as an OpenVINO IR graph, and anything requiring dynamic
  shapes, GGUF quantisation or per-layer LLM execution is out of scope.
- Parity check for a ported layer: run the OV fp16 graph on NPU and compare against the
  float32 NumPy reference with the same fp16-rounded weights; relative max error ~5e-4 is
  expected for a 1024-wide matmul (same as CPU/GPU OV output).

## Files modified

- Dockerfile: `COPY npu-drivers/` into `openvino/libs/`
- docker-compose.yml: `/dev/accel/accel0` device, `NPU_PLATFORM=3720`, `group_add: 992`
- entrypoint.sh: `LD_LIBRARY_PATH` + `NPU_PLATFORM` exports
- server.py v2.2.0: `/v1/embeddings` endpoint with NPU + CPU fallback