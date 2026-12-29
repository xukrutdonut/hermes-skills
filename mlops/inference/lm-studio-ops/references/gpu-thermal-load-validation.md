# Validating a GPU cooling/thermal fix under sustained max load

A short benchmark cannot prove a thermal fix. On a throttling V100 the slowdown
started around 43 s of full load and the card fell from 1380 MHz to 330-500 MHz at
82 C, so anything under a few minutes of 100% load measures the cool-down, not the
fix. The verdict comes from telemetry sampled during a soak, plus throughput against
the card's theoretical peak.

Files: `scripts/gpu-max-load-stress.cu` (cublas GEMM soak, fp64/fp32/mixed) and
`scripts/gpu-telemetry-sample.sh` (1 Hz CSV sampler).

## Procedure

1. Idle snapshot first: `nvidia-smi -q -d PERFORMANCE` must show every throttle
   reason `Not Active` and the counters at `0 us`. Non-zero counters at idle mean
   the card already throttled earlier in this boot and the soak numbers start dirty.
2. Compile once: `nvcc -O3 -arch=sm_70 -o stress gpu-max-load-stress.cu -lcublas`
   (12.4 toolkit is what works for Volta; CUDA 13 dropped it).
3. Start the sampler in the background, then the load: 600 s is enough to reach
   thermal equilibrium on a passive Tesla.
   `./gpu-telemetry-sample.sh soak.csv 620 & ./stress 4096 600 fp64`
4. Run it in the background with notify, not in the foreground; a 10-minute soak
   that blocks the turn wastes the session. Read the CSV afterwards.
5. Nothing else on the card during the soak. `llama-bench` runs *after*, from a
   single process, or both numbers are garbage.
6. Then the real workload: `llama-bench -m <gguf> -ngl 99 -fa 0,1 -p 512,4096 -n 128 -r 3`
   and compare against the recorded baseline for that model (MoE 35B-A3B Q4_K_XL:
   pp512 ~843, pp4096 ~800, tg128 ~99.6 tok/s; FA makes no difference on that MoE).

## What a fixed card looks like (V100 PCIe 32 GB, measured)

| Metric | Throttled (before) | Fixed (soak) |
|---|---|---|
| SM clock | 1380 -> 330-500 MHz | 1380 MHz in 100% of samples |
| Temp | 82 C (Max Operating 83) | 53-58 C plateau, mem 50-54 C |
| Power | 30-50 W | 155 W mean, ~157 W peak |
| Throttle counters | SW Thermal Slowdown active ~40% of samples | Not Active, 0 us |
| FP64 throughput | collapses with the clock | 6930-6937 GFLOPS (~99% of the 7.0 TF peak) |

Report throughput as a fraction of peak, not just "fast". 6.9 TF FP64 on a V100
PCIe is the number that proves no hidden clock drop; a GPU-util 100% reading alone
proves nothing.

## Load mode decides which limit you are testing

- `fp64` DGEMM tops out near 155 W on a 250 W-cap V100 PCIe. It is the right test for
  clocks and die temperature, and it will never touch the power cap, so a clean FP64
  run does not prove the card can hold boost at TDP.
- `fp32` (TF32 tensor cores) and `mixed` draw more and are how you find out whether a
  fix survives the power ceiling as well as the thermal one. Run both when the user
  asks for "maximos".
- A card that holds 1380 MHz at 155 W but drops under tensor-core load is power- or
  VRM-limited, not thermally limited: different fix, and `clocks_throttle_reasons.sw_power_cap`
  / `.hw_power_brake_slowdown` in the sampler CSV is the tell.

## Pitfalls

- `nvidia-smi --query-gpu=clocks.sm` between requests returns the 135 MHz idle floor.
  Only the in-soak CSV or `-q -d CLOCK` samples describe the working state.
- Sanity-check the soak binary's own throughput math before believing a collapse: a
  per-window rate computed as `flops / window_seconds` (instead of `flops * iters_in_window / window_seconds`)
  prints ~13 GFLOPS while the run average says 6930. The average being right and the
  window being wrong is the signature; do not report a clock problem from it.
- `LnkSta` of a Gen3-capable V100 behind an OCuLink/USB4 base reads `8GT/s Width x4
  (downgraded)`. That is normal for the base and does not affect a compute soak; it
  does bound prefill on large prompts.
- `cudaMalloc` with `void*` pointers fails to compile against `cublasDgemm`; the
  shipped script uses typed `double*` for that reason.
