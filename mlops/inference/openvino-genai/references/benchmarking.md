# Benchmarking

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


### Quick single-model benchmark

```bash
time curl -s http://localhost:8006/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen2.5-7b-int4-ov","messages":[{"role":"user","content":"Write a short paragraph about AI"}],"max_tokens":100}'
```

Parse `usage.completion_tokens` from the response and divide by elapsed time for tok/s.

### Unified dual-GPU harness

`benchmark/bench_both_gpus.py` (ia-services-stack repo) is the maintained harness —
run it from the host with plain `python3`. There is **no benchmark container**: the
`dual-gpu-benchmark` compose profile, `benchmark/Dockerfile` and the old
`benchmark_all.py` / `bench_openvino.py` / `benchmark_dual_gpu.py` were deleted as dead
plumbing (the image was never built). Do not rebuild them.

```bash
cd /home/arkantu/produccion/ia-services-stack
python3 benchmark/bench_both_gpus.py --only arc --no-concurrency --reps 1 --max-tokens 32 --out-dir /tmp/bench-smoke
python3 benchmark/bench_both_gpus.py          # both backends, full run -> benchmark/results/ (gitignored)
```

`benchmark/results/` is gitignored BY DESIGN — measurements are never pushed; results
live only on disk. Do not `git add -f` a result README or try to commit a benchmark
run; the repo only tracks code/harness changes.

Smoke-test Arc-only first: the **first Arc chat request is where an OVMS GPU hang
surfaces**, and `--no-concurrency --reps 1 --max-tokens 32` exposes it in seconds
instead of after a full sweep.

Standing rules for any benchmark over a GPU backend here:
- **Wrap every per-model call in a crash-retry.** A backend that dies mid-request
  otherwise kills every remaining model in the run. One retry, poll `/v1/models` until
  it is back, and record `recovered_after_crash` / `endpoint_down` in the JSON and a
  tag on the Markdown row — never a silent skip.
- **Only wait for backends that auto-restart.** OVMS runs `restart: unless-stopped`;
  LM Studio (RX480) does not, so waiting there just burns the timeout.
- **Grep the kernel log for Intel signatures too** (`GPU HANG`, `context reset`,
  `i915.*reset`, `ovms.*segfault`) — a `kernel_events()` limited to the RX480 patterns
  reports a clean run while the Intel backend restarted behind your back.
- **A kernel GPU-HANG wedge is indistinguishable from a healthy backend through the
  API and is NOT cleared by `docker restart` or a config reload — only a host reboot
  clears it.** After a hang the model still shows `AVAILABLE` on `/v1/models` (HTTP 200)
  and lists in `GET /v1/config`, but every completion times out at the client. Diagnose
  with `dmesg | grep -i 'GPU HANG'`; do not burn cycles on container-level recovery.
  This is different from the `data:[]`-while-compiling readiness case.
- **Which kernel module owns card0 can FLIP per boot** (`i915` vs `xe`, both loadable on
  a dual-module host). A crash logged as `i915 GPU HANG` may have run on i915 while the
  next boot binds card0 to `xe` and benchmarks differently. Before interpreting a hang
  or quoting a driver-related number, read the live binding:
  `readlink /sys/class/drm/card0/device/driver` (or `lspci -nnk -d 8086:7d51
  | grep 'driver in use'`). On this host the Arc (Arrow Lake-P, 0x7d51) currently runs
  under `xe`; the earlier i915-based decode (21.5 tok/s) vs xe (22.8) was +6%, small and
  within the ceiling math — do not claim a driver swap is a real win off one sample.

See **[multi-backend-benchmark.md](references/multi-backend-benchmark.md)** for the
harness invocation, the crash-retry code, the kernel-hang diagnosis chain, and
per-backend quirks.

### Expected performance (Intel Arc Xe2 128EU, INT4)

| Model | tok/s (OpenVINO optimized) | tok/s (LM Studio baseline) | Improvement |
|---|---|---|---|
| 3B dense | ~35 | ~15 | +137% |
| 7B dense | ~21 | ~8.5 | +151% |
| 7B coder | ~17 | ~12 | +38% |
| 14B MoE | ~1.4 | N/A | unusable |

The iGPU Xe2 128EU is the hard bottleneck. Large system RAM (91GB) helps with preloading and KV cache but does not increase compute throughput.

### "Can it go faster?" — arithmetic first, drivers last

Decode is bandwidth-bound, so the ceiling is computable in one line: `active_params x bytes_per_weight x tok/s` = achieved GB/s, against ~65-70 GB/s of real DDR5-5600 dual channel (89.6 theoretical). Qwen3-30B-A3B int4 moves ~1.7 GB per token, so 22 tok/s is ~37 GB/s and the practical ceiling is ~35-40 tok/s — no tool or driver doubles it. Vendor TOPS (Core Ultra 9 285H: ~99 total, NPU ~13 of it) is INT8 dense peak, constrains only prefill, and the NPU cannot hold a 16 GB model at all. Say that plainly instead of hunting drivers.

Before proposing any stack change, check the CONTAINER's OpenVINO version (the served model can be newer than the host pip runtime) plus compute-runtime/`libze`/NPU firmware/Mesa. On this host everything was current and every alternative was equal or worse (llama.cpp Vulkan: pp512 177 / pp2048 140 tok/s, tg128 20.3 tok/s; SYCL unusable without AOT builds). Measured-neutral knobs on MoE int4 — do not re-run: `KV_CACHE_PRECISION=u8`, `PERFORMANCE_HINT=LATENCY`, `OverrideMaxMemAllocSizeMb`. Decode is neither KV-bound nor allocation-bound.

Real leverage order: concurrency = parallel subtasks > prefix cache (`cache_size` in `graph.pbtxt`) > fewer ACTIVE parameters for chat > NPU for embeddings. Split TTFT from decode with `scripts/bench-ov-genai.py <model_dir>` (streamer timestamp; stop OVMS first so the GPU is idle).

See **[igpu-speed-ceiling-and-backends.md](references/igpu-speed-ceiling-and-backends.md)** for the bandwidth math, the per-backend table, the neutral-knob measurements, and the llama.cpp SYCL `ONEAPI_DEVICE_SELECTOR` / `setvars.sh` fix.

