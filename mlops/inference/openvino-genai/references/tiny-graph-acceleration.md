# Tiny fixed-shape graphs on Intel iGPU/NPU via raw OpenVINO (and how to measure them)

For a control/advisory model that is just a few fp16 matmuls (e.g. a 64×1024 ×
1024×1024 projection + ReLU ported from an Apple-ANE-only runtime), skip
OpenVINO GenAI/OVMS: build the graph with `openvino.opset13` and compile it
directly on `GPU` or `NPU`.

## Integration pattern (stage provider)

```python
import numpy as np, openvino as ov, openvino.opset13 as ops

w = np.ascontiguousarray(weight.astype(np.float16))          # nn.Linear layout (out, in)
p = ops.parameter([batch, in_dim], np.float16, name="x")
t = ops.transpose(ops.constant(w), ops.constant(np.array([1, 0], np.int64)))
y = ops.relu(ops.matmul(p, t, False, False))                # drop relu for the last layer
model = ov.Model([ops.result(y, name="y")], [p], "stage")
compiled = core.compile_model(model, "GPU", {"PERFORMANCE_HINT": "LATENCY"})
req = compiled.create_infer_request()
```

Rules that made it drop into an existing runtime unchanged:

- Keep preallocated input/output buffers (`in_flat`, `out_flat`) and expose
  views of them; `run()` does `res = req.infer([in_flat.reshape(batch, in_dim)])`
  then `out_flat[...] = res[0].reshape(-1)`. One reused `InferRequest` avoids
  per-call allocation.
- Batch-1 stages expose a **1-D** view `(in_dim,)`, batched stages a 2-D
  `(batch, in_dim)` view, so call sites written for a flat ANE stage keep working.
- Check device availability via `core.available_devices` and report the concrete
device (`GPU` → iGPU enum, `NPU` → NPU enum, fallback `CPU`) in the result, not
  the requested alias. Close compiled handles on failure paths.
- Parity check: fp16-rounded weights vs NumPy float32 reference → max-abs logit
diff ~3e-3 (single 1024-wide layer ~5e-4–6e-5) and 100% agreement on downstream
  discrete decisions is the acceptance bar.

## Device choice on Core Ultra (Arc 140T iGPU + AI Boost NPU + CPU)

| Workload | GPU (OV) | NPU (OV) | CPU (NumPy/OpenBLAS, 4 threads) |
|---|---:|---:|---:|
| raw 64×1024×1024 fp16 stage, idle | 0,14 ms | 0,63–1,0 ms (≈0,59 ms launch floor) | 0,68 ms (matmul alone) |
| raw stage while OVMS is decoding on the iGPU | ~0,36 ms | — | — |
| full host window incl. encode/decode/readout | 0,89 ms | 1,15 ms | 1,30 ms |

- The iGPU is the **same engine OVMS uses for the LLM**: an advisory stage there
  competes with generation and its latency nearly triples under load. It wins
  end-to-end only when idle; with OVMS busy it lands near CPU parity. Frame it
  as "offloads the CPU", never as a generation speedup.
- The host encode/decode around a tiny accelerator call (NumPy pairwise features,
  fp32↔fp16 casts, small readouts) can dominate the window — benchmark the whole
  window before claiming the accelerator matters.

## Benchmark hygiene (this host will lie to you otherwise)

- **Pin BLAS threads.** On a 16-core host with default `OPENBLAS_NUM_THREADS`,
  a 64×1024 @ 1024×1024 float32 matmul measured **15–24 ms**, vs **0,68 ms** with
  `OPENBLAS_NUM_THREADS=4` (numpy OpenBLAS thread oversubscription). Always run
  `OPENBLAS_NUM_THREADS=4 OMP_NUM_THREADS=4` (and optionally `taskset -c 4-11`)
  and quote the env in the result.
- **Check load before timing**: `uptime` and `pgrep -c cc1` — kernel-header/DKMS
  compile storms keep load at ~16 and inflate CPU-side numbers 10×+; rerun when
  quiet. GPU-only timings are affected too because submission runs on CPU.
- Report median + p95 over a warm loop (≥ 100 iterations, a few passes over a
  pool of inputs) rather than a single timing; take the projection-only and the
  end-to-end window numbers separately.
