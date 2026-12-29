# Integrating a SYCL-Compiled llama.cpp into LM Studio

How to make LM Studio use a custom SYCL/XPU backend for Intel Arc GPUs
instead of falling back to CPU or Vulkan. Learned from a real session
where the backend was compiled but LM Studio ignored it.

## Problem

LM Studio ships backends for CPU (avx2), CUDA, and Vulkan — but NOT for
Intel SYCL/XPU. You can compile llama.cpp with SYCL yourself, but LM Studio
won't automatically use it. Three separate issues must be fixed:

1. **`ONEAPI_DEVICE_SELECTOR=gpu` is invalid** — `setvars.sh` sets this
   but SYCL rejects it with "Incomplete selector!". The correct value is
   `level_zero:gpu`. Without this, the SYCL backend crashes with:
   `sycl::_V1::exception: No device of requested type available`

2. **Backend manifest missing `"gpu"` field** — Without a `"gpu"` section
   in `backend-manifest.json`, LM Studio treats the backend as CPU-only
   and passes `--n-gpu-layers 0` (no GPU offload).

3. **LM Studio overwrites `backend-preferences-v1.json`** — Even if you
   set the IPEX backend as preferred, LM Studio reverts to Vulkan on
   restart if it doesn't recognize the IPEX backend as a valid GPU.

## Solution: Wrapper in the Vulkan Backend

The most reliable approach is to replace the `llama-server` binary in the
Vulkan backend (which LM Studio already recognizes as GPU) with a wrapper
that redirects to the SYCL binary with the correct environment.

### Step 1: Locate the Backends

```bash
ls /home/arkantu/.lmstudio/extensions/backends/
# Look for: llama.cpp-linux-x86_64-vulkan-intelarc-1.0.0
# and:      llama.cpp-linux-x86_64-ipex-intelarc-1.0.0
```

### Step 2: Backup the Original Vulkan llama-server

```bash
cd /home/arkantu/.lmstudio/extensions/backends/llama.cpp-linux-x86_64-vulkan-intelarc-1.0.0/
mv llama-server llama-server.vulkan.orig
```

### Step 3: Create the Wrapper

```bash
#!/bin/bash
# Wrapper: redirects Vulkan backend to SYCL binary with correct env
DIR="$(cd "$(dirname "$0")" && pwd)"
SYCL_DIR="/home/arkantu/.lmstudio/extensions/backends/llama.cpp-linux-x86_64-ipex-intelarc-1.0.0"

# Source OneAPI if not already loaded
if [ -z "$CMPLR_ROOT" ]; then
    source /opt/intel/oneapi/setvars.sh --force 2>/dev/null
fi

# CRITICAL: "gpu" alone is invalid, must be "level_zero:gpu"
export ONEAPI_DEVICE_SELECTOR="level_zero:gpu"

# Use SYCL libraries from the IPEX backend
export LD_LIBRARY_PATH="$SYCL_DIR:$LD_LIBRARY_PATH"

exec "$SYCL_DIR/llama-server.real" "$@"
```

Make it executable: `chmod +x llama-server`

### Step 4: Fix the IPEX Backend Manifest

The IPEX backend's `backend-manifest.json` must have a unique name and a
`"gpu"` field, otherwise LM Studio ignores it:

```json
{
    "name": "llama.cpp-linux-x86_64-ipex-intelarc",
    "gpu": {
        "make": "Intel",
        "framework": "SYCL"
    },
    ...
}
```

Also add `libggml-sycl.so.0` to `engine-protocol-server-artifacts.json`
in the `files` array so LM Studio knows it exists.

### Step 5: Also Wrap the IPEX Backend's llama-server

In case LM Studio does select the IPEX backend directly, it still needs
the environment fix:

```bash
cd /home/arkantu/.lmstudio/extensions/backends/llama.cpp-linux-x86_64-ipex-intelarc-1.0.0/
mv llama-server llama-server.real
# Create the same wrapper as above (pointing to llama-server.real)
chmod +x llama-server
```

### Step 6: Restart LM Studio

```bash
pkill -9 -f "lm-studio"
pkill -9 -f "llama-server"
# Wait, then relaunch
```

## Verification

### Check the process is using SYCL

```bash
ps aux | grep "llama-server" | grep -v grep
# Should show: llama-server.real ... --n-gpu-layers 999999
# (999999 = full GPU offload, 0 = CPU only)
```

### Check the environment is correct

```bash
PID=$(ps aux | grep "llama-server.real" | grep -v grep | awk '{print $2}')
cat /proc/$PID/environ | tr '\0' '\n' | grep ONEAPI_DEVICE_SELECTOR
# Should show: ONEAPI_DEVICE_SELECTOR=level_zero:gpu
```

### Confirm SYCL operations in logs

```bash
tail -100 /home/arkantu/.lmstudio/server-logs/2026-08/*.log | grep SYCL
# Should show: [SYCL][OP] call ggml_sycl_mul_mat, ggml_sycl_rope, etc.
```

### Check GPU utilization

```bash
intel_gpu_top -o -
# RCS column should show activity (>0%) during inference
```

### Benchmark comparison

| Mode | tok/s (Qwen2.5-3B) | Notes |
|------|---------------------|-------|
| CPU only (avx2, n-gpu-layers 0) | 5.3 | 6 threads |
| SYCL with level_zero:gpu | 16-21 | Full offload |
| Vulkan (original backend) | 15-20 | For comparison |

## Key Files

| File | Purpose |
|------|---------|
| `~/.lmstudio/extensions/backends/<backend>/backend-manifest.json` | Backend identity, GPU capability declaration |
| `~/.lmstudio/extensions/backends/<backend>/engine-protocol-server-artifacts.json` | Lists all shared libraries the backend needs |
| `~/.lmstudio/extensions/backends/<backend>/display-data.json` | Display name shown in LM Studio UI |
| `~/.lmstudio/.internal/backend-preferences-v1.json` | Which backend LM Studio selects (auto-overwritten) |
| `~/.lmstudio/.internal/user-concrete-model-default-config/<path>/<model>.gguf.json` | Per-model load config (offloadRatio, threads) |

## Pitfalls

1. **`ONEAPI_DEVICE_SELECTOR=gpu` crashes SYCL** — Always use
   `level_zero:gpu`. The bare `gpu` value set by `setvars.sh` is invalid
   for the Level-Zero backend.

2. **LM Studio overwrites backend-preferences-v1.json on startup** —
   Don't rely on editing this file alone. The wrapper approach on the
   Vulkan backend is more reliable because LM Studio always recognizes
   Vulkan as a GPU backend.

3. **Stale processes from previous sessions** — Always `pkill -9
   llama-server` before restarting LM Studio. Old processes on old
   ports linger and confuse diagnostics.

4. **`libggml-sycl.so.0` not in artifacts list** — If the SYCL shared
   library isn't listed in `engine-protocol-server-artifacts.json`, LM
   Studio may not load it properly. Add it explicitly.

5. **Backend manifest name collision** — If the IPEX backend's
   `backend-manifest.json` has the same `"name"` as the CPU backend
   (`llama.cpp-linux-x86_64-avx2`), LM Studio treats them as duplicates
   and only loads one. Give it a unique name.