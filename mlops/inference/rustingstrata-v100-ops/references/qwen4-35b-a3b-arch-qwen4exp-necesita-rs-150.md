# Qwen4-35B-A3B (arch `qwen4exp`; necesita RS ≥ 1.5.0)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Desde 1.5.1 el `reasoning_effort` del request entra en la línea system del template (`xhigh/high/low/off`,
`off` apaga el thinking) y se detectan las variantes de template de los GGUF de Qwen4 — el `--think false`
global deja de ser la única palanca, pero sigue siendo el default seguro detrás de pi/Hermes.

**VEREDICTO Qwen4 (05-dic-2026): los GGUFs UD de Unsloth (tabla n-gram en shard aparte) eran
el eslabón defectuoso, NO el checkpoint ni la V100.** El Q8_0 de ggml-org (tabla integrada,
misma quant que el modelo) genera texto perfecto en la V100 con llama.cpp CUDA sm_70 (offload
parcial desde NVMe): «París es la capital de Francia…». Los UD-Q4_K_M/Q4_K_XL de Unsloth dejan
`per_layer_token_embd.weight` (14,3 GiB) SOLO en el shard-2 (verificado con GGUFReader: shard-1
911 tensores, shard-2 1 tensor) y en IQ4_NL aparte — los 4 motores (RS, llama.cpp, NInfer-all,
NInfer-3090+WarlaxZ) degeneran con ellos: `!`/`333` repetido = argmax al token 0 = logits NaN por
una tabla mal integrada. NO es bf16 emulado en Volta: el Q8_0 usa los mismos kernels sm_70 y
funciona. LECCION: ante un modelo nuevo que degenera, probar PRIMERO el GGUF de ggml-org (tabla
integrada); si funciona, el problema es el empaquetado UD, no el motor ni la GPU. Rendimiento
Q8_0 en V100 ngl 12: pp128 2,9 t/s, tg128 1,26 t/s (45,6 GiB no caben — expertos por CPU).
Camino usable: Q4_K_M de ggml-org — 3 shards, **32,9 GB REALES en total** (10,9 MB de metadata +
27,99 GB + 4,90 GB); los «27,99 GB» son SOLO el shard-2. Con la tabla integrada NO cabe entero en
los 32 GB: cuenta con offload de expertos. Se carga pasando `-00001-of-00003` y SIN `--ple`
(la tabla va dentro del GGUF).

**RESULTO (05-dic-2026): el Q4_K_M de ggml-org CORRE PERFECTO y CONFIABLE en la V100 con RS 1.5.1**
(cargado vía `POST /api/load` con `{"model":"qwen4-35b-a3b-q4km-ggml/Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf"}`, 21,5 GB VRAM, sin `--ple`, sin options): respuesta coherente
(«El Tratado de Versalles … firmado en 1919»), NO el `!`/`333` del UD. Medidas: prefill 99,2 tok/s,
decode 69,2 tok/s. En `/v1/models` aparece como `Qwen4-35B-A3B-Q4_K_M` (el UD es `...-UD-Q4_K_M`,
distinguirlos).

**Los modelos "Looped" de Qwen4 (sliderforthewin/Looped-Qwen4-35B-A3B,
halofx/Looped-…-Adapter, jasontitus/loopedqwen) NO son GGUFs cargables en RS.**
Son sidecars de recurrencia (safetensors de ~3-268 MB, no pesos completos) que
repiten capas medias (T=2/3) sobre el base Qwen/Qwen4-35B-A3B intacto, y solo
corren en motores que implementan ESE grafo recurrente: vLLM + arch `qwen4_moe`
en Hopper (FP8/bf16) o sushi/MLX en Apple Silicon. RS (y llama.cpp GGML) no
implementan la pasada recurrente — descargar el adapter y esperar que RS lo sirva
es perder el tiempo (RS cargaría el base como Qwen4 normal sin loop). La ÚNICA
vía "loop" sobre GGUF es un parche runtime del propio llama.cpp
(Shokou1/Looped-Qwen4-35B-A3B-{2x,3x}-{q4,q3}: `llama-qwen4-loop.patch` repite
capas 20-23 ×2/×3 + pesos Q4_K_M 36 GB), que en esta V100 exige un build llama.cpp
CUDA sm_70 que no existe local (solo `/opt` Intel Arc/NPU), y aun con él paga el
loop entero por token con expertos en CPU. Veredicto para esta V100: la presumible
ganancia del loop (menos tokens de razonamiento en GPU grande) no compensa el
estrangulamiento; el Qwen4-Q4 single-pass ya servido es el workhorse. Ante un
request "¿puedo correr este modelo HF en mi stack?", primero distingue
**adapter/sidecar vs pesos completos** antes de prometer carga. Con 1.5.1 recompilado desde master incluye además PR #212 (fast-cpu qwen4exp
prefill en paralelo) y #201/205/209-211.

**MTP 2 CON head Q8_0 GANA +59-65 % (07-dic, RS 1.7.0)**: el GGUF Q4_K_M NO trae head integrado (`--mtp N`
sin sidecar = drafts 0, JSON `mtp:0`), pero con el companion `mtp-Qwen4-35B-A3B-Q8_0.gguf` (1,9 GB, en la
carpeta del modelo) el bench A/B/A intercalado da 132.3/130.4 vs 83.0/79.1 tok/s (aceptación 86 % con
prosa de bench; serve real 100.8 t/s con texto real, aceptación 51.5 %). El veredicto viejo ('mtp1 74 /
mtp2 61 / mtp3 48 vs 84,5') era **DRIFT TÉRMICO**: runs monótonos con la V100 bajando el SM clock
(1380→1237 MHz) bajo carga; A1≈A2 (83.0 vs 82.8) en el A/B/A lo confirma. **Benches de decode en esta
V100: A/B/A intercalado + temperatura/clock por run** (`nvidia-smi --query-gpu=temperature.gpu,clocks.sm`);
`nvidia-smi -lgc` exige root y no está disponible sin sudo en Khazad-dum. `/api/load` IGNORA
`options.mtp_model`; el serve auto-descubre el head de la carpeta con `--mtp 2` SIN `--mtp-model`
('loaded standalone MTP draft head from companion GGUF'); NO hornear `--mtp-model` global — aplica el
head ajeno a otros modelos y rompe su carga (el 27B falla `missing tensor output_norm.weight` con el
flag global, carga bien sin él). CMD del contenedor: `--ctx 262144 --kv f16 --mtp 2 --think false` (sin
  `--mtp-model`); el `--kv q4` previo degeneraba en loop a contexto largo (ver pitfall de repetición).

- `--llama-numerics` NO es una optimización: es un flag de PARIDAD con llama.cpp (activaciones q8_K, atención prefill f32, decode f16 — "attention gets much slower" según el propio help). Solo para runs de comparación de numerics; nunca para acelerar el workhorse.
- **rs-update.sh: no capturar la salida de `_do_build` con sustitución directa.** `_do_build` loguea por stdout, así que `built="$(_do_build)"` captura el log multilínea y `[ -x "$built" ]` falla con "no hay binario compilado que desplegar" aunque el build acabara `Finished` y el binario exista. La captura debe quedarse solo con el path: `built="$(_do_build | tail -n 1)"`.
- Mapa de modelos del host: el store canónico que sirve /models es `/home/arkantu/modelos-local` — el Qwen4-Q4 vive ahí en archivos reales; el resto eran symlinks a `/mnt/data/modelos/gguf`. Los GGUFs Qwen3.8 están retirados: el Distill se sirve por ninfer (pack `.ninfer`) y su GGUF ni siquiera cargaba en RS 1.7.0 (se cuelga en el load tras "not calibrated"); Flash-Next y 27B eran selección manual fuera de default. `/mnt/data/modelos/gguf` conserva copias históricas de bench (qwen4-q4km-ggml, qwen4-common) y packs sin exponer (qwen4-35b-a3b-ud degenerado, qwen4-q8 que no cabe) — purgables sin tocar el serve. Al borrar modelos, retira sus IDs de las listas `providers.<name>.models` de las configs de Hermes o quedan selecciones fantasma en el menú (el config raíz es security-sensitive para el agente; los perfiles sí se editan).

**Serve minimal + ctx por request** (no hornear `--ctx`/`--mtp-model`): `serve --models-dir /models
--addr 0.0.0.0:8080 --gpu --allowed-hosts 192.168.0.100 --think false`; cargar con
`POST /api/load` `{"model":"qwen4-35b-a3b-q4km-ggml/Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf",
"options":{"ctx":131072,"mtp":0}}` (128K = buen balance: decode 84 vs 33 a 573K; el techo real 573,4K
existe pero a ese ctx 860 expertos van a CPU y decode cae a ~33 tok/s).

**Para contexto máximo, 1M q2 es la vía para servir el Qwen4-Q4 (06-dic) — NO 1M q8**: cargado a
`{"ctx":1048576,"kv":"q8"}` entró (10880 MB KV, 9170/10240 expertos, ~683 MiB libres) pero dejó la
VRAM tan al filo que un request real de agente (prompt 50-54k con ~37 tools + buffers de prefill)
revienta: `DriverError(CUDA_ERROR_OUT_OF_MEMORY)` -> `CUDA_ERROR_LAUNCH_FAILED` -> **"the GPU
device is lost ... exiting with status 1"** -> el serve se reinicia y "se corta" la inferencia en
medio de la tarea. Con `kv:q2` (2-bit affine, 5.3x menor KV, hecho para 512k-1M) el SAME 1M usa
KV=3840 MB, `10240/10240` expertos residentes, 5.4 GB libres, hit 100%, decode ~84 tok/s intacto
y responde coherente. Balance recomendado: **kv:q4** (KV 5760 MB, 10240 expertos, 3.5 GB libres,
menos ruido en attention que q2 para tool-calling largo); q2 da mas margen (5.4 GB) pero el KV de
2 bits degrada mas los numerics de la atencion en contextos largos con muchas tools. Ambos
mantienen los 10240 expertos y respetan ~84 tok/s. Opciones del serve para contexto grande:
f16/q8/q4/q2 (sin offload de KV a
RAM de host en RS — esa palanca es solo la compresión del KV; el `--arena/--host-share` offloadean
EXPERTOS, no KV). Hornear el ctx/kv en el CMD o por request: cargar con
`/api/load` `{"model":"qwen4-35b-a3b-q4km-ggml/Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf",
"options":{"ctx":1048576,"kv":"q2"}}`. En Hermes: aunque el serve de el ctx real via `/v1/models` (meta.n_ctx), el gate de >=64k de Hermes NO se fla
solo de ese meta para los subagentes: si detecta 4096 es porque el contenedor arranco sin `--ctx` (default 4096).
Fijar `context_length` en el alias NO basta a veces; el mecanismo fiable es el override por modelo:
`hermes config set model_overrides.custom.<id>.context_window 262144` (fuerza la ventana que vera Hermes en
chat Y en subagentes/delegacion).

El contenedor rs-serve puede recrearse con `--ctx 262144 --kv q4` horneados en el CMD (KV 1440 MB/262k, 10240
expertos, ~9 GB libres, decode ~81 tok/s), en vez del CMD minimo + ctx por `/api/load`. En el recreado mantener
los 4 binds reales (`/home/arkantu/rustingstrata:/rs`, `/home/arkantu/modelos-local:/models`, `/mnt/data:/mnt/data`,
`/home/arkantu/.cache/rusting_strata:/root/.cache/rusting_strata`) y host network + --gpus all.

**Recalibración Qwen4 / MTP vs suffix (RS 1.8.2) — resultado 2026-12-13**: barrido completo en `~/.cache/rusting_strata/qwen4-recal-usrgwp9g` + doc `~/workspace/proyectos/v100-benchmarks/rustingstrata/qwen4-speculation-1.8.2.md`. Mediana tok/s (prosa / copia literal / tool-call): MTP2 95/131/116 · MTP1 102/123/109 · MTP3 80/123/101 · MTP4 60/94/84 · suffix 76/184/73 · MTP2+suffix 91/153/109. Aceptación explica todo (MTP 63 % → 49 % → 37 % al subir drafts). MTP 2 sigue siendo el óptimo; suffix solo compensa con texto literal repetido; chunk 2048 vs 4096 es indistinguible. Perfil APLICADO en producción desde 2026-12-13: MTP 2 + `--spec-type suffix` (híbrido), sobre el binario actualizado a `6e4b6381`; medido con ese binario: 95/159/112 frente a 96/132/117 de MTP 2 solo. `rs-update.sh check` compara commits, no `--version` (los builds de master comparten número). Cambiar perfil: `~/scripts/rs-serve-profile.sh {current|mtp1|hybrid|suffix} --apply` (recrea el contenedor, corta ~1 min).

**DFlash2 externo (`--draft-model`) — descartado en Qwen4/V100**: RS 1.8.4 carga el borrador (`note: loaded standalone DFlash2 draft model (layers=5, block=8, target_layers=[19,23,27,31,35])`) con `~/modelos-local/qwen4-dflash2/Qwen4-35B-A3B-DFlash2-Q4_K_M.gguf` (gufo-org, sha256 a03cca1d…), pero la aceptación sobre el target ggml-org Q4_K_M se hunde al subir drafts y el resultado es siempre peor que MTP 2: mediana prosa/copia/herramienta 82/106/82 (`--mtp 1`, aceptación 49/84/57 %), 80/128/82 (`--mtp 2`), 68/132/72 (`--mtp 3`), 53/108/57 (`--mtp 4`), 40/95/45 (`--mtp 7`), frente a 96/132/117 de MTP 2. `--spec-type suffix` sobre DFlash (`FlashCascade`) no mueve nada. La cabeza convertida por el motor desde safetensors (`STRATA_DFLASH_Q8=1` → Q8_0, 400,7 MiB) da lo mismo (83/108/80); no es problema de metadata ni de cuantización. Issues relevantes: #192 abierto (solo falta hyper-connections *densas*, no aplica a MoE A3B; el fallback `dflash.logit_scale` ya está en `src/model.rs:476`), #113 mergeado (captura = media de streams hc, ya presente), #251 (en sm_75 el decode de `bench` es ~3× el de `serve` en Qwen4: las cifras ~160-200 tok/s son de bench, no de servicio). Los borradores DFlash2 se entrenan contra un target concreto (RadixArk NVFP4 / UD-Q4_K_XL); medir siempre la aceptación antes de creer la ganancia publicada. Arnés: `rs-qwen4-recalibrate.py --dflash DIR`.

**Baseline RS 1.8.9 (Qwen4-35B-A3B-Q4_K_M, V100)**: perfil `current` (`--mtp 2`, sin suffix) y
`rs-serve-profile.sh`; carga inicial ~333 s (NVRTC + PLE NF4 en RAM); con el probe común
`bench_openai_probe.py` (pared, prompts sintéticos únicos): prefill **1.620 / 1.596 / 1.156 tok/s** a
5k/21k/84k (frente a 1.535/1.552/936 de 1.8.4 → +23 % a 84k), decode motor **73,3 tok/s** prosa y
**93,8 tok/s** código con `timings` de RS 1.8.9 (aceptación 172/453 = 38 % prosa, 225/350 = 64 %
código). El `predicted_per_second` del JSON es la cifra de decode comparable; el efectivo pared incluye
el `prompt_ms` de cada petición (en la primera, con cache parcial, suma ~2 s).

**Recalibración Qwen4 / MTP vs suffix (RS 1.8.2)**: usa `python3 ~/scripts/rs-qwen4-recalibrate.py --check` para comprobar compatibilidad sin cortar el serve. La calibración general explora `mtp=[0,1,2,4]` cuando recibe el head Q8_0 explícito: `--mtp 3` requiere una prueba por separado. `serve --spec-type suffix` admite sufijo solo (`--mtp 0`) e híbrido con MTP; contrasta prosa original y copia literal, porque el beneficio de lookup depende de la repetición. Con ventana autorizada y sin clientes, `--run` calibra a 262144/f16 en caché aislada y compara tráfico HTTP real con control MTP 2 al principio y al final; restaura el contenedor original sin instalar candidatos. Examina logs/summary y temperatura por petición antes de activar un ganador. `docker restart` solo no cambia flags explícitos del CMD.

**Calibración**: el serve NO recalibra solo si falta el JSON (usa defaults + warning "not calibrated on
this machine: run `rustingstrata calibrate --model <shard-1>`"); borrar el JSON de un modelo corrupto
(que mide sobre ceros esparsos) y regenerar con `./rustingstrata calibrate --model
/models/.../Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf` (escribe chunk/short medidos).

**La descarga del Q4_K_M ggml-org es una trampa de verificación: `du` (bloques asignados) y `ls -l`
(tamaño) MIENTEN** porque aria2 preasigna huecos de ceros y el `-c` sobre un fichero ya dañado
del run anterior respeta los rangos "ya bajados" (que son ceros) y solo rellena el resto — el shard
llega al tamaño y `du` correctos pero es ~86% ceros. Verificación que SÍ funciona: leer 4-8 MB en
varios offsets (dd | tr -d '\0' | wc -c, o md5 por offsets) — el md5 de 4096 ceros es
`620f0b67…`; bloques idénticos a ese = huecos. NO confiar en el ETag de HF para validar: los resol
URLs de HF/CDN usan claves de blob **Xet, no sha256 del contenido**, así que el `ETag` nunca cuadra
con `sha256sum` local. Validación autorizada = tamaño exacto de la tabla (10,9 MB / 27,99 GB /
4,90 GB) + magic `GGUF` (`47475546`) + carga y sonda de coherencia. SOLUCIÓN si una descarga
paralela deja el shard como fichero nombrado por su hash (p.ej. `7f76aa9f…` = el sha256 real del
shard-2 completo): ese archivo SÍ vale, bórralo a su nombre true y verifica con magic+bloques no-cero
antes de borrarlo. Borrar los `.gguf` corruptos y re-descargar ese shard solo (sin `-c`, `rm` del
`.aria2` previo).
Referencia coherente CPU: llama.cpp GGML_CUDA=OFF. Repo con todo: xukrutdonut/qwen4-v100-diagnostics.
 Los números de velocidad son reales (decode ~73-80 tok/s, prefill ~2000)
pero el contenido no — **bench de velocidad NO valida contenido: prueba SIEMPRE la salida real en DOS
motores antes de declarar un modelo nuevo usable**. Es la MISMA lección que el Inkling UD: el quant de
terceros para una arch nueva sale con layout que desplega basura determinista.

**CORTE EJECUTADO (05-dic): el checkpoint Qwen4 NO está roto — CONFIRMADO.** El `Q8_0` completo de
`ggml-org` (3 shards, ~49 GB, la tabla PLE va INTEGRADA en sus shards, no aparte) genera texto
perfectamente coherente en **llama.cpp compilado solo-CPU** (`GGML_CUDA=OFF`, kernels ggml-cpu
f64/f32, sin kernels Volta) — mis 'París es la capital de Francia'. El mismo modelo en la V100
degenera (`!`/`333`). Conclusión metodológica: `!` repetido = logits NaN (argmax cae en el token 0
del vocabulario Qwen), típico de las rutas bf16 emuladas en fp16 sobre Volta — el eslabón roto es la
V100/sm_70, NO la conversión. Verificar SIEMPRE con el corte CPU antes de culpar al modelo: un
checkpoint malo da texto incoherente variado, no un token fijo. Herramienta del corte: `llama-cli`
compilado SOLO-CPU (`cmake -B build -DGGML_CUDA=OFF && cmake --build build --target llama-cli`;
el `build/` normal suele tener solo `llama-quantize` — compilar `llama-cli` primero, con `-ngl 0
--temp 0` y prompt corto). El UD-Q4_K_M en llama.cpp CPU MURIÓ cargando (137 durante `Loading
model...`, disco USB) — la referencia coherente limpia del Qwen4 es el Q8_0 de ggml-org, la tabla
integrada. El test V100 del Q8_0 quedó sin
cerrar (carga atascada por I/O USB) — el siguiente paso es copiar los shards al NVMe y repetir
`llama-cli -ngl N` parcial; con el Q4_K_M + tabla, `-ngl 99` OOM (pesos + 14.3 GiB PLE > 32 GB) y
`-ngl 8` cargó y degeneró (`333`). Todo el diagnóstico completo (logs reales, comandos, timeline y
errores metodológicos) está publicado en el repo `xukrutdonut/qwen4-v100-diagnostics` — citarlo en
lugar de re-derivar. El calibrate del UD llegó a elegir `mtp=4` con 165 tok/s medidos —
no creerlo: midió velocidad de basura. Detrás de pi (toolset denso) entra en thinking-loop igual que
Flash-Next — `--think false` en el CMD del serve sigue siendo obligatorio (los orquestadores no pasan
`think:false` por request).

**Re-cuantizar la tabla n-gram a Q8_0: NO es vía — reconstruir el shard-2 como GGUF standalone
fracasa.** El shard-2 del UD (11,52 GB) es UN solo tensor `per_layer_token_embd.weight` [128,
160003584] en IQ4_NL; `llama-quantize` lo rechaza directo (`illegal split file idx: 1`), y
reescribirlo con `GGUFWriter` del paquete python `gguf` sale con el tensor 'past the end of the
file' (la versión actual no re-emite los bloques IQ4_NL con los offsets que los readers C++
aceptan; usar `t.n_bytes` del reader en vez de leer a EOF no lo arregla, `llama-quantize` sigue
rechazando con 'data is not within the file bounds'). La prueba limpia de "tabla a 8 bits" es
descargar el **GGUF Q8_0 COMPLETO de ggml-org** (tabla integrada de fábrica) — que además sirve de
corte CPU (ver arriba). Si hace falta re-cuantizar la tabla de un UD, hacerlo sobre el modelo
completo, nunca sobre un shard/standalone reconstruido.

El head MTP se descarga en **Q8_0, no BF16**: el draft solo propone tokens que el modelo principal
verifica, así que BF16 y Q8_0 dan salida idéntica y el Q8_0 (~2 GB) ahorra ~1,7 GB de VRAM — en
una V100 de 32 GB esa VRAM es la palanca de los expertos residentes. Q4_0 del head solo si el
calibrate muestra que el MTP no compensa (aquí eligió `mtp=0`, como Flash-Next).

Para medir un perfil que bench no puede (bench no tiene `--kv`, así que el plan 1M q8 no se
reproduce con `bench`): mide contra el serve con `/api/load` + requests reales. Decode puro: el MISMO
prompt (hit de prompt-cache, prefill ~0) con `max_tokens=512` → tok/s = completion / decode_ms. No
mezclar prefill y decode en un solo request (contamina las dos métricas) ni usar streaming para el TTFT
(ruidoso).

**Sonda de prefill (protocolo; si no, mides cola y ruido):**
- Prefill puro = prompt largo y **único** (>4k tok) con `max_tokens=1`; el número sale de `prefill_ms` y
  `prompt_tokens` de `/api/stats`, NUNCA del tiempo de pared del cliente. `serve` **no expone
  `/v1/completions`** (404 `no route POST /v1/completions`): usa `/v1/chat/completions` o `/v1/messages`.
- Espera a `busy == 0 && waiting == 0` antes de lanzar. Con el serve ocupado el wall time incluye la espera
  (212 s medidos frente a 3,4 s de prefill real) y el número es inservible.
- Anota `before = max(r["at"] for r in stats["recent"])` justo antes del request y quédate con las entradas
  con `at > before`. **No atribuyas por heurística**: filtrar por `completion_tokens <= 2` engancha peticiones
  viejas de 41 tok y devuelve `prefill_tok_s: 89`. Si no hay entradas nuevas, coge la de mayor `at`.
- Prompt sintético con líneas numeradas que no se repitan: la repetición dispara suffix/ngram y mide otra
  cosa. Comprueba `cached_tokens == 0` (si no, no es prefill puro) y `system_tokens`.
- Registra `nvidia-smi --query-gpu=clocks.sm,temperature.gpu,power.draw,power.limit` en el mismo instante que
  la medida; sin eso el tok/s no es comparable con nada (ver sección de reloj abajo).
- Sonda lista para ejecutar: `scripts/rs_prefill_probe.py` (espera a `busy==0`, atribuye por `at`, imprime 4k/16k/64k
  con `prefill_tok_s` y `cached_tokens`). Cópiala al scratch o invócala desde el skill dir; el `model` está
  hardcodeado a `Qwen4-35B-A3B-Q4_K_M` y hay que ajustarlo si sirves otro id.

Otros dos (mismos flags):
| modelo | decode | prefill 512 / 4096 | v/s ninfer |
|---|---|---|---|
| Qwen3.8-27B-UD-Q4_K_M (dense) | **23.0-23.8 tok/s** | 403 / 405 | peor (ninfer 54-131) |
| Gemma-4-26B-A4B-it-UD-IQ4_XS | **13-21 tok/s** | 101 / 65 | mucho peor |

**Lección firme de los benches:** sobre la V100, un modelo DENSE o A4B (Qwen3.8-27B, Gemma 4, inkling2_loop) sale
mejor servido por ninfer — la V100 es f16 sin int8 GEMM, y dense/A4B pagan TODO el peso por token. El
expert-offload de RS NO es universalmente malo: un MoE de pocos activos sí rinde en offload porque paga solo sus
pesos activos por token (el mismo mecanismo que hace bueno al 35B-A3B). Flash-Next (MoE ~600B) es el caso
demostrado: no cabe en 32 GB (UD-IQ3_XXS ≈ 84 GB), pero su bench IQ3_S a 32K dio **54,7 tok/s decode y 679 tok/s
prefill a 20k**, expert cache 99,5-100% (30,5 GB VRAM + ~92 GB RAM). Ese bench se corrió con la sintaxis de su
Ese bench se corrió con la sintaxis de su versión (`--ple-io ram`); en 1.4.5 el offload es automático con `--gpu` y la tabla n-gram de Flash-Next
(`per_layer_token_embd`) se pasa con `--ple <GGUF>` — comprobar `bench --help`/`serve --help` antes de
reproducir. Con 2-4 peticiones simultáneas no hay ganancia (DFlash2 atiende una a la vez).

Bench del UD-IQ3_XXS (`/mnt/data/modelos/gguf/flash-next/UD-IQ3_XXS`, 4 shards, 78 GB) con defaults 1.4.5
(`--gpu --ctx 32768 --pp 512,4096 --tg 256 --reps 3`): **decode 13-18 tok/s, prefill 57/271**, y el JSON
explica por qué: solo 12.972/24.576 expertos residentes (53 %) → 936,8 MB/token de tráfico, hit 98 % con
6.901 swaps, worker busy 55,5 ms/token. **Tuneo completo:** `--kv q8` (+`--vram-margin` bajo) sube a
decode 24,5/20,9, y `calibrate --kv q8 --mtp-model <head>` (baja chunk a 1024, liberando VRAM de prefill
1447→453 MB) da el resultado final **decode 36,7/34,8 tok/s y prefill 208/372** — residentes 12.972→13.692,
worker busy 55,5→6,7 ms/token. **El MTP head NO ganó aquí**: calibrate eligió `mtp=0`; el cuello es el tráfico
de expertos CPU↔GPU (937 MB/token), no la generación, así que el draft (acelera la verificación, no el
trasiego de pesos) no compensa en este modelo 84 GB. La palanca que mueve el decode es liberar VRAM para
más expertos residentes, no MTP. Techo real: 84 GB no caben en 32 GB, así que no esperar los 110 tok/s del
35B — quien cite "110-116 tok/s en V100" habla de un modelo que cabe entero, no de Flash-Next.

