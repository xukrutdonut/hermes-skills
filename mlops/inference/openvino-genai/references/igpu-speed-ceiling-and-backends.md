# iGPU speed ceiling and alternative backends (Arc 140T / Arrow Lake-H, DDR5-5600)

Use when asked "can inference go faster", "other drivers", "what about the NPU / the 100 TOPS",
or after any change that claims a speedup. Answer with arithmetic plus a measured backend
comparison BEFORE touching drivers: on this class of machine the stack is normally already
current and the ceiling is shared-memory bandwidth.

## 1. Size the ceiling before benchmarking

```
active_weight_bytes_per_token = active_params * bytes_per_weight   # int4 ~0.5-0.56 B/param
achieved_GB/s                 = active_weight_bytes_per_token * tok_per_s
```

- DDR5-5600 dual channel = 89.6 GB/s theoretical, ~65-70 GB/s achievable.
- Qwen3-30B-A3B int4 (3.3B active): ~1.7 GB/token; at 22 tok/s that is ~37 GB/s, so the realistic
  ceiling is ~35-40 tok/s. Anything promising 3-5x on decode is selling prefill or TOPS.
- Vendor "TOPS" (Core Ultra 9 285H: ~99 total, NPU ~13 of it) is INT8 dense peak and only
  constrains prefill. Measured effective prefill compute on this iGPU is ~2.5 TFLOPS, i.e. the
  kernels, not the peak, are the limit.
- The NPU cannot hold weights of that size (a 30B int4 is 16 GB), so it is not an acceleration
  path for the main LLM. Use it for embeddings/rerank so the GPU stops carrying that load.

## 2. Verify the stack is current (10 s, do this first)

```bash
docker exec <ovms> sh -c '/ovms/bin/ovms --version | head -3'    # backend version actually served
dpkg -l | grep -E 'intel-level-zero-gpu|intel-opencl-icd|libze1'
sudo cat /sys/module/intel_vpu/version; sudo dmesg | grep -i intel_vpu | tail -3
source /opt/intel/oneapi/setvars.sh >/dev/null; sycl-ls
vulkaninfo --summary | grep -Ei 'deviceName|driverInfo'
clinfo | grep -E 'Max memory allocation'        # 4 GiB cap is normal
```

State on this host: OVMS image carries OpenVINO 2026.4 while the host pip runtime is 2026.3,
compute runtime 26.27 / loader 1.32, NPU driver 1.0.0 with a recent firmware, Mesa 26.2.4.
Nothing worth upgrading. Always read the CONTAINER's OV version, not the host's — the served
model can be newer than the host interpreter, and upgrading the host proves nothing.

## 3. Backend comparison, same model, same box (Qwen3-30B-A3B int4, ~6k prompt)

| backend | prefill | decode | notes |
|---|---|---|---|
| OV GenAI `LLMPipeline` GPU 2026.3 | ~363 tok/s (TTFT 16.6 s) | 22.4 tok/s | best single stream |
| OVMS :8006 (OV 2026.4) | ~200-363 tok/s | 19-23 tok/s | prefix-cache warm turn 0.4-4 s |
| llama.cpp Vulkan (Mesa 26.2) | pp512 177 / pp2048 140 tok/s | tg128 20.3 tok/s | no advantage; prefill decays with length |
| llama.cpp SYCL | not usable without AOT | — | see §5 |

Conclusion to give the user: OVMS/OV GenAI is already the fastest stack for this hardware, so the
win comes from batching, prefix cache, and active-parameter count — not from another backend.

## 4. Knobs measured NEUTRAL on MoE int4 — do not re-run

Same 6,019-token prompt, 80 new tokens, idle GPU:

| config | decode | prefill |
|---|---|---|
| default | 22.4 tok/s | 363 tok/s |
| `KV_CACHE_PRECISION=u8` | 20.8 tok/s | 383 tok/s |
| u8 + `PERFORMANCE_HINT=LATENCY` | 21.7 tok/s | 379 tok/s |
| `NEOReadDebugKeys=1 OverrideMaxMemAllocSizeMb=24000` | 20.5 tok/s | 293 tok/s (contended) |

All inside noise. Decode is neither KV-bound nor allocation-bound: it is the int4 expert gather
reading weights out of shared DDR5. Revisit the allocation cap only for models whose weights
must live in one USM buffer, and note the OVMS container already runs `NEOReadDebugKeys=1`.

## 5. llama.cpp SYCL: an env bug, not a dead backend

`ONEAPI_DEVICE_SELECTOR=gpu` is rejected by the oneAPI 2025.1 SYCL runtime: every
`ggml_sycl_init` aborts with `Incomplete selector! Try 'gpu:*'`. Independently, `sycl-ls` prints
NOTHING until the toolchain env is exported (the UR loader path is missing).

```bash
source /opt/intel/oneapi/setvars.sh >/dev/null 2>&1
unset ONEAPI_DEVICE_SELECTOR
/opt/intel/oneapi/compiler/2025.1/bin/sycl-ls     # -> [level_zero:gpu][level_zero:0] Arc(TM) Graphics
export ONEAPI_DEVICE_SELECTOR=level_zero:gpu       # valid; bare 'gpu' and 'level_zero:0' are not
```

`sycl-ls --ignore-device-selectors` lists devices regardless of the env var. A SYCL build loading
a 30B MoE spends minutes compiling kernels on the CPU — 96% CPU with low RSS is JIT compilation,
not a hang. Build with AOT kernels before judging SYCL numbers.

## 6. Don't chase these

- vLLM on XPU: cannot load `int4-ov` weights (OV-only format); would need requantizing to AWQ/GPTQ.
- `AUTO`/`HETERO` GPU+NPU for autoregressive decode: no single-stream cross-device parallelism.
- MoE engines that split experts between VRAM and a pinned RAM mirror on SYCL:
  hang on this iGPU (see `local-llm-vram-budgeting`).

## 7. Check before proposing tuning

- `grep -nE 'cache_size|prompt_lookup|draft' <model_dir>/graph.pbtxt` — this host's 30B graph
  already sets `cache_size: 8`, and the container env already sets `NEOReadDebugKeys=1` and
  `ZE_AFFINITY_MASK=0`.
- Leverage order for agent workloads: (1) concurrency = parallel subtasks, (2) prefix cache for
  repeated long system prompts, (3) fewer ACTIVE parameters for chat, (4) NPU for embeddings.
  "Update the driver" is never on the list.
