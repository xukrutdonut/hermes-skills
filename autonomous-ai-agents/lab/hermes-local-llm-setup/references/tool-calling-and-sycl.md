# Tool Calling, Context Limits, and Intel Arc SYCL

Session-learned details for configuring Hermes with local LM Studio instances.

## Tool Calling Test Script

```bash
#!/bin/bash
# Test tool calling on a model via LM Studio API
PORT=5678
MODEL="$1"

curl -s http://127.0.0.1:$PORT/api/v0/chat/completions \
  -H "Content-Type: application/json" \
  -d "{
    \"model\": \"$MODEL\",
    \"messages\": [{\"role\": \"user\", \"content\": \"List files in /tmp using the run_command tool\"}],
    \"tools\": [{\"type\": \"function\", \"function\": {\"name\": \"run_command\", \"description\": \"Run a shell command\", \"parameters\": {\"type\": \"object\", \"properties\": {\"command\": {\"type\": \"string\"}}, \"required\": [\"command\"]}}}],
    \"tool_choice\": \"auto\",
    \"max_tokens\": 200
  }" | grep -oE '"finish_reason": "[^"]*"|"content": "[^"]*"|"tool_calls"'
```

### Known results (LM Studio IPEX/SYCL, Q4_K_M, Intel Arc iGPU, port 5678)

| Model | Tool Calling | tok/s | finish_reason | Notes |
|-------|-------------|-------|---------------|-------|
| ministral-8b-instruct-2410 | YES | 11.4 | tool_calls | Perfect, 200 tokens enough |
| qwen2.5-7b-instruct | YES | 12.1 | tool_calls | Perfect, 200 tokens enough |
| qwen2.5-3b-instruct | YES | 20.9 | tool_calls | Perfect, 200 tokens enough |
| llama-3.1-8b-instruct | YES | 11.9 | tool_calls | Perfect, 200 tokens enough |
| hermes-3-llama-3.2-3b | YES | 21.0 | length | Needs 500 max_tokens |
| llama-3.2-1b-instruct | YES | 47.1 | length | Needs 500 max_tokens |
| qwen2.5-coder-7b-instruct | YES | 11.9 | stop | Needs direct prompt (tends to answer without tool_call at 200 tokens) |

All 7 models tested support tool calling. Earlier results showing most models
as NO were from a different session with Vulkan backend and different server
config. With IPEX/SYCL backend and proper `lms load --gpu max -c 8192`, all
models produce correct `tool_calls` in OpenAI format.

### Previous results (Vulkan backend, AMD RX480, port 1235)

| Model | Tool Calling | tok/s AMD | tok/s Intel |
|-------|-------------|-----------|-------------|
| ministral-8b-instruct-2410 | YES | 24.2 | timeout |
| hermes-3-llama-3.2-3b | NO | 11.9 | 9.4 |
| qwen2.5-coder-7b-instruct | NO (XML) | 11.3 | 3.6 |
| meta-llama-3.1-8b-instruct | NO | 10.4 | 3.2 |

The difference may be due to model quantization, server version, or backend
affecting token generation patterns. Always re-test when changing backends.

## Context Length: Config vs Reality

Setting `model.context_length: 65536` in config.yaml tells Hermes to assume 64K.
But if LM Studio loaded the model with `--ctx-size 8192`, the server rejects
requests > 8192 tokens:

```
Engine protocol predict request returned 400:
request (22570 tokens) exceeds the available context size (8192 tokens)
```

The Hermes system prompt alone is ~22,000 tokens. If the server's real context
is 8192, no config.yaml setting helps. You MUST increase context in the server
itself:
- **LM Studio GUI**: model load settings → Context Length → 65536
- **LM Studio CLI**: `lms load --gpu max -c 65536 -y <model>`
- **llama-server**: `--ctx-size 65536`

If the GPU can't handle 64K (iGPU sharing system RAM, < 8GB VRAM), use a cloud
model instead.

### SYCL/IPEX context limitation

On Intel Arc iGPU with SYCL backend, the model loads fine with 32K context
but crashes (SIGSEGV) during prefill of prompts > ~766 tokens. This makes
the IPEX/SYCL backend unsuitable for Hermes's ~22K token system prompt.
See `references/lm-studio-sycl-docker-llmster.md` for full details.

## Intel Arc SYCL: Diagnostic and Fix

### Symptom: Intel Arc iGPU slower than AMD RX 480

Intel Arc Pro 130T (iGPU, Arrow Lake) was 3x slower than AMD RX 480 (dGPU, 8GB
VRAM). Root cause: the llama.cpp build at `/opt/llama-cpp-intel-arc/` was
compiled with `GGML_SYCL:BOOL=OFF` — only CPU and Vulkan backends were built.

### Diagnostic steps

1. Check running process for `--n-gpu-layers`:
```bash
ps aux | grep "ipex-intelarc" | grep -v grep
# If --n-gpu-layers 0, the model is running on CPU only
```

2. Check the CMakeCache for SYCL:
```bash
grep GGML_SYCL /opt/llama-cpp-intel-arc/build/CMakeCache.txt
# GGML_SYCL:BOOL=OFF means SYCL was not compiled
```

3. Check if libggml-sycl.so exists:
```bash
find /opt/llama-cpp-intel-arc/build/ -name "libggml-sycl*"
# If nothing found, SYCL backend was not built
```

4. Check ldd for SYCL/Level-Zero linkage:
```bash
ldd /opt/llama-cpp-intel-arc/build/bin/libggml.so.0 | grep -i "sycl\|level"
# If only Vulkan shows up, no SYCL
```

5. Check SYCL env vars in the process:
```bash
PID=$(ps aux | grep "ipex-intelarc" | grep -v grep | awk '{print $2}')
cat /proc/$PID/environ | tr '\0' '\n' | grep -i "sycl\|oneapi"
# SYCL_DEVICE_FILTER=level_zero:gpu:0 should be present
```

### Fix: Recompile with SYCL

Requires Intel OneAPI (DPC++/C++ compiler + MKL):

```bash
# 1. Add OneAPI repository
wget -qO- https://repositories.intel.com/gpu/intel-graphics.key | \
  sudo gpg --dearmor --yes --output /usr/share/keyrings/intel-oneapi.gpg
echo "deb [signed-by=/usr/share/keyrings/intel-oneapi.gpg] https://apt.repos.intel.com/oneapi all main" | \
  sudo tee /etc/apt/sources.list.d/oneAPI.list
sudo apt update

# 2. Install OneAPI
sudo apt install -y intel-oneapi-dpcpp-cpp-2025.1 intel-oneapi-mkl-devel-2025.1

# 3. Recompile
source /opt/intel/oneapi/setvars.sh --force
cd /opt/llama-cpp-intel-arc
rm -rf build_sycl && mkdir build_sycl && cd build_sycl
cmake .. \
  -DGGML_SYCL=ON \
  -DGGML_SYCL_DNN=ON \
  -DGGML_VULKAN=OFF \
  -DGGML_OPENCL=OFF \
  -DGGML_CUDA=OFF \
  -DCMAKE_C_COMPILER=icx \
  -DCMAKE_CXX_COMPILER=icpx \
  -DCMAKE_BUILD_TYPE=Release \
  -DLLAMA_CURL=OFF \
  -DGGML_NATIVE=ON
cmake --build . --config Release -j$(nproc)

# 4. Verify
source /opt/intel/oneapi/setvars.sh --force
ls bin/libggml-sycl.so*  # should exist
sycl-ls                  # should list Intel GPU
```

### Why Intel Arc iGPU is slower than AMD RX 480 dGPU

Even with SYCL, the Intel Arc Pro 130T is an **integrated GPU** sharing system
RAM (no dedicated VRAM), while the AMD RX 480 has 8GB dedicated GDDR5. The
memory bandwidth difference is fundamental:
- iGPU: shares DDR5 system RAM (~50-80 GB/s)
- dGPU: dedicated GDDR5 (~256 GB/s)

SYCL compilation closes the software gap but cannot overcome the hardware
bandwidth difference. Expect Intel Arc iGPU to be 2-3x slower than a dGPU with
dedicated VRAM even after SYCL is properly enabled.

## Benchmarking Script

```python
import json, time, urllib.request

def quick_bench(port, model, label, prompt="Escribe 100 palabras sobre IA."):
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 150,
        "temperature": 0.7,
    }).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=payload, headers={"Content-Type": "application/json"}, method="POST")
    start = time.time()
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read())
    elapsed = time.time() - start
    ct = data.get("usage", {}).get("completion_tokens", 0)
    tps = ct / elapsed if elapsed > 0 else 0
    print(f"{label:40s} {elapsed:5.1f}s  {tps:5.1f} tok/s")
    return tps
```

< 3 tok/s = too slow for interactive use. > 10 tok/s = acceptable.