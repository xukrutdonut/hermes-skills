# Alternative engines on the V100 (benchmarking against ninfer)

## Disambiguation: "xinfer"
Three unrelated projects share the name. Before doing anything, ask which one is meant:
- guoqingbao/xinfer: Rust, formerly vllm.rs, CUDA LLM server. This is the one benchmarked against ninfer.
- xorbitsai/inference (Xinference): multi-model server with the ready-made image `xprobe/xinference`.
- kamisaberi/xinfer: C++/TensorRT toolkit with a Qt GUI. Not a server.

## xInfer (guoqingbao) Docker build for sm_70
- Clone `https://github.com/guoqingbao/xinfer` (no local clone is kept permanently). Build with: `WITH_FEATURES="cuda,python" ./build_docker.sh sm_70 12.9.0 xinfer:sm70 0`.
  - The last argument is CHINA_MIRROR=0.
  - The build takes 20-40 min. Run it with background+notify and log to scratch.
- Remove `flashinfer` and `cutlass` from the features: the README says they do not support SM70/75.
- Remove `nccl` too: there is only one GPU.
- GPU access is through CDI, not the nvidia runtime. Swap the docs' `--gpus all` for `--device nvidia.com/gpu=all`.
- Run: `docker run --rm -it --device nvidia.com/gpu=all --network host xinfer:sm70 xinfer --m <model> --f <file.gguf> --server --port <p>`.
  - Use `--ui-server` instead of `--server` for the UI variant.
  - Never use port 8090: ninfer serves there.
- **A Rust engine over its own Alembic-style dep set will break silently**: a repo without a committed
  `Cargo.lock` resolves lenient constraints to the latest available, so upstream main can be rotten at
  HEAD while the maintainer's CI pins older versions. If the Docker build gets past all base-image and
  CUDA compilation but the Rust `lib` dies with type errors (e.g. `no method named get found for
  Option<Value>`), that is not a GPU/toolchain issue — it is genuinely uncompilable source.
  - Confirm the real signature before patching: read the dep struct in `~/.cargo/registry/src/...`
    (e.g. `openai-protocol` `Function.parameters` is `Option<Value>` in 1.18.0), NOT the unresolved
    call sites — they look contradictory (`expected Option` at a construction site but `Option has no
    get` at a read site) until you know the struct's true field type.
  - Patch per call site by role: construction sites wrap in `Some(..)`; read sites become
    `params.as_ref().and_then(|p| p.get(..))` (never bare `?` unless the enclosing fn returns
    `Option`/`Result` — `build_*_lark`-style fns returning `String` reject it); a `&str` arg called as
    `&val` where `val` is already `&String` is a double-borrow, drop the extra `&`.
  - Prefer a separate worktree over committing to the clone: `git worktree add /tmp/<name> <commit>`
    lets you build the patched tree without forking the repo, and you can check whether main is broken
    at all by `cargo check` on one commit back.
  - Validating via `cargo check --features cuda` reproduces the same type errors locally (no committed
    Cargo.lock -> resolves serde_json 1.0.154 + openai-protocol 1.18.0), so iterate the patch there on a
    warm target dir instead of rebuilding the whole Docker image each time; only re-run build_docker.sh
    once `cargo check` is clean.
  - Local `cargo check` on this host aborts before the Rust lib unless you set `CUDA_COMPUTE_CAP=70`:
    candle-kernels' build probe calls a degraded `nvidia-smi` and dies with
    `Unable to determine the device handle`. Force `CUDA_COMPUTE_CAP=70` to bypass it and actually
    reach the type errors.

## Models for V100 (from the xInfer README)
- The only V100 figure the README gives is Qwen3-30B-A3B NVFP4 (software FP4) at 72.9 tok/s. It also documents `--isq q4k` on-load quantization from BF16 safetensors.
- KV cache: `fp8`, `turbo8`, `turbo4` and `turbo3` work on SM70. `turbo4` is the balanced choice.
- GGUF works directly: `--m unsloth/<repo>-GGUF --f <file>.gguf --kvcache-dtype turbo4`.
- xInfer cannot read `.ninfer` files. Compare engines with the same model as GGUF instead: unsloth `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf`, about 22 GB.
- To list the quants in a repo: `curl -s https://huggingface.co/api/models/<org>/<repo>` and filter `siblings[].rfilename`.

## Running xInfer on the V100 (verified 2026-11-11)
- **It serves an OpenAI-compatible API and is the alternative to ninfer on the same box.** Command:
  `docker run --rm -d --name xinfer-bench --device nvidia.com/gpu=all --network host -v <dir>:/models xinfer:sm70 xinfer --m /models/<file>.gguf --kvcache-dtype turbo4 --server --port 8090`.
- xInfer auto-switches compute to F16 on the V100 (`CUDA compute capability 7 (<8), switched to F16`) — expected on Volta, not an error; it caps throughput vs BF16 GPUs.
- Default `max_model_len` is 262144; a ~22 GB Q4_K_M GGUF (35B-A3B) loads to ~28 GiB VRAM with turbo4.

## Benchmark-reading rules (thermal-bound V100)
- **A throttled V100 makes every number meaningless.** This box's card idles at 88-92 C with no load (passive heatsink, `fan.speed` N/A) and `SW Thermal Slowdown: Active` at the 87 C threshold, so any prefill burst pushes it into throttle within minutes and decode collapses from a sane ~70 tok/s to ~10 tok/s. CHECK FIRST:
  `nvidia-smi --query-gpu=temperature.gpu,clocks.sm,utilization.gpu --format=csv` and `nvidia-smi -q | grep -A1 "SW Thermal Slowdown"`. If >~85 C or slowdown Active, cool it (or label the numbers throttled) before believing a rate. This host also caps the card at 120 W (`power.limit`) instead of the 250 W default.
- **Measure decode/prefill from the server log, not the client.** xInfer logs per completed request `Prompt tokens: N in Xs (A t/s)` and `Decoded tokens: M in Ys (B t/s)` under `--- Performance Metrics ---`. Those are authoritative; client-side `usage` + wall-clock double-counts prefill in the decode leg and is disturbed by caching.
- Qwen3.6 emits `reasoning_content` before `content`, so a streaming parser that only reads `delta.content` times nothing until reasoning is done — read `usage` (non-streaming) or count `reasoning_content` when streaming.

## xInfer max_num_seqs=1 queue (pitfall)
Server serializes to one sequence by default, so a client that dies mid-request does NOT cancel it: it keeps prefilling server-side and every later request queues behind it (GPU at 100 % for minutes, wall-clock through the API crawls). Before re-running a timed-out benchmark, check `docker logs <c> | tail` for a `Chunk prefilled` / `Performance Metrics` still advancing, then let it drain or `docker rm -f <c>` and reload the model. Lower your own `--max_tokens` / prompt size so a single request never approaches the client timeout.

## 1Cat-vLLM / 1Cat-LLM (1CatAI) — the V100/SM70 vLLM fork

Existe, y es la respuesta a "vLLM en la Tesla": vLLM upstream quitó SM70/Volta; este fork
(1CatAI/1Cat-vLLM, renombrado 1Cat-LLM) hace de SM70 un objetivo de primera clase (FlashAttention-V100,
kernels TurboMind SM70, MTP4 sin modelo draft, DFlash2, KV FP8 E4M3/E5M2, runtime GGUF). Se publica como
wheel `1cat_vllm-<v>+cu128-cp312-cp312-linux_x86_64.whl` + tar.gz de Docker (~277 MB) en el release.

- **Las cifras publicadas son 4×V100-SXM2 (NVLink, 300 W) TP4 o 8×V100; no hay cifras 1×V100 publicadas.
  En este host (1×PCIe OCuLink, power cap ~130 W) el rendimiento real hay que MEDIRLO, no leerlo del
  README.** Decode/prefill dependen de the clocks y del bus; un 27B-NVFP4 (~14 GB) cabe holgado en 32 GB,
  pero TP1 no está en los benchmarks del repo.
- Deploy: bajar del release `1cat-vllm-<v>-docker.tar.gz` + su `SHA256SUMS`, `sha256sum` contra él,
  extraer, `docker build`. El dir extraído contiene wheel + Dockerfile + `serve.sh`.
- **El build por defecto está tuneado para China**: ARGs `APT_MIRROR=http://mirrors.tuna.tsinghua.edu.cn/ubuntu`
  y `PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`. Override con los oficiales
  (`--build-arg APT_MIRROR=http://archive.ubuntu.com/ubuntu --build-arg PIP_INDEX_URL=https://pypi.org/simple`).
- **Build sobre `nvidia/cuda:<v>-devel` (ahorra todo el paso CUDA) pero rompe el Dockerfile stock**: la
  imagen devel ya tiene configurado el repo del keyring de NVIDIA, así que el RUN del Dockerfile que
  instala `cuda-keyring_*_all.deb` falla con `E: Conflicting values set for option Signed-By ...`
  y `The list of sources could not be read`. Fix: borrar ese RUN + `ARG CUDA_REPO` (la devel ya trae
  nvcc; verificado `/usr/local/cuda-12.8/bin/nvcc` 12.8.93 en `12.8.1-devel-ubuntu24.04`), dejar solo
  `ENV CUDA_HOME=/usr/local/cuda-12.8`, y buildear con `--build-arg BASE_IMAGE=nvidia/cuda:12.8.1-devel-ubuntu24.04`.
- **`serve.sh` es un launcher fijo**: `MODEL=27b` fuerza `--tensor-parallel-size 4` y un repo draft DFlash2
  (`Qwen3.8-27B-DFlash2`); `MODEL=flashnext` fuerza MTP4. Para el 27B en UNA V100 sin draft, apendea los
  dos overrides en EXTRA_ARGS (el último argumento CLI gana):
  `EXTRA_ARGS='--tensor-parallel-size 1 --speculative-config {"method":"mtp","num_speculative_tokens":4}'`,
  conservando el resto de flags del 27b.
- **La cabeza MTP es un fichero de pesos separado** (`model_mtp.safetensors`, ~850 MB) en la repo HF
  `unsloth/Qwen3.8-27B-NVFP4`, junto a `model.safetensors` (~22,5 GB) — así MTP4 no necesita modelo draft.

## Fair benchmark protocol vs ninfer
1. **Check GPU thermal state first** (`nvidia-smi --query-gpu=temperature.gpu` + SW/HW Thermal Slowdown): a throttled card makes the whole comparison garbage regardless of engine. Cool or restart the box before measuring.
2. ninfer-serve holds about 21 GB of VRAM, so a 35B model does not fit next to it. Stop it first (see the SKILL.md benchmark sweep procedure). Then check that `nvidia-smi --query-compute-apps` is empty.
3. Measure xInfer decode and prefill with a short prompt and with a ~20k-token prompt, both fixed.
4. Restart ninfer-serve. Rerun the same prompts on ninfer twice: with MTP draft 2, and without MTP. Without MTP is the like-for-like number.
5. Before reporting, check that the download finished by comparing allocated blocks with the HF size.
