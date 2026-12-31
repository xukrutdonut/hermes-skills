# Conductor tier2 sobre un modelo MoE (Qwen4-35B-A3B en la V100)

Notas de arquitectura y receta para que el conductor (tier2_ane.worker) converse con el MoE grande alojado en la V100. El objetivo del usuario es que el advisory `moe_k ∈ {4,8,16}` se consuma y tenga efecto; hoy el consumo no existe (ver SKILL.md §conductor): lo que sí funciona es el Conductor OV corriendo por dentro (polls, advisories) con los controles reales del ABI.

## Las tres vías para servir Qwen4-35B-A3B y quién puede llevar conductor

| Vía | Motor/puerto | ¿Conductor? |
|---|---|---|
| Producción | `ninfer-volta` :8090 (V100) | No: binario ninfer, sin SHM del tier2 |
| Spec-decode gestionado (Strata Q4Lite) | `splice-door serve --draft-spec draft-dflash2 --draft-model …` | No: managed decode reemplaza `--metacontroller on/--tier2-shm/--tier2-pkg`; el worker strata solo habla `LSP1_MANAGED` |
| llama.cpp con CUDA | `splice-door serve --model <gguf> --tier2-shm … --tier2-pkg … --metacontroller on` | Sí (la única), con los controles reales del ABI (spec shortcut off, fallback monolith, sampling, anchor, precisión) |

`serve --model … --draft` (genérico, no `--draft-spec`) permite spec con drafter denso; `discover_draft()` rechaza drafts mayores o de tokenizer/vocab distinto. `--no-tokenizer` evita el fallo `tokenizer failed to become ready` cuando `ls-tokenizer` no puede cargar libs.

Sin drafter el door queda en modo `managed-decode`/`spec_decode_active=true` pero con `spec.offered` subiendo y `accepted=0`; es cosmético, el conductor sigue funcionando (`metacontroller.mode=on`).

## Datos del modelo y artefactos
- GGUF objetivo: `/mnt/data/modelos/gguf/qwen4-35b-a3b-q4km-ggml/Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf` (~30,6 GiB en 3 shards: 10,9 MB + 27,99 GB + 4,9 GB; el directorio trae también `mtp-Qwen4-35B-A3B-Q8_0.gguf`).
- Metadatos: `general.architecture=qwen4exp`; `block_count=40`; `context_length=1048576`; `embedding_length=2048`; `attention.head_count=16`, `head_count_kv=2`; `expert_count=256`, `expert_used_count=8`, `expert_feed_forward_length=512`; SSM (`ssm.conv_kernel=4`, `ssm.state_size=128`, `ssm.group_count=16`, `ssm.time_step_rank=32`, `ssm.inner_size=4096`); `attention.indexer.head_count=4`; `ple.heads_per_ngram=8`, `embedding_length_per_layer_input=128` (híbrido SSM + atención + MoE).
- Drafter `~/modelos-local/qwen4-dflash2/` (Qwen4-35B-A3B-DFlash2 Q4_K_M ~240 MB).
- Pack Qwen4-balanced (managed) en `/mnt/data/modelos/strata/qwen4-balanced`.
- `llama.cpp` del container de producción (`/opt/llama.cpp`) NO conoce `qwen4exp`; el pin `fb8774a79f7138415cb6d48d5fc85c632bfcdc0f` sí (`src/models/qwen4exp.cpp`, `llama-moe-cache.h`, `common/speculative` con drafters). El parche `layer-splice/native/llama-ls-partial.patch` aplica limpio sobre ese pin.

## Build CUDA sm_70 (artefactos en `~/workspace/neuralsplice-cuda-llama`)
1. Fuente: `git fetch --depth 1 origin fb8774a79f7138415cb6d48d5fc85c632bfcdc0f` de `https://github.com/ggml-org/llama.cpp.git` + `git apply layer-splice/native/llama-ls-partial.patch`.
2. Los workers nativos se construyen con el `Makefile` de `layer-splice/native`: `make ls-worker-llamacpp ls-tokenizer LLAMA_SRC=<llama.cpp> LLAMA_BUILD=<build>` (de ahí `ls-worker-strata-q4` NO sale: solo se genera el llamacpp + tokenizer).
3. **Compilar dentro de `nvidia/cuda:12.8.1-devel-ubuntu24.04`** con `-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=70 -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF` y `cmake --build <build> --target llama-common llama-server -j 16`; el `u2404/` de salida alimenta la imagen (contexto `cuda`) y **el build de host no sirve** (glibc): la imagen del stack es bookworm (2.36) y el host va en 2.43/GLIBCXX_3.4.32.
4. **Link de `llama-server` en la imagen devel: `libcuda.so.1, needed by libggml-cuda.so.1.2.0, not found`.** La imagen devel solo trae el stub `stubs/libcuda.so` (soname distinto). Fix sin tocar `/etc` (escribir en `/etc/ld.so.conf.d` se bloquea como «overwrite system config»): `mkdir -p /tmp/stubs; ln -sf /usr/local/cuda/lib64/stubs/libcuda.so /tmp/stubs/libcuda.so.1; export LD_LIBRARY_PATH=/tmp/stubs:/usr/local/cuda/lib64` antes de `cmake --build` — reusa los `.o` ya compilados y solo reenlaza. En runtime el `libcuda.so.1` real lo inyecta `--gpus all`.
5. **`make` sobre la copia de `native/` dice `is up to date`** porque el build del host dejó ahí los binarios viejos: usar `make -B` (o compilar en un directorio limpio) tras copiar `native/` al contenedor (`cp -a /src/native /tmp/n/native`).
6. `ls-tokenizer` depende de `libssl.so.4`/`libcrypto.so.4` (cpp-httplib) y de `libcudart.so.12`; `ldd` en runtime solo debe pedir además `libgomp.so.1` y `libcuda.so.1`.
7. Al montar en docker: monta DIRECTORIOS, no ficheros bajo un punto de montaje (error `read-only file system` al montar `-v archivo.gguf:/models/x.gguf`).

## Imagen runtime Ubuntu 24.04 con llamacpp CUDA (`neuralsplice/Dockerfile.v100`)
- Base `FROM nvidia/cuda:12.8.1-runtime-ubuntu24.04`; apt: `libgomp1 libssl3t64 libffi8 libsqlite3-0 libexpat1 liblzma5 libbz2-1.0 ca-certificates` **+ `gcc libc6-dev`**.
  - **`gcc` NO es opcional**: `tier2_ane.worker` compila un seqlock en C con `cc` en su arranque (`shm_bridge._seqlock`); sin compilador el worker muere y el door solo repite `tier2 exited; respawning` sin stderr. Síntoma exacto ejecutando el worker a mano: `FileNotFoundError: [Errno 2] No such file or directory: 'cc'`.
- `COPY --from=ns /usr/local /usr/local` + `/opt/venv` + `/opt/neuralsplice` + `/opt/zig` desde `neuralsplice:local` (Python 3.12.16, openvino 2026.5.1, `splice-door`/`splice` en `/opt/venv/bin`), y `COPY --from=cuda ls-worker-llamacpp ls-tokenizer /opt/neuralsplice/layer-splice/native/` + `build-ls` en `/opt/llama.cpp/build-ls` (contexto BuildKit extra).
- Build: `docker build -f neuralsplice/Dockerfile.v100 --build-context cuda=$S/u2404 -t neuralsplice:v100-cuda ~/workspace/neuralsplice` (en compose: `build.additional_contexts: {cuda: ...}`). Verificación dentro: `llama-server --version` → `1.1.1-dev`, `python -c 'import openvino'` → 2026.5.1, worker/tokenizer cargan con `--gpus all`.

## Procedimiento verificado (V100, :18097)
1. `docker stop ninfer-volta` (liberar VRAM); `docker rm -f neuralsplice-v100` si quedó de pruebas previas (si no, `compose up` da `Conflict … name already in use`); luego `RX480_API_KEY=… docker compose -f stacks/neuralsplice.yml up -d --no-build --no-deps neuralsplice-v100` (el `config` exige la variable; `--no-deps` evita el choque con `rx480-auth-proxy`). El compose no lleva `--draft-spec/--draft-model` ni el mount del drafter (incompatibles con `--tier2-shm/--metacontroller on`).
2. Arranque: log `[splice] qwen4exp: MoE 33.5B/2.3B -> monolith on llamacpp`, `tokenizer pid…`, `door pid…`, `tier2 pid…`, `stage0 pid…` y el resumen con `metacontroller=on`, `tier2: tier2-pkg on /dev/shm/conductor.shm (backend ov)`. El worker recibe `--n-gpu-layers 39`.
3. Listura: `/health` da `ok` en cuanto el door abre, pero el modelo tarda ~1-2 min en cargar; sondea con un chat real (`max_tokens` ≥ 64: es modelo con `reasoning_content`, con 24 tokens se agota en razonar y `content` sale vacío).
4. Medición real: **20,1 GiB de VRAM de 32** con 39 capas en GPU → sobra y **no hace falta KV en RAM ni bajar `--n-ctx`** (KV fp16 con `head_count_kv=2` a 8192 tokens es ~0,3 GiB); **~35 tok/s** de decode (24 tok en ~0,7 s).
5. Conductor: `curl :18097/v1/splice/stats` → `metacontroller: {mode: on, steps, tier2_polls, tier2_stale: 0, tier2_overrides: 0}`; shm (`scripts/tier2-shm-probe.py` o struct a mano: header@0, telemetry@64, advisory@1024, stats@2048) → `inf_total == ane_jobs > 0`, `flags=16`. `tier1_polls_total` sigue a 0 en el shm (normal, el door Zig no lo incrementa).
6. Al terminar: `docker start ninfer-volta` y confirmar que :8090 vuelve (`curl :8090/v1/models`).

## Diagnóstico del tier2 cuando el door solo dice `tier2 exited; respawning`
El door lanza el worker con cwd `…/tier2-ane` y sin stderr; para ver el fallo real: `docker exec -i neuralsplice-v100 bash -c 'cd /opt/neuralsplice/layer-splice/tier2-ane && timeout 8 /opt/venv/bin/python3 -m tier2_ane.worker --shm <copia> --pkg /etc/neuralsplice/tier2-pkg --backend ov'`. Detalles: el módulo NO está instalado en el venv (se resuelve por cwd), y el `--shm` de la prueba debe ser una **copia** de `/dev/shm/conductor.shm` (con una ruta nueva: `FileNotFoundError: Tier2 SHM region missing or undersized`).

Para que `moe_k` tenga efecto real hace falta trabajo en llama.cpp: consumir el advisory en el worker y fijar los expertos por paso con `llm_graph_input_moe_ids` (o `moe_random_routing`, que exige `n_expert_used <= hparams.n_expert_used_max()`); no hay soporte en `native/*` (grep `tier2|advisory|moe_k` = 0).

## Draft dflash2 con anillo VERIFY en V100 (sm_70) — 2026-12-31

Medido: **75,8-77,5 tok/s** decode (antes 38,8 sin anillo; MTP 30), prefill 1050-1463 tok/s, TTFT ~0,4 s, accept 54,7 % (381/696) con `--draft-spec draft-dflash2 --draft-model /draft/Qwen4-35B-A3B-DFlash2-Q4_K_M.gguf`. Sin el anillo el dflash2 no paga (38,8 = igual que sin draft): el drafter solo gana si el VERIFY se batea.

Cuatro cosas que hay que hacer y que no son obvias:

1. **Gate de arquitectura**: `llama-cuda-verify.patch` limita el anillo a Ampere+ en DOS sitios de `ggml/src/ggml-cuda/ggml-cuda.cu` — `ggml_cuda_splice_verify()` (`devices[0].cc >= GGML_CUDA_CC_AMPERE`) y el registro del proc `ggml_cuda_splice_q4_v1` (`cc >= GGML_CUDA_CC_AMPERE && cc < GGML_CUDA_CC_RUBIN`). En la V100 (cc 700) ambas devuelven false → `q4_ring=false` y el worker no imprime nada. Bajar las dos a `GGML_CUDA_CC_VOLTA`; la propia calibración decide si es exacto: `ls-worker-llamacpp: Qwen4 split VERIFY calibration rows=0 rollbacks=0 (0 = exact) -> on`.
2. **`n_gpu_layers > n_layer` (40)**: el anillo lo exige. Con 32 GiB el budget (`gpu_budget.py`, headroom 2 GiB) baja a 39 → forzar `LS_GPU_VRAM_BYTES=42949672960` (40 GiB); `layers_for` topa en 99 y arranca con `--n-gpu-layers 99` (22,7 GiB reales de VRAM con ctx 8192).
3. **La build del worker usa `/src/native` = `llama.cpp/native` (copia), no `layer-splice/native`**: editar el fuente en `layer-splice/native` y recompilar NO cambia nada (el binario sale del árbol de llama.cpp). Sincronizar `cp layer-splice/native/ls_worker_llamacpp.cpp llama.cpp/native/` antes de `make -B -C /tmp/n4`.
4. **Build CUDA interrumpida deja `.o` de 0 bytes propiedad de root**: cmake los da por buenos y el link falla con `undefined reference to ggml_cuda_op_*`. Borrarlos DENTRO del contenedor (root): `find /out/build-ls -name '*.o' -size 0 -delete` antes de `cmake --build`. Verificar con `nm -D …/bin/libggml-cuda.so.1.2.0 | grep splice` → 2 símbolos.

Comprobación rápida del anillo en marcha: añadir un `fprintf` gateado por `LS_DEBUG_RING` tras `gdn_ring = …` (want/split/kind/ngl/n_layer) y leer `docker exec <c> grep 'split VERIFY\|DEBUG ring' /tmp/splice-splice1-*/stage0.log` (el stderr del worker va a `stage0.log`, no a `docker logs`).

Tras el bench: `docker rm -f ns-v100-df2 && docker start ninfer-volta` (la V100 no da para los dos).
