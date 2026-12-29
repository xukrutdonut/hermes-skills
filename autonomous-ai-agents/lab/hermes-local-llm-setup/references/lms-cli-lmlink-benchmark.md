# Benchmarking via `lms` CLI + LMLink (Single Instance, Multi-GPU)

When LM Studio runs with LMLink enabled, a single instance can target
different GPUs by switching the "preferred device". This is simpler than
running two LM Studio instances on separate ports (the dual-port REST
approach in `scripts/benchmark-gpus.py`), and models loaded via `lms load`
appear in the GUI -- the user can watch them load and generate in real time.

## When to Use This Approach

- You have one LM Studio instance with two GPUs (e.g., Intel Arc + AMD RX480 via LMLink)
- The user wants to see model loading/inference in the GUI while you drive from CLI
- You want a quick sequential benchmark without managing two server ports
- The user said "deberia ver como los modelos se cargan y ejecutan en la gui aunque lo hagas por cli"

## Workflow

### 1. Discover LMLink devices

```bash
lms link list-devices 2>&1
```

Output includes device IDs and friendly names like:
- `Khazad-dum-AMD-eGPU` (3abd650fc8d981bcf7285190b95de317)
- Local Intel Arc (no LMLink device -- it's the default/local GPU)

### 2. Switch preferred device

```bash
# To RX480 (remote via LMLink)
lms link set-preferred-device <device_id>

# Back to Intel Arc (local)
lms link set-preferred-device local
# or simply omit -- the local GPU is the default when no LMLink device is selected
```

### 3. Load model on current preferred device

```bash
lms load <model-id> -c 4096 --gpu max -y
```

- `-c 4096` -- context length (reduce for faster benchmark, increase for real use)
- `--gpu max` -- offload all layers to GPU
- `-y` -- auto-confirm (non-interactive)

### 4. Benchmark generation

```bash
lms chat <model-id> -p "Escribe un parrafo breve sobre inteligencia artificial." --stats -y
```

- `--stats` prints tok/s, total time, token count
- `-y` auto-confirms the chat session

### 5. Unload before switching

```bash
lms unload <model-id>
```

Always unload before switching preferred device or loading the next model.
VRAM is freed and the next load targets the new device cleanly.

### 6. Full cycle per model per GPU

```bash
# Intel Arc (Local)
lms load llama-3.2-1b-instruct -c 4096 --gpu max -y
lms chat llama-3.2-1b-instruct -p "..." --stats -y
lms unload llama-3.2-1b-instruct

# Switch to RX480
lms link set-preferred-device <rx480_device_id>
lms load llama-3.2-1b-instruct -c 4096 --gpu max -y
lms chat llama-3.2-1b-instruct -p "..." --stats -y
lms unload llama-3.2-1b-instruct

# Switch back to Intel Arc for next model
lms link set-preferred-device local
```

## Benchmark Results (9 Sept 2026)

Hardware: Intel Arc Pro 130T (Local, shared system RAM) vs AMD RX480 8GB
(Vulkan, via LMLink). All models Q4_K_M, ctx=4096, gpu=max.

Prompt: "Escribe un parrafo breve sobre inteligencia artificial."

| Model              | Intel Arc (tok/s) | RX480 (tok/s) | Ratio RX480/Intel |
|--------------------|-------------------|---------------|-------------------|
| Llama-3.2-1B       | 20.57             | 84.16         | 4.1x              |
| Llama-3.2-3B       | 11.09             | 36.27         | 3.3x              |
| Qwen2.5-3B         | 6.95              | 35.98         | 5.2x              |
| Llama-3.1-8B       | 3.52              | 17.30         | 4.9x              |

The RX480 is 3-5x faster than the Intel Arc across all model sizes. The
Intel Arc's bottleneck is shared system RAM (no dedicated VRAM), while the
RX480 has 8GB dedicated GDDR5.

## Optimization Recommendations

When the user asks how to improve inference speed:

1. **More aggressive quantization** -- Q3_K_M or IQ3_XXS reduces model size
   ~20-30% with minimal quality loss on 3B+ models. Can give ~25% speedup.
2. **Reduce context** -- ctx=2048 instead of 4096 for benchmarks. Less KV
   cache = more VRAM for compute.
3. **Flash Attention** -- LM Studio GUI: Settings > Hardware > Enable Flash
   Attention. Reduces KV cache usage and accelerates prompt eval.
4. **Speculative decoding** -- `lms load` supports `--speculative-draft-mtp`.
   Use a small draft model (1B) to predict tokens for a larger model (8B).
   Can give 1.5-2x speedup on generation.
5. **Parallel slots** -- Default is parallel=4. For single requests, set
   parallel=1 to give all VRAM to one slot's KV cache.
6. **Intel Arc specific** -- The real fix for Intel Arc is using SYCL/OpenVINO
   backend instead of Vulkan (1.5-2x speedup). See
   `references/llama-sycl-docker-standalone.md` and
   `references/openvino-openarc-intel-arc.md`.

## Pitfalls

- **`lms chat --stats` output format varies by version** -- some versions
  print `tok/s` directly, others print `tokens/s` or `eval rate`. Parse
  loosely when scripting.
- **LMLink device must be connected before `set-preferred-device`** -- if the
  RX480 is in a hung/locked state, `lms load` will hang indefinitely. Check
  `lms link list-devices` first and verify the device shows as connected.
- **Same model name on both GPUs** -- `lms unload` unloads from the currently
  preferred device. If you forget to switch back, you'll unload from the wrong
  GPU. Always verify with `lms ps` before loading/unloading.
- **`--gpu max` on Intel Arc uses shared system RAM** -- the Intel Arc iGPU
  has no dedicated VRAM; it shares system RAM. `--gpu max` offloads all
  layers but they sit in system RAM, which is slower than the RX480's
  dedicated GDDR5.