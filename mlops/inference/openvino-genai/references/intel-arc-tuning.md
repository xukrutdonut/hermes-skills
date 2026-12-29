# Intel Arc iGPU LLM tuning (OVMS / OpenVINO) — contenido absorbido

## The TOPS trap
Marketing TOPS (e.g. Core Ultra 9 285H: ~99 INT8 sumando CPU+GPU+NPU) describe dense matrix peak, not autoregressive decode. Decode is **weight-bandwidth bound**: bandwidth_used = active_params x bytes_per_param x tok/s. For a 30B-A3B int4 on DDR5-5600 dual channel (~65-70 GB/s real): ~1.7 GB/token at 22 tok/s = 37 GB/s, so the realistic ceiling is 35-40 tok/s. State that up front instead of hunting drivers.

## Before proposing anything, measure both halves
- prefill: TTFT with **unique** prompts (any repeated prefix hits the prefix cache and fakes 6000 tok/s).
- decode: time between first and last streamed delta, not total wall (else prefill contaminates it).
- Use streaming SSE and count `content` + `reasoning`/`reasoning_content`; reasoning models hide tokens in other fields and skew counts. If a harness only reads `content`, every reasoning model reports zero TTFT and the summary dies with `StatisticsError: no median for empty data`.
- Download IR repos with `aria2c -x16` on the largest `*.bin` (4.5 GB); `hf download` crawled at ~2 MB/s while aria2c pulled ~90 MB/s on the same link. Pull the small files with `hf download --exclude <bin>` and the big model blob with aria2c in parallel.
- Check the repo layout BEFORE downloading: classic Optimum repos ship one `openvino_model.xml/.bin`; newer native repos (e.g. `OpenVINO/gemma-4-*`) ship `openvino_language_model.xml/.bin` split from `openvino_vision_embeddings` and `openvino_text_embeddings`. Inspect the file list (or `openvino_config.json`) first.

## Levers that actually pay
1. **Continuous batching**. OVMS scaling measured on Qwen3-30B-A3B-int4 (128 tok per request): n=1 12.7 tok/s aggregate, n=4 53.8, n=8 62.3, latency per request roughly flat. Keep `max_num_seqs` aligned with orchestrator concurrency — do NOT over-provision it or split across two containers:
   - **One OVMS container beats two on the same iGPU** (`Qwen3B-4B-int4-ov`, 2 concurrent requests): 14.01s cold / 6.70s warm on a single container vs 17.73s cold / 10.75s warm split across two containers (+27% cold / +60% warm slower, because continuous batching cannot span processes and weights/KV cache are duplicated).
   - **`--max_num_seqs 2` vs `4`**: raising it gives no latency gain at n=1/n=2 and slightly degrades n=4 warm. Keep it 2 when orchestrator concurrency is 2.
2. **Prefix cache** (`cache_size: N`): repeated system prompt/long context turns a 35 s cold turn into 4 s.
3. **Smaller active-param model** — only for chat, only if it does not burn reasoning tokens (see A/B below).
4. NPU (`/dev/accel/accel0`): ~13 TOPS, fine for embeddings/rerank, cannot host a 16 GB LLM.

## Levers that do NOT pay (measured)
- `KV_CACHE_PRECISION=u8`: noise (decode is weight-bound, KV is small). `PERFORMANCE_HINT=LATENCY` was identical to THROUGHPUT on an old LLMPipeline bench; in the OVMS mediapipe graph `THROUGHPUT` can crash long-prompt prefills — keep `LATENCY`.
- `NEOReadDebugKeys + OverrideMaxMemAllocSizeMb`: no effect on LLM throughput.
- llama.cpp Vulkan on the same iGPU: at/below OVMS. vLLM-XPU: cannot load `*-int4-ov` weights (needs AWQ re-quant), immature.
- Updating drivers: check first (`docker exec ovms --version`); OVMS `latest-gpu` already ships a newer OV than the host pip.

## Recipe: A/B a second OVMS instance without touching production
1. `config.chat-fast.json` pointing at the candidate model, `target_device: GPU`.
2. Copy the compose service, change port + `config_path` + separate cache volume, add `profiles: ["<name>"]` so plain `up -d` ignores it.
3. `docker compose --profile <name> up -d <svc>`; poll `/v1/models`.
4. Pitfalls: OVMS refuses an HF-converted IR flat in `base_path` ("No version found for model in path") and rejects `base_path: /models` with IR in `1/` — bypass with `--model_name X --model_path /models/X/1`; duplicate host port (`ss -ltnp` first); `reasoning_parser: "harmony"` fails on OVMS 2026.x — use `gptoss` (valid: qwen3, gemma4, gptoss, onyx, minicpm5, lfm2); keep max 2 LLMs resident per iGPU (3 → i915 GPU HANG), 2 models cost ~30% prefill on the first.
5. **Native bimodal IR (gemma-4 etc.) is NOT loadable via the text `HttpLLMCalculator` graph** — split per-layer KV state (`inputs_embeds`, `per_layer_inputs`, ...). Renaming/copying a graph.pbtxt does NOT help; it needs the native/VLM serving path.

## A/B: fewer active params does NOT mean lower latency (2026-11)
Measured LFM2.5-8B-A1B-int4-ov (~1.5B active) vs Qwen3-30B-A3B-Instruct-int4-ov, same iGPU, alone: Qwen3 21.9 tok/s / 190 prefill / **2.8 s, 36 tok** short JSON; LFM2.5 41-43 tok/s / 560 prefill / 6.7 s, 244 tok. With the 30B also resident, LFM2.5 drops to 21 tok/s.

Rule: **judge per-request latency (tokens emitted x tok/s), never tok/s alone.** Hybrid-reasoning MoEs win raw tok/s and lose wall clock (240-390 reasoning tokens on trivial asks); they answer in English unless the prompt fixes the language. `preserve_thinking` only trims history; a "do not reason" prompt made it worse (93 vs 74 tokens).
Second rule: **one LLM per iGPU** — a second model on a separate OVMS instance drops the fast one 43→21 tok/s. Only the available `OpenVINO/*int4-ov` list matters: of 123 repos only 7 are MoE and LFM2.5-8B-A1B is the smallest-active.

## Reference numbers (Arrow Lake-H, Arc 140T 128EU, 96 GB DDR5-5600)
Qwen3-30B-A3B-Instruct-int4-ov on OV GPU: ~21-22 tok/s decode, ~155 prefill (two residents) / ~210-360 alone, TTFT 6k ctx ~16-30 s cold, ~0.3-0.9 s with prefix cache. gpt-oss-20b-int4-ov: prefill 235 (1.5x Qwen) but decode 15-16 and 147 reasoning tokens → 10.6 s vs 3.5 s per short turn. Prefer Qwen unless long-input/short-output with reasoning off.

## Modelos vision/bimodales nativos NO van en OVMS mediapipe
Los repos `OpenVINO/*-ov` nativos bimodales (`openvino_language_model.xml` + `openvino_vision_embeddings` + `openvino_text_embeddings`, p.ej. gemma-4-26b) NO los sirve el `HttpLLMCalculator` (espera un único `openvino_model.xml` Optimum clásico en estado: attention_mask/position_ids/inputs_embeds/per_layer_inputs). Síntomas: "Default version: 0 for model ... not found" y "Mediapipe graph name ... is already occupied". Para solo texto, usa un repo Optimum clásico (`openvino_model.bin` único): verifica `tree/main?recursive=true` y que exista `openvino_model.bin` (no `openvino_language_model.bin`) antes de descargar 14-28 GB.

## Contexto máximo: lo fija el IR, no OVMS
No existe knob de OVMS/HttpLLMCalculator para subir la ventana: el runtime lee `max_position_embeddings` de `config.json` del IR (`openvino_config.json` no lo trae). Editar el JSON a mano NO basta (RoPE/embeddings precalculados a la ventana original); para superar el nativo hay que reexportar con `--rope-scaling`/YaRN o cambiar de modelo. Ventanas reales de los IR en `/mnt/data/modelos/openvino/ir`:
- `Qwen3B-4B-int4-ov`: 40 960 (por eso Hermes exige override a 65 536 con techo de compresión 20k para delegar).
- `Qwen3-1.7B-int4-ov`: 40 960; el router `auto` le pone `ctx: 32768` para no pasar de ese límite.
- `Qwen3-30B-A3B-Instruct-2507-int4-ov`: 262 144 → arregla el gate de 64k sin trampas a ~21-22 tok/s, 4/4 tool-calls (es la opción de calidad si se acepta esa velocidad).
- `LFM2.5-350M-int8-ov`: 128 000 pero 350M es demasiado débil para subagentes.
- `Qwen3.5-4B` / `Qwen4-*-A3B`: Qwen3.5-4B (marzo 2026) es híbrido Gated DeltaNet + visión (no servible por mediapipe); Qwen4 solo existe como 35B-A3B (no cabe en 8 GB ni Arc práctica).

## MTP / DFlash / DSpark no existen en OVMS
El `HttpLLMCalculator` no expone decodificación especulativa ni cabeza MTP; el draft-model con Qwen3-0.6B medía ~30 % de regresión en prompts largos. Para ~40 tok/s en la iGPU la única vía medida es menor parámetro activo (`LFM2.5-8B-A1B-int4-ov` 41-43 tok/s, pero 6,7 s vs 2,8 s por turno corto por reasoning) o aceptar ~21 tok/s del 30B. La aceleración real (MTP, DFlash/DFlash2, DSpark, Eagle3) está en llama.cpp/NInfer (ver `rx480-polaris-ops` y `ninfer-inference-ops`).

## >100 tok/s en la iGPU Arc es físicamente imposible con un modelo útil
La Arc Xe2 va sobre DDR5 (~70 GB/s); decode bound por ancho de banda: techo real ~40 tok/s (LFM2.5-8B-A1B, 1,5B activos, da 41-43). Para >100 hace falta un denso ~0,6-1B (Qwen3-0.6B → ~110-130 est.). Si el usuario pide >100 con potencia, la vía es la V100/ninfer (gemma-4-26B a 207 tok/s), no la Arc.

## RAM de host: la iGPU unified-memory drena RAM del host (shmem/GTT), no RSS
Un LLM grande residente en la Arc reserva **RAM del sistema** (el driver xe usa shmem/GTT como respaldo de la VRAM compartida) y esa huella NO aparece como RSS del contenedor OVMS (puede mostrar ~2 GiB). Medido 2026-11-21 (Qwen3-30B residente): al parar OVMS, MemAvailable saltó de 0,4 a 19,9 GB, Shmem bajó 7,6 GB y se liberó ~5,5 GB de swap. Al diagnosticar "qué ocupa la RAM" cuenta el shmem del iGPU como suyo; para liberar RAM de host, PARA OVMS (o descarga el LLM del iGPU). Un LLM residente compite con ninfer/otros por el presupuesto de RAM.

## Cargar un LLM en OVMS cuando el check de RAM lo rechaza
`ovms-model` (`~/.local/bin/ovms-model`, invocado por `ovms-mgr.sh`) exige `MemAvailable >= MIN_AVAIL_GB` (por defecto 22 GB) y usa `curl -sf --max-time 30`. Dos falsos muros al cargar Qwen3-30B con la RAM apretada:
- **El check no ve el swap**: con zram 48G el modelo cabe igual en swap. Override por env: `MIN_AVAIL_GB=12 bash ovms-mgr.sh load Qwen3-30B-A3B-Instruct-2507-int4-ov` (`MIN_AVAIL_GB=${MIN_AVAIL_GB:-22}`). No hay que liberar RAM ni matar ninfer; se mapea a swap (zram) y sirve, solo con más latencia en frío.
- **"reload rechazado por OVMS" es un falso negativo**: OVMS acepta el reload pero cargar un 30B en frío tarda MÁS de los 30 s del `curl --max-time`, así que el script muere con `die "reload rechazado"` aunque la carga siga. Tras ese error NUNCA des por muerto el load: comprueba `curl localhost:8006/v1/config` (estado `AVAILABLE`) o `docker logs ia-gpu-intel-openvino`. Fix de raíz: sube el `--max-time` de `reload()` a ~180 s.
- OVMS arranca SIN modelos (config vacía, `/v1/models` → `{}`): cargarlos a mano con `ovms-mgr.sh load <modelo>` tras cada arranque.

## OVMS mediapipe graph: palancas medidas (Qwen3 y LFM)

- **La palanca real es el tamaño del modelo**, no los flags del grafo. `Qwen3-1.7B-int4-ov` (repo `OpenVINO/Qwen3-1.7B-int4-ov`, wrapper mediapipe con `chat_template.jinja` extraído de `tokenizer_config.json` + `graph.pbtxt` clonado de la 4B y entrada en `mediapipe_config_list`) dio ~2,2× decode y ~1,8× concurrencia sobre `Qwen3-4B-64k-int4-ov` en la misma sesión (29 vs 13 tok/s; conc8 162 vs 92 tok/s agg). Usa siempre `chat_template_kwargs.enable_thinking=false` en Qwen3 o el presupuesto se va en `reasoning_content`.
- **`PERFORMANCE_HINT=THROUGHPUT` en el `graph.pbtxt` de mediapipe crashea OVMS** con prompts largos (se observó con 4B y LFM); deja `LATENCY` y no lo toques sin una instancia de prueba.
- **`max_num_seqs: 8` en Qwen** (subido desde 2) es estable pero no da mejora medible de throughput concurrente; déjalo alineado con el cap del router, no lo presentes como optimización.
- **`max_num_batched_tokens: 4096` perjudica el decode en Qwen** (~22 vs 29 tok/s en 1.7B; 10,4 vs 13,2 en 4B) con prefill casi igual. No lo pongas en los Qwen.
- **LFM2.5-350M-int8-ov crashea con prompts >~500 tokens** (`RemoteDisconnected`) incluso con KV estático de 1 GB; se corrige con `max_num_batched_tokens: 4096` en su `graph.pbtxt` (junto a `max_num_seqs: 4`, `cache_size: 1`). Desde entonces prompt de 1152 tok a 3816-5273 tok/s, decode ~77-82 tok/s, conc8 ~278-300 tok/s agg, sin reinicios.
- **Descubre opciones del calculator** copiando `libovms_mediapipe_runtime_shared.so` del contenedor al host y pasándolo por `strings` (no hay `strings` en la imagen): aparecen `max_num_batched_tokens`, `prompt_lookup`, `max_num_seqs`, `cache_size`, `dynamic_split_fuse`, `enable_prefix_caching`.
- **Metodología de bench**: usa un `nonce` distinto en cada prompt para no medir el prefix cache; mide decode con tokens generados/tiempo y prefill con `usage.prompt_tokens` de un prompt único; la iGPU compartida varía ±20 % entre corridas, así que compara A/B en la misma sesión y no persigas diferencias menores. Para aplicar cambios del `graph.pbtxt` hay que reiniciar OVMS; cada reinicio cuenta en `RestartCount`.

## Environment gotchas (SYCL)
- llama.cpp SYCL builds need `source /opt/intel/oneapi/setvars.sh` (UR loader) + `ONEAPI_DEVICE_SELECTOR=level_zero:gpu`; a bare `gpu` aborts "Incomplete selector". First run JIT-compiles kernels and can exceed 6 min at 96% CPU.
- `sycl-ls --ignore-device-selectors` prints nothing when the oneAPI env is not sourced — that is not a missing GPU.
