# Verifying GPU vs CPU Inference in OpenVINO GenAI

Diagnostic recipe for when CPU usage is high and you need to determine
whether inference is actually running on the Intel iGPU or falling back
to CPU. Developed on khazad-dum (Intel Arc Xe2 128EU, i915, 16 cores).

## The scenario

User reports "models run on CPU, or at least make excessive use of CPU."
`top` shows 900%+ CPU from `optimum+` processes. Initial assumption:
OpenVINO is not using the GPU.

## Root causes found (September 2026)

### Cause 1: optimum-cli export (model conversion, NOT inference)

NNCF INT4 quantization via `optimum-cli export openvino` is CPU-only by
design. It saturates all cores (900%+ CPU on a 16-core system). The
process name shows as `optimum+` in `top`.

Detection:
```bash
ps aux | grep optimum-cli | grep -v grep
# If output contains "export openvino" → it's conversion, not inference
```

The inference server (uvicorn process) was only at 16% CPU. The 900%
CPU was entirely from two concurrent `optimum-cli export` jobs
quantizing gemma-3-4b-it.

Fix: kill the conversion processes if they're blocking the system:
```bash
sudo kill -9 <pid>  # from host, not docker exec (container PID namespace)
```

### Cause 2: LRU cache thrashing

With MAX_CACHED_MODELS=3 and 10+ models available, each request for a
non-cached model triggers eviction + reload. Reload times escalate:

| Cycle | Model | Load time |
|---|---|---|
| 1st | qwen2.5-7b | 14.5s |
| 2nd | qwen2.5-7b (after eviction) | 59.8s |

The reload causes CPU spikes (GPU compilation + model loading) that look
like CPU inference but are actually GPU compilation overhead.

Server log pattern:
```
Evicting LRU model: qwen2.5-7b (size=3)
Cargando modelo en GPU: qwen2.5-coder-7b-instruct-int4-ov
```

Fix: increase MAX_CACHED_MODELS, remove unused models, or pin frequently
used models via PRELOAD_MEANS.

## Verification technique: intel_gpu_top during active inference

The definitive test. Fire a long inference request and monitor the GPU
concurrently.

### Step 1: Send a long inference request

```bash
curl -s http://localhost:8006/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen2.5-7b-instruct-int4-ov",
       "messages":[{"role":"user","content":"Write a 5-paragraph essay about computing history"}],
       "max_tokens":300}' &
```

Use max_tokens=300+ to ensure sustained GPU work for several seconds.

### Step 2: Monitor GPU with intel_gpu_top

```bash
timeout 10 intel_gpu_top -J -s 500
```

Parse the JSON output. Key indicators:

| Metric | Idle | During GPU inference |
|---|---|---|
| RC6 (idle %) | 70-80% | 0% |
| GT frequency | ~76 MHz | 1800+ MHz |
| GPU power | ~0.1W | 8-10W |
| Render busy | 0% | 10-20% (low is normal) |

**Important**: Render busy of only 10-20% is NORMAL for INT4 inference
on Xe2. The iGPU does most computation via compute engines, not the 3D
renderer. Low render busy does NOT mean the GPU isn't being used.

### Step 3: Check sysfs frequency (alternative to intel_gpu_top)

```bash
# Intel iGPU frequency (i915)
cat /sys/class/drm/card0/gt/gt0/rps_cur_freq_mhz
# Idle: ~76-2350, Active: 1800+

# AMD GPU busy (amdgpu only — does NOT exist on i915)
cat /sys/class/drm/card1/device/gpu_busy_percent
```

Note: `gpu_busy_percent` exists on amdgpu but NOT on i915. Don't look
for it on Intel.

### Step 4: Verify OpenVINO detects the GPU

```bash
docker exec <container> bash -c 'source /opt/intel/oneapi/setvars.sh 2>/dev/null; python3 -c "
import openvino as ov
c = ov.Core()
print(c.available_devices)
for d in c.available_devices:
    print(f"  {d}: {c.get_property(d, \"DEVICE_TYPE\")}")
"'
```

Expected output:
```
['CPU', 'GPU', 'NPU']
  CPU: <DeviceType.CPU: ...>
  GPU: <DeviceType.INTEGRATED: ...>
  NPU: <DeviceType.INTEGRATED: ...>
```

If only ['CPU'] appears, the GPU isn't accessible. Check:
- `/dev/dri/` mounted in container
- Device permissions (container user can read/write renderD*)
- `ONEAPI_DEVICE_SELECTOR=level_zero:*` env var set

### Step 5: Differentiate conversion vs inference processes

```bash
# Conversion (CPU-only, 900% CPU, expected)
ps aux | grep optimum-cli | grep -v grep

# Inference server (should be 15-20% CPU)
ps aux | grep uvicorn | grep -v grep
```

If the 900% CPU process is `optimum-cli export openvino`, it's model
conversion — not inference on CPU. The inference server itself should
show low CPU usage (15-20%) when serving from GPU.