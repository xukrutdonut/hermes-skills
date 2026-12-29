# llama.cpp OpenVINO backend validation

This note covers llama.cpp's OpenVINO backend, not the separate OpenVINO GenAI `LLMPipeline`. Follow the documentation shipped with the exact llama.cpp revision and OpenVINO plugin version being tested.

## Validation sequence

1. Record the llama.cpp revision, OpenVINO/plugin versions, model architecture and quantization, device selector, relevant stateful-execution setting, context, and available RAM. Confirm backend-specific flags in that revision's docs; a backend that replaces the full compute graph may not use generic options such as `-ngl`.
2. Launch an isolated server/container on a dedicated port. Keep the failed container (stable name; no `--rm`) so Docker state and logs remain inspectable. Watch host RAM while conversion/loading proceeds.
3. Wait for `/health` to report ready, then send a real generation request to `/v1/chat/completions`. A successful load or readiness response alone does not validate inference.
4. If the process dies, inspect container exit status and `OOMKilled`; classify memory exhaustion separately from a backend compute/operator exception. Preserve the exact exception and full nearby log context.
5. Run a small dense GGUF as a control on the same build/device. This helps distinguish general device/runtime setup failures from model-architecture or operator-path issues. Check current backend/plugin release notes or issue tracker before treating an operator error as a persistent limitation.
6. Benchmark only after successful generation. Hold the exact prompt, model/quantization, context, sampling settings, and output-token target constant across runtimes. Record prompt-processing and generation throughput separately; different model sizes are not directly comparable.
7. Before retrying an OOM load, free memory or change a relevant configuration/model size and verify current RAM headroom; otherwise the same conversion peak is likely to reproduce the failure.

## Evidence to retain

- Exact build and runtime versions, model file/quantization, device, and command/environment.
- `/health` response and a minimal generation request/response.
- Container state (`ExitCode`, `OOMKilled`) and complete backend error context.
- RAM before and peak during load, plus prompt/output token counts and separate prefill/decode rates for valid benchmarks.
