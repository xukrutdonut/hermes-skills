# Artifacts: catalog, swapping, adding models

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Catalogo recomendado completo del fork (Ternary Bonsai 2, Inkling 2 Mini, Flash-Next IQ3_S, 27B
orcarouter) con tamaños/sha/config y la regla DFlash2-vs-MTP: `references/catalog-models.md`.

Los **router/single-model**: una instancia mono-modelo sirve **un** `.ninfer` residente; el modo
**router** (`--models-preset`/`--models-dir`) sirve VARIOS artefactos bajo el mismo `:8090`, cada
uno elegible por id (lo que ve el desplegable de Hermes), y carga/descarga bajo demanda — ver
"Router mode" mas abajo. El artefacto bundlea weights + tokenizer + chat template + la **vision
frontend** (torre image/video), asi que un modelo vision no necesita mmproj.

| artifact | bytes | notes |
|---|---:|---|
| `qwen3_6_35b_a3b_v2.ninfer` | 22.78 GB | current prod, 139 tok/s decode, MTP |
| `qwen3_6_27b.ninfer` | 17.50 GB | dense, 54 tok/s |
| `qwen3_6_27b_nvfp4.ninfer` | 18.32 GB | dense, 55 tok/s |
| `qwen3_8_27b.ninfer` | 20.44 GB | dense, 131 tok/s |
| `qwen3_8_27b_nvfp4.ninfer` (DELETED from /models, re-download HF `neroued/*`) | 23.72 GB | 29 tok/s real text; 68 with int8 KV+MTP K=3+lm-head-draft. The 219 tok/s README figure is a synthetic-corpus ceiling (99% MTP acceptance), not real text |

The `build-v100/tests` dir is 19 GB of test binaries — delete it first whenever disk is short.

- **NVFP4 en V100 no garantiza mas velocidad**: el fork JimmyMax soporta cargar NVFP4, pero Volta
  (sm_70) no tiene computo FP4 nativo; cualquier ganancia depende de que leer menos bytes de VRAM
  supere el coste de descuantizar. Comprobar el formato realmente servido en `GET /models`
  (`meta.ftype` para pesos y `status.args` para `--kv-dtype`) en lugar de asumirlo por las
  capacidades del fork, y exigir un A/B controlado del mismo modelo, prompt y flags KV/MTP antes
  de migrar un artefacto mixto Q4-Q8 a NVFP4.

- Swap: `~/produccion/ia-services-stack/ninfer-serve.sh <file.ninfer> [ctx] [conc]` (kills + relaunches
  with the production flags, `--vision` included). LiteLLM needs no change: same port, same model id.
- **Container-version trap (verified 2026-11-09)**: the Volta fork reads **v2 only**, and HF main is
  now **v3** (`artifact-manifest.json` -> `container_version: 3`). A local `qwen3_6_35b_a3b.ninfer`
  is v3 and will NOT load; the working file is the `_v2` one. Check with
  `od -A d -t x1 -N 8 file.ninfer` -> `... 00 02`. For a new model, download the older v2 commit
  (see "Verify before building anything heavy").
- **`00 02` es necesario pero NO suficiente**: un artefacto con magic v2 puede morir igualmente en
  planificacion (`missing Use text/layers/N/moe/experts/0/gate@...`, ~0,5 s) si el directorio no es
  el que espera el plan del build. Ese error es desajuste artefacto-build, no de flags: reproducirlo
  con el CLI pelado antes de tocar `--spec`/`--vision`/`--kv-dtype`.
- **El desajuste artefacto-build tiene una SEGUNDA cara mas insidiosa: carga y planifica limpio pero
  decodifica BASURA determinista** (tokens de scripts aleatorios — CJK mezclado — tanto en `content`
  como en `reasoning_content`, identica al correr varias configs). Verificado 2026-11-25 con
  `qwen3_8_27b` denso: los artefactos pre-hechos de `neroued/Qwen3.8-27B-NInfer` (la revision original
  18,21 GB Y la DFlash2 20,44 GB, ambas v2, sha OK) decodifican basura en este build del fork por el
  CLI pelado (sin spec/draft) y por el router (bf16 e int8, MTP on/off), mientras el 35B-A3B MoE y
  gemma sirven bien. Un modelo asi parece "cargado" y responde 200, pero toda la salida es gibberish
  y el decode cae (p.ej. 15 tok/s en lugar de los 100+ del README) — NO es config, NO es descarga
  rota, es layout de bloques distinto del plan del build. **Antes de prometer "esta listo", exigir una
  salida de texto coherente, no solo `loaded`/`200`.**
- **VERIFICADO 2026-11-25: el 27B denso quiebra tambien en la conversion en-repo (build
  `ninfer-v100:60dc003-sm70`).** Convertido con el converter del propio fork (`qwen3_8_27b`, Q4/Q5
g64, v3, 17.4 GB, 1110 objetos, vision incluido) el artefacto CARGA por el router pero sigue
  decodificando la MISMA basura determinista (CJK + pseudo-palabras) en `reasoning_content` con
  `content` vacio. Tres fuentes distintas (2x neroued v2 y la conversion v3 del repo) => es un bug
  de build/runtime para la arquitectura Qwen3.5 DENSE, NO del artefacto ni de flags. La conver
  flujo no arregla: no hay ruta de quants **groupwise-int** (Q4/Q5/Q8) que funcione para el 27B plano.
  **PERO el 27B denso SI se sirve en este MISMO build via el perfil orcarouter/Swift NVFP4-FP8** (la ruta
  nativa nvfp4/fp8, no groupwise — la unica que el fork decodifica bien para Qwen3.5 dense). Verificado que
  la receta oficial `qwen3_8_27b_nvfp4_orcarouter` y el artefacto canonico del README la usan. Artefacto
  listo: `kvnxiao/swift-1.5-qwen3.8-27b-orcarouter-dflash2-nvfp4-ninfer` (v3, 22.78 GB, sha 10d8dcf9…,
  bundle: text+vision+MTP+DFlash2+proposal head), servir slot `[qwen3.8-27b]` = `spec = mtp`,
  `draft-tokens = 4`, `lm-head-draft = true`, `kv-dtype = int8` (config README, ~78 tok/s). Para el 27B
  denso usar SIEMPRE el perfil orcarouter/NVFP4-FP8, nunca groupwise-int. Flash-Next IQ3_S 125B (58 GB) exige
  ~92 GB RAM host para cache de expertos al 99% -> NO viable en este host (91 GB). El 35B-A3B MoE y gemma
  sirven bien en el mismo build.
- **Gotchas de slot para denso Qwen3.5 en el router ini** (verificado 27B): (1) el loader de la
  familia Qwen3.5 exige que el artefacto incluya el componente `vision` (falla `missing component
  vision` aunque pongas `vision = false` en la seccion) — convertir SIEMPRE `--components text,vision`
  (o text,vision,mtp como los 35B); (2) `spec = none` exige `draft-tokens = 0` (falla
  `disabled speculative decoding requires draft_tokens=0 and the full proposal head` si dejas
  draft>0); (3) sin MTP la seccion debe fijar `spec = none` (heredar `spec = mtp` global rompe).
- **Antes de re-descargar otro artefacto, probar la conversion del propio repo**: `tools/` trae
  `upgrade_ninfer_v2_to_v3.py` (solo stdlib, reescribe el indice y preserva los bytes de pesos, sin
  GPU ni 21 GB de red):
  `python3 tools/upgrade_ninfer_v2_to_v3.py models/IN.ninfer models/OUT-v3.ninfer` (~35 min para 22 GB, I/O puro:
  casi 0 % CPU; necesita 2x el tamano del fichero libre). VERIFICADO 2026-11-11 con el 35B-A3B:
  salida "weights preserved, qwen3_6.jinja installed", el `.ninfer` resultante PLANIFICA y responde
  (log `loading weights | 20.5 GiB` -> `/health ok`). Si el proceso parece colgado, mirar
  `/proc/<pid>/io` (`wchar` creciendo) antes de matarlo: escribe en un `.tmp` y renombra al final;
  el fichero final no aparece hasta que acaba. Es la via sancionada por el repo para los
  v2 "oficiales conocidos"; solo si el convertido sigue fallando el desajuste es de revision/quant/
  graft y toca cambiar de artefacto. Detalle del indice v2, whitelist y como leerlo:
  `references/artifact-compat.md`.
- Un tag de imagen en el registry NO implica motor dentro: verificar SIEMPRE antes de fiarse
  (`docker run --rm <img> sh -c 'find / -maxdepth 4 -name ninfer-serve -type f'` y
  `docker history --no-trunc <img> | head`). Un tag que solo es la base CUDA tiene `/src` y `/models`
  vacios y su unica capa util es `sleep infinity`.
- Adding your own: `/src/tools/convert` has one converter per family (`qwen3_6`, `qwen3_6_27b`,
  `qwen3_6_35b_a3b`, `qwen3_8_27b`). Same model in another quant/revision: yes. Another
  architecture: no - it needs C++ kernels + architecture registration ("the runtime is
  intentionally narrow").

### Vision (images + video)

`--vision` loads the fixed Vision GPU allocations: **+330 MiB** VRAM (28,446 -> 28,776 MiB used,
`free` 3.96 -> 3.63 GiB) at 262k context. Accepts `image_url` / `video_url` (http(s), data URI,
local path) on Chat Completions and Responses. **A media request is capped at
`min(--max-context, 32768)` tokens.** `--media-cache-mib 1024` (LRU of decoded payloads),
`--media-live-mib 2048` (BF16 patch payloads), 16 preprocess workers.
Measured on the 35B-A3B: PNG -> text in 0.2-0.9 s, 89-144 prompt tokens. Without `--vision`, media
requests return `400 vision_disabled`.

