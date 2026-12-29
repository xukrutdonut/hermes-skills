---
name: rustingstrata-v100-ops
description: Deploy and serve RustingStrata on the V100.
---

# RustingStrata (pure-Rust engine) on V100

RustingStrata = [RustingStudio/RustingStrata](https://github.com/RustingStudio/RustingStrata), pure-Rust
inference for GGUF (Qwen3.5/3.6 `qwen35moe`, Qwen3.8-Flash-Next `qwen4exp`, Inkling 2 `inkling2_loop`, DeepSeek,
GLM, Hy4, Flint, Mistral 5 Nano `nemochonk`). CUDA kernels compiled at runtime with **NVRTC 12.x** (no C++ build step). Experts that do not fit
VRAM run on CPU. Serves OpenAI/Anthropic APIs + chat page at `/`. On this homelab it is the **fast single-V100
engine**: doble de decode que Lapilli y ~10× prefill en el 35B-A3B. When to use: install/serve/bench RustingStrata
on Khazad-dum, add a GGUF model, wire it into Hermes.

**No hay build arm64 ni soporte de Pi 5.** Los releases publican solo `rustingstrata-linux-x86_64` y
`windows-x86_64.exe`; el `Dockerfile` oficial compila con `RUSTFLAGS="-C target-cpu=x86-64-v3"` sobre
`rust:1-bookworm` y runtime `nvidia/cuda:...-ubuntu24.04`, y los kernels del path CPU (`src/cpu_moe.rs`,
`src/host_attn.rs`) son SSSE3/AVX2/AVX512 más un fallback escalar — **sin NEON**. Ante "¿lo monto en la Pi 5
en Docker?": no. RS necesita host x86_64 con la GPU puesta (y el M.2 de la Pi 5 no puede mapear un BAR1 de
32 GiB, ver `pcie-egpu-diagnostics`); para arm64 usa `ghcr.io/ggerganov/llama.cpp:server` u Ollama, y el SBC
se queda como cliente del endpoint OpenAI de `:8080`.

## Deploy (Docker + NVRTC 12.x obligatorio)

Volta/sm_70 **needs CUDA 12.x NVRTC** — CUDA 13 dropped sm_70. Use the already-pulled
`nvidia/cuda:12.8.1-devel-ubuntu24.04`, mounting the binary and the GGUF dir:

```bash
docker run -d --name rs-serve --gpus all --restart unless-stopped --network host \
  -v /home/arkantu/rustingstrata:/rs -v /mnt/data/modelos/gguf:/models \
  -e LD_LIBRARY_PATH=/usr/local/cuda/lib64 \
  nvidia/cuda:12.8.1-devel-ubuntu24.04 bash -c \
  'cd /rs && ./rustingstrata serve --models-dir /models \
    --addr 0.0.0.0:8080 --gpu --allowed-hosts 192.168.0.100'
```

El mount real del contenedor VIVO es `-v /home/arkantu/modelos-local:/models` (verificado con
`docker inspect rs-serve`), no la ruta del template de arriba. Antes de recrear el contenedor,
confirma el bind actual con `docker inspect rs-serve --format '{{range .Mounts}}{{.Source}} ->
{{.Destination}}{{println}}{{end}}'` — recrearlo con el mount antiguo deja /models vacío.

Los GGUF que viven en el disco grande se exponen por SYMLINK en /models (p.ej. el UD-Q4_K_M de Unsloth
descargado a `/mnt/data/modelos/gguf/...` y enlazado desde `/home/arkantu/modelos-local/<dir>/`). Para que
el contenedor los abra hay que montar TAMBIÉN el disco grande en la MISMA ruta:
`-v /mnt/data:/mnt/data`. Sin ese mount, `ls /models/<dir>` muestra el symlink (entrada de directorio OK)
pero abrir el destino falla con `os error 2` (No such file or directory) — el `stat` del symlink desde
/models reporta el tamaño del enlace (83 bytes), no del fichero; verificar siempre con
`docker exec rs-serve stat -c '%F %s' /mnt/data/...` sobre la ruta real, no sobre el symlink. Y al
calibrate/bench de un modelo enlazado, pasarle la ruta REAL dentro del contenedor
(`/mnt/data/modelos/gguf/...`), no sobre el symlink.

**GGUF multi-shard (Qwen4 Q4_K_M)**: `--models-dir` necesita que el symlink apunte al **directorio**
de shards, no al primer shard. Un symlink de fichero `Qwen4-35B-A3B-Q4_K_M.gguf ->
...-00001-of-00003.gguf` aparece en `/v1/models` pero el primer request devuelve HTTP 503 y el log de
`rs-serve` dice `split model; open its first shard (*-00001-of-00003.gguf)`. Solución: enlazar el
directorio completo, `ln -sfn /mnt/data/modelos/gguf/qwen4-35b-a3b-q4km-ggml
~/modelos-local/qwen4-35b-a3b-q4km-ggml`, con `-v /mnt/data:/mnt/data` en el contenedor; el id servido
es `Qwen4-35B-A3B-Q4_K_M`. La primera carga de Qwen4 en RS tarda ~5 min (NVRTC + PLE NF4 10.7 GiB en
RAM host + lectura del GGUF): no confundir esa espera con un cuelgue.

### Actualizar el binario (release de RustingStudio/RustingStrata)

- `gh release list -R RustingStudio/RustingStrata -L 5`: el asset Linux es `rustingstrata-linux-x86_64`
  (se monta en `/rs`; el contenedor lo ejecuta desde `/home/arkantu/rustingstrata`).
- `gh release download vX -R RustingStudio/RustingStrata -p rustingstrata-linux-x86_64` → `chmod +x` →
  `./rustingstrata-linux-x86_64 --version` (debe imprimir `rustingstrata X`).
- Backup con el patrón del directorio: `cp -a ~/rustingstrata/rustingstrata ~/rustingstrata/rustingstrata.<version>.bak`;
  copiar el nuevo sobre `~/rustingstrata/rustingstrata` (755). El contenedor solo coge el binario nuevo
  al recrearse (`docker rm -f rs-serve` + `docker run`).
- Desde 1.8.8/1.8.9 la respuesta no-stream de `/v1/chat/completions` trae `timings` estilo llama.cpp
  (`cache_n`, `prompt_n`, `prompt_per_second`, `predicted_n`, `predicted_per_second`, `draft_n`,
  `draft_n_accepted`), útil para A/B sin parsear logs; `rs-serve-profile.sh current` sirve `--mtp 2`
  (sin `--spec-type suffix`).
- 1.8.9 mejora el prefill largo respecto a 1.8.4 en esta V100 (mismo Qwen4 GGUF): 84k 936→1.156
  tok/s (+23 %), 5k 1.535→1.620; el decode sigue muy por debajo de ninfer-volta (51,6/87,1 tok/s pared
  frente a 123,8/231,7 con DFlash2 7).

CMD mínimo: NO hardcodear `--model/--ctx/--mtp-model` en el contenedor (ver pitfalls).

SINTOMA de `--ctx` horneado global: con un modelo de techo menor cargado después (p.ej. Flash-Next tras
Distill con `--ctx 262144`), el request se queda COLGADO en `sampling:` con el proceso al ~57% CPU horas,
sin `done:` nunca; el cliente ve "se corta la inferencia". Fijar ctx por petición en `/api/load` (o por los
`options` que mandan pi/Hermes) elimina el cuelgue. Los modelos cargan
perezosamente y `POST /api/load` con `options` los fija por petición. `--network host` (no bridge con puertos
publicados: el bridge sin `-p` deja el server inaccesible aunque el contenedor esté Up).

Decisions that cost time if wrong:
- **`serve` usa `--addr`, NO `--host`** — `--host` choca con `--short` (`error: unexpected argument '--host'`).
- **`--ctx 65536` mínimo** — Hermes rechaza modelos <64K (`ValueError ... below the minimum 64,000`). El
  default de `serve` es 4096.
- **`--allowed-hosts <LAN-IP>`** para que el monitor/página responda por IP de red (sin él, requests por nombre
  dan `bad Host header: name this host with --allowed-hosts, or set --api-key`).
- **Para servir VARIOS modelos, usa `--models-dir /models` + `--model` (el default cargado), NO `--model`
  solo.** Con `serve --model X` solo, `/v1/models` lista únicamente X y el resto de GGUF de la carpeta (p.ej.
  el Inkling) nunca aparecen en el menú de Hermes. `--models-dir` hace que la carpeta ofrezca todos los `.gguf`
  y `/v1/models` los liste; el `--model` fija cuál queda cargado al arrancar. Si un `.gguf` vive fuera de la
  carpeta montada como `/models`, móvelo ahí (no añades otro mount solo para un modelo).
- **`--gpu`** carga el modelo en VRAM (expertos que no caben → CPU). El modelo carga **perezosamente al primer
  request** — justo después de arrancar `/v1/models` responde pero VRAM sigue a ~4 MiB; fuerza un request para
  ver los 22 GB reales. NVRTC compila la primera vez (~15 s).
- El GGUF vive donde el disco los monta por UUID (ver referencia disk recovery):
  `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf` (~21 GB) y `Inkling-2-Mini-UD-IQ4_XS.gguf` (~15 GB).

## Bench en esta V100 (1× V100-PCIE-32GB, CUDA 12.8 NVRTC)

Qwen3.6-35B-A3B-UD-Q4_K_M, `--gpu`, `--pp 512,4096 --tg 256 --reps 3`:
| métrica | RustingStrata | ninfer | Lapilli (Flash IQ3_XXS) |
|---|---|---|---|
| decode | **110-114 tok/s** | ~130 | ~25-50 |
| prefill 512 | **1721 tok/s** | 284-766 | 199 |
| prefill 4096 | **2730 tok/s** | — | 730 |

Key: el modelo completo entra en 32 GB (22 GB pesos + slots de expertos, `hit_rate 100%`, 0 swaps, worker busy 0
µs), por eso sin offload a CPU. El JSON del bench confirma `expert.resident 10240/10240`, `mb_per_token 583`,
`mtp:0` si el GGUF no trae drafter. Comparación y metodología igual que en los repos `v100-benchmarks-<motor>`
(ver lapilli-v100-ops para la convención de publicar resultados).

## Matriz de contexto en la V100 32G (Qwen3.6-35B, medido 2026-12-02, RS 1.4.5)

KV f16 = 1280 MB por 65536 tok (MLA compacta, ~20 KB/tok). Base fija: weights+state+scratch excl. KV = 2528 MB
(3808 − 1280) + expert slots 18662 MB. `n_ctx_train` del Qwen3.6-35B = **262144** (revelado por `/v1/models`).

| ctx | kv | plan KV | VRAM usada | estado |
|---|---|---|---|---|
| 64k (default viejo) | f16 | 1280 MB | 22924 MiB | 9,5 GB libres |
| 128k | f16 | 2560 MB | 24132 | OK |
| **256k (sweet spot)** | **f16** | **5120 MB** | **26692** | **= contexto entrenado exacto, 5,8 GB libres, expertos 100%** |
| 384k | f16 | 7680 MB | 29252 | OK, 3,2 GB libres |
| 512k | f16 | 10240 MB | 31812 | carga y responde, 683 MiB libres (roza) |
| 768k | q8 | 8160 MB | 29732 | OK |
| 1M | q8 | 10880 MB | 31972 | expulsa expertos (9989/10240) |
| 1M | q4 | 5760 MB | 27332 | OK holgado |
| 2M | q4 | 11520 MB | 31972 | expulsa expertos (9640/10240) |

Reglas: subir contexto >256k extiende más allá de lo entrenado (Rope extrapolation) y/o expulsa expertos a CPU
(ahí típico 6-13 tok/s). **El sweet spot es 256k f16: 4× el ctx de 64k, calidad 100%, 5,8 GB libres.** Probar
un escalón más alto por si no entra: bajar `--ctx` un escalón o añadir `--kv q8` (mitad KV) antes que bajar
`--kv q4` (numerics difieren). Nota: pi/Hermes rechazan modelos <64k; 262144 > 64000 OK.

En el deploy del contenedor rs-serve, el `--ctx` está en el CMD del `docker run` (entrypoint bash -c). Cambiarlo
= recrear el contenedor (`docker rm -f rs-serve` + `docker run` nuevo con el mismo bind/restart). El serve también
`--models-dir /models` lista TODOS los GGUF montados en `/v1/models` y `POST /api/load` alterna el modelo cargado:
body `{"model":"<subdir>/<file>.gguf","options":{"ctx":32768,"mtp":0,"kv":"q8",...}}` — el `model` es la **ruta
RELATIVA a /models con extensión** (ej. `qwen38-35b-a3b-distill/Qwen3.8-35B-A3B-Q4_K_M.gguf`); ni el id desnudo
ni la ruta absoluta `/models/...` valen (ambos → 404 `no model ... in /models`). El modelo cargado se ve en
`/v1/models` como el único con `meta.n_ctx`; los demás salen sin meta hasta cargarlos. Cuando pi o Hermes piden otro modelo, el serve
lo autocarga perezosamente. Para Flash-Next: el GGUF que trae la tabla n-gram es EL modelo (el 27B `-noPLE` NO la
trae; no confundirlos).

Inkling 2 Mini: **usa el quant `ggml-org/Inkling-2-Mini-IQ4_NL.gguf` (17,6 GB, arch `inkling2_loop`), NO el
`unsloth/Inkling-2-Mini-UD-IQ4_XS` (15 GB)**. El UD de unsloth es arch `inkling2` (layout llama.cpp PR#32695,
expertos NVFP4) y RS lo decodifica MAL: carga y corre (36-43 tok/s) pero escupe basura (repetición de un token
y/o letra-sopa multilingüe, `finish=length`) tanto en texto plano como con tools. El IQ4_NL de ggml-org es el
quant que `docs/MODELS.md` documenta y verificó contra llama.cpp token a token. Los 48 pasadas/token del
`inkling2_loop` (capas 6-17 ×3) lo hacen intrínsecamente caro; ninfer sirve el Inkling a ~73 tok/s y sigue
ganando para este modelo — en RS el Qwen3.6-35B es el modelo a usar.

## Qwen4-35B-A3B (arch `qwen4exp`; necesita RS ≥ 1.5.0)

> Detalle completo en `references/qwen4-35b-a3b-arch-qwen4exp-necesita-rs-150.md` (movido 2026-12-18, aligerado).
>
> Desde 1.5.1 el `reasoning_effort` del request entra en la línea system del template (`xhigh/high/low/off`,

## Mistral 5 Nano (NemoChonk 95B-A7B, arch `nemochonk`; RS ≥ 1.8.7)

RS 1.8.7 añadió el forward `nemochonk`: texto solo (sin visión ni MTP; el bloque MTP del artefacto no
se ejecuta → sin speculative decoding), tool calls y `[THINK]`→`reasoning_content`,
`reasoning_effort` low/high/max. Comprobar versión antes de prometerlo: `rustingstrata --version`
(1.8.4 NO lo soporta; `rs-update.sh` sube a la última).

- **En CUDA el GGUF MXFP4 NO carga** (sin kernels MXFP4; solo Vulkan/HIP/CPU — `STRATA_DS_GPU=0`
  para CPU). En la V100 usar un GGUF de `unsloth/NemoChonk-Nano-95B-A7B-Preview-GGUF`: `UD-IQ2_XXS`
  26,8 GB (el que el autor probó en una RTX 3060 12 GB con offload), `UD-Q2_K_XL` 38,3,
  `UD-IQ3_XXS` 41,4, Q3/Q4_K_XL ~50+ GB. Son quants IQ/Q, menos precisos que el MXFP4 de ninfer.
- **V100 32 GiB**: con IQ2_XXS casi todo cabe; con 38 GB+ los expertos que no caben van solos a CPU
  (misma mecánica que Qwen3.6). Medido en V100 con RS 1.8.8, IQ2_XXS, ctx 65536, chunk 4096, reps 2:
  **sin** FAST: pp512 43.1 / pp4096 39.5 tok/s, decode 15.0/13.1 tok/s (16.580/61.440 slots residentes,
  hit 96%, 15.6 GB de presupuesto usados); ctx 8192 no cambia el presupuesto (25.685 MiB) ni la velocidad.
  Con `STRATA_NEMO_FAST=1` y VRAM libre (25.685 MiB de presupuesto, 12.932 slots): pp512 289 / pp4096 237
  tok/s, decode 38-40 tok/s; con prompt real de 16.384 tok (`workflow/clinico_largo.txt`): prefill 268,7
  tok/s (61 s) y decode 36,5 tok/s. FAST es la palanca (×4-6 sobre no-FAST); aun así ninfer-all con el
  MXFP4 queda ~5× por delante en prefill largo (1.350 tok/s a 13k) y algo en decode (40-47 con MTP 2).
  Con ninfer-v100 cargado (24 GB) RS solo tiene 7,4 GB de presupuesto → FAST da 186/181 y 29-30.
  `--json-out` de bench no refleja el `--chunk` pedido (graba `chunk: 1`). `STRATA_NEMO_FAST=1` activa batching de expertos en GPU y atención
  dispersa >2 048 tokens (opt-in; puede cambiar los tokens generados).
- RS y ninfer comparten VRAM (32 GiB): no pueden tener modelo cargado a la vez. Para A/B, parar el
  router de ninfer o no cargar dos a la vez. Verifica la VRAM libre antes de medir (`nvidia-smi --query-gpu=memory.used`
  debe dar ~4 MiB): si `ninfer-v100` se levantó durante el bench, el presupuesto de pesos de RS cae de 25,7 a
  7,4 GB y la corrida sale contaminada (con 7,4 GB FAST daba 186/181 tok/s y 29-30 de decode).
- **Veredicto para Mistral 5 Nano en esta V100: gana ninfer-all con el artefacto MXFP4 (expertos en RAM
  host), no RS.** Config recomendada del router (`~/modelos-local/ninfer/ninfer-router.ini`, sección
  `[mistral5-nano]`): `expert-residency = host`, `spec = mtp`, `draft-tokens = 2`, `no-thinking = true`,
  `max-concurrency = 1`, `max-context = 65536` (mínimo que acepta Hermes; 32768 da ~+5-6 % decode pero
  Hermes/pi rechazan <64k). Cada sección del router = un id del menú de modelos de Hermes y sus flags se
  aplican al seleccionarlo (swap de modelo ~1-3 min, un modelo a la vez). Medido: 53,3/45,2 tok/s decode,
  1,36-1,43k prefill largo; `spec none` baja a 45,6/39,7, `draft-tokens 3` empeora, `expert-dma-share 0`
  sube el largo (47,7) pero hunde el corto, `expert-cache-adaptive` no arranca.
- **Para fijar el modelo por defecto de Hermes no edites ~/.hermes/config.yaml**: el guard de
  security-sensitive rechaza write_file/patch sobre el del perfil activo. Usa
  `hermes config set model.default <id>` y relee con `hermes config get model.default`; los ids del
  router de ninfer (`qwen4-35b-a3b`, `mistral5-nano`) también van en `providers.ninfer-v100.models` y
  `model.aliases.*` para que aparezcan en el picker.
- **Magnitude (motor) no sirve en la V100**: su backend CUDA es solo Ampere+ y esta máquina no tiene ICD
  Vulkan de NVIDIA instalado (solo la iGPU Intel en `/usr/share/vulkan/icd.d`), así que caería a CPU/iGPU.
  Los GGUF de `magnitudedev/NemoChonk-...-GGUF` (MXFP4 58,5 GB lossless, IQ3_XXS 41,0, IQ2_XXS 29,7 con
  Block-GPTQ y head MTP embebido) no mejoran a RS: 29,7 GB ni cabe en el presupuesto de 25,7 GB y RS
  ignora el MTP en `nemochonk`.

## Prefill en esta V100: reloj y potencia antes que flags

El prefill es **compute-bound**: escala casi lineal con el SM clock. En esta tarjeta
`/opt/v100-fan/thermal-guard.py` deja `PL_NORMAL=130 W`, baja a `PL_HOT=120 W` al pasar `TEMP_HOT=78 °C` y
vuelve a 130 W en `TEMP_COOL=68 °C`; a 80-81 °C el reloj se queda en **~937 MHz de 1.530** y el prefill paga
ese ~40 % aunque los flags sean correctos.

Verificado en vivo sobre el mismo serve y la misma carga: a **77 °C / 107 W el reloj sube a 1.365 MHz** y el
prefill recupera su techo; la pérdida no es gradual, es el escalón de `TEMP_HOT=78 °C`. Corolario práctico:
antes de normalizar por reloj, lee `nvidia-smi -q -d PERFORMANCE,POWER` en el mismo instante
(`Current/Requested Power Limit`, `Clocks Event Reasons`, `Graphics`) — con temp < 78 °C y PL 120 W el reloj
ya está casi al máximo y atribuir el resto a flags es un error. Los `Clocks Event Reasons Counters` de esta
tarjeta salen corruptos (valores absurdos tipo 1,4e16 µs): usa el estado instantáneo, nunca los contadores.

El **control del ventilador** (Noctua NF-F12 iPPC-3000 con PWM hardware en GPIO12
sobre rpi3b-1 .101, lazo por temperatura objetivo en `/opt/v100-fan/fanctl.py`,
override y curva duty→temp medida) está en `references/v100-fan-control.md`. Dato
clave: esta tarjeta hace throttle SW (bit 0x20) a 79-80 °C; las reglas de ese
archivo mantienen el reloj con el minimo de rpm.

- Normaliza antes de culpar al motor: `tok/s_esperado ≈ medido × 1530 / clock_actual`. Si tu medida ya cae bajo
  ese techo, `--chunk`/`--kv` no tienen nada que rascar y la palanca es térmica o de toolset.
- **Baseline real de este serve** (RS 1.8.4, Qwen4-35B-A3B-Q4_K_M, `--ctx 262144 --kv f16 --mtp 2 --spec-type
  suffix`, 937 MHz / 120 W): 5.148 tok de prompt → 3.354 ms = **1.535 tok/s**; prompt de agente de 81.400 tok →
  65,25 s = **1.247 tok/s**; live a 30.659 tok = 1.301 tok/s. Pasar de ~2.000 en esta misma tarjeta exige
  recuperar reloj, no cambiar de engine.
- **El coste por turno lo manda el toolset, no el motor**: las peticiones de agente de este host llegan con
  `system_tokens` ≈ 26.400. Cada turno nuevo paga esos 26k antes de nada; recortar system/tools reduce el prefill
  percibido más que cualquier flag. Mira `system_tokens` en `/api/stats.recent` antes de optimizar el serve.
- Antes de tocar `--chunk` (default 4096) prueba `8192`/`16384`/`dynamic` con el mismo prompt y anota reloj por
  run; el chunk solo se nota cuando el reloj está estable.
- Cifras publicadas de otros motores: `references/v100-prefill-comparison.md` (tabla de 8 engines en V100-SXM2,
  cómo normalizar por reloj/potencia y el protocolo A/B en la MISMA tarjeta antes de atribuir una ventaja al motor).

## RS sobre AMD / Vulkan

El soporte `--backend vulkan` de RS sobre Polaris (RX 480) —trampas de entorno RADV, `~/.drirc`, benchmarks y modelos que caben en 8 GB— vive en el skill **`rx480-polaris-ops`**. Este skill queda para la V100/CUDA.

## Conectar a Hermes (provider OpenAI-compatible)

RS expone `/v1` OpenAI sin clave en :8080. Añade provider + alias con `hermes config set`:
```bash
hermes config set providers.rustingstrata.api http://127.0.0.1:8080/v1
hermes config set providers.rustingstrata.api_key ''
hermes config set providers.rustingstrata.models '["Qwen3.6-35B-A3B-UD-Q4_K_M"]'
hermes config set providers.rustingstrata.discover_models true
hermes config set model.aliases.rustingstrata.provider rustingstrata
hermes config set model.aliases.rustingstrata.base_url http://127.0.0.1:8080/v1
hermes config set model.aliases.rustingstrata.model Qwen3.6-35B-A3B-UD-Q4_K_M
hermes config set model.aliases.rustingstrata.api_key ''
hermes config set model.aliases.rustingstrata.context_length 65536
```
Verif: `hermes chat -m rustingstrata -q "..."` (responde; si falla con "below the minimum 64,000" falta `--ctx`
64K en el serve o el `context_length` en el alias).

Pitfalls de config Hermes (costaron este despliegue):
- **`HERMES_PROFILE=localai hermes config set ...` NO cambia el archivo de destino** — escribe siempre en el
  perfil activo. El flag **`hermes --profile <name> config set ...` SÍ lo hace** (verificado: escribe en
  `~/.hermes/profiles/<name>/config.yaml`). Para configurar OTRO perfil: usa el flag `--profile`, o edita el
  archivo directamente (ese archivo no está protegido por el guard de security-sensitive, solo el del default),
  o `hermes profile use <name>` primero.
- Tras editar providers/alias, el menú y el picker **no reflejan el cambio hasta reiniciar el gateway**
  (`systemctl --user restart hermes-gateway` desde un shell fuera del proceso — el agente no puede reiniciarlo
  todo solo; hacerlo desde el agente corta la sesión). El CLI `hermes chat -m <alias>` lee la config al vuelo,
  pero la UI/model-picker no.
- El alias `context_length` es la forma más robusta de que Hermes vea el ctx correcto (no confiar solo en
  `/v1/models` del proveedor).
- **El id que sirve `/v1/models` para un GGUF multi-shard es el nombre de fichero SIN el sufijo
  `-00001-of-0000N`**: el Qwen4-Q4 sale como `Qwen4-35B-A3B-Q4_K_M`, NUNCA `...-00001-of-00003` (eso es el
  fichero `.gguf`, no el id). Copiar el nombre del fichero a una config crea una selección FANTASMA. Síntoma
  real de un alias con id fantasma, partiendo de VRAM vacía: el gateway/orquestador falla con **`HTTP 503
  {'error': {'message': 'no model loaded'}}`** y reintenta hasta `Provider unavailable`, mientras el CLI
  `hermes chat -m <alias>` SÍ responde — porque el id fantasma NO dispara esa lazy-load (el serve solo
  autocarga el id real), y el CLI solo funciona si el modelo ya quedó residente por otro camino (mapo suelto
  con modelo cargado). No confundir el 503 con "el serve no arrancó": lee el log del gateway (`journalctl
  --user -u hermes-gateway.service | grep -A2 503`) para ver `model=<alias>` + el id exacto, y compara con el
  id real de `curl /v1/models`. Al migrar el modelo de trabajo, corrige TODOS los consumidores a la vez —
  alias y `providers.<name>.models` de Hermes, `ui-preferences.json` (model-presets/favorite-models de la
  UI del desktop), `models.json`+`defaultModel` de cada perfil pi, y `model.pi` del `prefs.js` del widget de
  Zotero — no solo el que tienes delante; un id con shard residual en uno solo vuelve a morder como "el
  modelo no aparece" y el default (el id correcto) falta del picker. Verificar al final: `grep -rn
  <id-fantasma> config.yaml ui-preferences.json` debe dar 0 hits y el picker lista solo el id real. La
  corrección en config+UI no requiere reiniciar el gateway (relee la config al vuelo), pero el model-picker
  abierto no lo refleja hasta reiniciar `hermes-gateway`.

## Novedades upstream: cómo enterarse y qué añade cada release

- **Para el detalle, consulta la API de GitHub, no la página de releases.** `rs-update.sh check` dice
  si hay commit nuevo; lo que trae se ve con `curl -s 'https://api.github.com/repos/RustingStudio/RustingStrata/releases?per_page=4'`
  (body = resumen parcial) y, sobre todo, con `.../pulls?state=closed&per_page=50` filtrando `merged_at`:
  el título del PR describe el cambio real. La página de commits web renderiza mal por el extractor;
  la API devuelve `sha`, fecha y mensaje limpios.
- **Añadidos recientes presentes ya en el binario** (no los repitas como novedad ni los busques como
  flags inexistentes): `--jinja` / `--chat-template FILE` (prompt por template Jinja del GGUF o propio,
  alternativa al renderizador interno), `serve --router FILE` + `--default-model` (varios modelos en un
  serve, cargados de uno en uno; alternativa a `--models-dir` perezoso), `/api/stats` (progreso de prefill
  por request), `/health` con modelo y ctx, `--think-temp`/`--answer-temp` (temperatura distinta dentro y
  fuera de `think`), `--kv turbo3` (3 bits reales), `--chunk dynamic`, visión con vídeo (Qwen3-VL/Gemma 4).
- **RPC multi-máquina (`rpc-worker` + `--rpc HOST:50052`, `STRATA_RPC_KEY`) está documentado como NO
  probado con MoE ni con MTP, y sin cifrar.** No lo propongas para el Qwen4-35B-A3B (justo el caso no
  validado): es para densos repartidos entre dos hosts. Si el usuario quiere sumar la GPU de otro nodo,
  dilo como promesa, no como característica.
- Un flag nuevo del release no es una mejora de rendimiento medida: A/B intercalado (prosa / copia literal
  / tool-call) antes de hornearlo en el CMD del contenedor.

## Overlap con otros motores V100

Este skill convive con `lapilli-v100-ops` (Basalt port, FP8-NVFP4 casi inútil en Volta) y `ninfer-inference-ops`
(el runtime clásico :8090). RustingStrata es hoy el que mejor rendimiento da en GGUF para la V100 de 32 GB. En
este host ninfer y RS no coexisten con modelo cargado a la vez (misma VRAM) — el arranque solo debe levantar UNO
(RS en :8080 con `--restart unless-stopped`; en producción el :8090 lo sirve el contenedor `ninfer-volta` y `rs-serve`
queda parado, así que al benchear RS hay que parar antes `docker stop ninfer-volta` y volver a arrancarlo al final;
la unidad systemd `ninfer-v100` ya está deshabilitada).

## Pitfalls

> Detalle completo en `references/pitfalls.md` (movido 2026-12-18, aligerado).
>
> **Un proceso `rustingstrata chat` lanzado con `docker exec` puede quedar HUÉRFANO si el wrapper se

