# GGUFs para la V100 de 32 GB — qué cabe y de dónde

Regla de oro: en esta V100 el modelo DEBE caber entero en 32 GB (pesos + slots de
expertos) para conservar `hit_rate 100%`, 0 swaps y decode ~110 tok/s. Un GGUF que
no entra entero va de expertos a CPU; eso colapsa el decode en dense/A4B (pagan
todo el peso por token), pero RS está DISEÑADO para expert-offload y un MoE de
pocos activos como Flash-Next sí rinde en offload (ver SKILL.md).

## Verificado en esta V100 (2026-12-03, RS 1.4.5)
- **WORKHORSE:** Qwen3.8-35B-A3B-Distill-Q4_K_M (empero-ai GGUF, 21,7 GB) + MTP head interno (`options:{"mtp":1}`): 70,3 tok/s sin MTP, **88,2 con MTP** (bench pp512/tg64), calibrado chunk 2048/short 32 (score 1,15). Tool-calls OK. mmproj-F16 para visión (base VL). Sustituye al Qwen3.6 (60,6 tok/s).
- **GigaChat4-37B-A4B-Q4_K_M** (23,3 GB, arch `gigachat4`): primera clase en RS, MTP 1 nativo, 22,9 tok/s decode / 91 prefill. Thinking ON por defecto (llega en `reasoning_content`; se corta con `reasoning_effort:none` o suficient lim_max_tokens). SIN tool-calls con `tools` en serve.
- **NO usar para agentes:** Gemma4 (RS rechaza `tools` con 400 "tools are not supported for gemma4"; prefill lento) · GLM-5.3-Flash (calibrado en V100 = 0,7-0,8 tok/s, no interactivo, greedy, sin MTP) · Bonsai 2.x-27B ternario (2.5: `prism.hadamard.weight_names 401/408` rotación parcial no soportada; 2: GPU exige anchos attn=n_embd, CPU 0,32 tok/s prefill).
- **Inkling-2-Mini: solo el quant `ggml-org/Inkling-2-Mini-IQ4_NL` (arch `inkling2_loop`). El `unsloth UD-IQ4_XS` (arch `inkling2`) carga y corre pero genera basura** (letra-sopa multilingüe, finish=length) — el forward de RS decodifica mal ese layout.
- `/api/load` de rs-serve: el model debe ser la **ruta relativa a /models con extensión** (ej. `qwen38-35b-a3b-distill/…-Q4_K_M.gguf`), no el id corto ni ruta absoluta (404 "no model in /models"). Options: ctx/mtp/kv/cache_ram/vram_margin/chunk.
- **RS persiste las `options` del ÚLTIMO `/api/load` por cada modelo entre cargas.** Si un modelo se cargó con `ctx:32768` (p.ej. para dejar VRAM a otro durante un bench) y después se le manda un prompt mayor, falla `400 prompt is too long: N tokens, the limit is 32768 (raise --ctx)` AUNQUE el serve arrancó con `--ctx 262144` — hay que recargarlo con su ctx real (`{"options":{"ctx":262144}}`). Diagnóstico: `docker logs rs-serve | grep 'settings:'` muestra el ctx activo de esa carga, no asumirlo del CMD. El patrón del bench cualitativo (cargar varios modelos con `ctx:32768` en un script) deja el último probado con ese ctx pegado.

## Demostrado en esta V100
- **Cabe (sweet spot, modelo a usar):** Qwen3.6-35B-A3B-UD-Q4_K_M (~21 GB) (en retirada: ver WORKHORSE).
- **Caben para probar:**
  - Flint `flint-UD-IQ3_XXS.gguf` (~14.5 GB) o `UD-Q4_K_XL` (~25 GB) — arch `flint`.
  - Gemma-4-26B-A4B `UD-IQ4_XS` (~13.6 GB) o `UD-Q4_K_M` (~17 GB) — arch `gemma4`.
- **NO entran enteros en 32 GB — usar expert-offload de RS (MoE de pocos activos sí rinde):**
  - Qwen3.8-Flash-Next: ~84 GB en su quant más baja (`UD-IQ3_XXS`) — MoE ~600B; bench IQ3_S a 32K =
    54,7 tok/s decode (ver SKILL.md).
  - GLM-5.3-Flash: la quant menor (`UD-IQ1_M`) sigue ~66 GB — mismo patrón MoE, bench aún por hacer.
  - DeepSeek-V4.x: GGUF completo enorme, no entra en 32 GB.
  Antes de descargar un modelo grande, comprueba su tamaño REAL (no el nombre):
  usa la tree API de HF para sumar los shards.

## De dónde (repos HF, acceso público sin token)
- **Qwen4-35B-A3B (sucesor de Flash-Next):** NECESITA RS ≥ 1.5.0 (1.4.5 rechaza
  `unsupported pre-tokenizer 'qwen4'`). **Usar el de `ggml-org/Qwen4-35B-A3B-GGUF` (3 shards, tabla
  n-gram INTEGRADA), cargando `-00001-of-00003` y SIN `--ple`** — es el que da salida coherente (también
  es la referencia de corte en llama.cpp CPU). Los **UD 2-shards de Unsloth** (`unsloth/Qwen4-35B-A3B-GGUF`)
  dejan la tabla (14,3 GiB, `per_layer_token_embd.weight`) SOLO en el shard-2 y degeneran en todos los
  motores probados (`!`/`333` repetido) — no perder tiempo con ellos. Tamaños reales del Q4_K_M de ggml-org:
  **32,9 GB totales** (10,9 MB de metadata + 27,99 GB + 4,90 GB) → no cabe entero en 32 GB, hay offload de
  expertos; el Q8_0 son ~49 GB (solo como corte de referencia). El mmproj y el head `mtp-Q8_0` (2 GB) están
  en el mismo repo ggml-org.
- `unsloth/Qwen3.8-Flash-Next-GGUF` (carpeta `UD-IQ3_XXS/`, 4 shards; el MTP head está en la carpeta
  `MTP/` del MISMO repo — `mtp-Qwen3.8-Flash-Next-shared-Q8_0.gguf`, 2,6 GB, es el recomendado y el que
  mejor aceptación tiene; se pasa con `--mtp-model`, NO con `--mtp` que solo funciona si el head va dentro
  del GGUF).
- `unsloth/GLM-5.3-Flash-GGUF` · `unsloth/flint-GGUF` · `unsloth/gemma-4-26B-A4B-it-GGUF`
- `unsloth/NemoChonk-Nano-95B-A7B-Preview-GGUF` (Mistral 5 Nano, arch `nemochonk`): `UD-IQ2_XXS` 26,76 GB
  (sha256 en `lfs.sha256` del API de HF; el repo no trae SHA256SUMS) es el único que deja presupuesto de
  pesos en V100; `magnitudedev/NemoChonk-...-GGUF` trae IQ2_XXS 29,7 / IQ3_XXS 41,0 / MXFP4 58,5 GB (los
  IQ2/IQ3 mejores de fidelidad pero 29,7 GB ya no cabe entero). Para Mistral 5 Nano el motor útil en V100
  es ninfer con su artefacto MXFP4 (ver SKILL.md); RS solo si se necesita GGUF.
- Flash-Next también en `ISTA-DASLab/...-GSQ-RCO-*` y `SC117/...-UD-GGUF`.

## Verificación de un GGUF shardeado
El shard-`00001` suele ser **~10 MB de metadata**, no material — un "download
incompleto" con shard-1 presente y minúsculo NO significa descarga a medias del
peso; significa que faltan los shards 2..N. Verifica el patrón `find <dir> -name
'*.gguf'` y lee el `ls -lh` de cada shard. Suma los tamaños reales desde la tree
API (`https://huggingface.co/api/models/<id>/tree/main?recursive=true`) antes de
juzgar si el modelo cabe en VRAM o si la descarga está completa.

## Soporte de arch en RS (1.4.5) — gotchas verificados en esta V100
- **Inkling 2 Mini: usar el quant de `ggml-org/Inkling-2-Mini-GGUF`, `Inkling-2-Mini-IQ4_NL` (17,6 GB,
  arch `inkling2_loop`) — el que RS documenta y verifica. El `unsloth` `UD-IQ4_XS` (arch `inkling2`,
  layout llama.cpp PR#32695) se carga pero genera basura (decodifica mal) en RS — no vale; reservarlo
  para ninfer. Necesita su `mmproj` (vision) por separado.
- **Gemma 4 (`gemma4`): RS NO da tool-calls** — `tools` en servir lanza el hard error 400 "tools are not
  supported for gemma4". Solo texto plano. Prefill lento (chunks 256 + round-trips host/capa por grupo de
  matmuls). No se arregla con otro quant.
- **GigaChat4-37B-A4B (`gigachat4`): soporte de primera clase en RS** — forward propio, matvecs+atención+
  caché de expertos en GPU, `--mtp 1` (draft MTP), thinking por defecto (`reasoning_content`). Q4_K_M 23,3
  GB de `ai-sage/GigaChat4-37B-A4B-GGUF`. Greedy-only y sin tool-calls documentadas → alterno de
  razonamiento, no workhorse.
- **Ternary-Bonsai-2.5-27B = Qwen3.8-27B ternario (PTQ1_0, ~6,2 GB) con `-mtp` y `mmproj` incluidos**
  (`prism-ml/Ternary-Bonsai-2.5-27B-GGUF`) — 1/3 de VRAM del Q4_K_M 27B + MTP + visión. RS verifica el
  scheme ternario PTQ1_0+Hadamard solo en Bonsai 2B/9B (`qwen35`); el 27B es la misma receta pero SIN
  verificar en RS — probar antes de confiar (el 9B falla seguro que no).

## Descargar
- Async/resumible: `hf download <repo> <ruta-al-shard> --local-dir <dest>` — deja
  un `.cache/huggingface/download/<shard>.incomplete` que es el **punto de retoma**;
  no lo borres mientras quieras seguir la descarga.
- **Gotcha: `hf download <repo> --include 'X*' .` con `.` como último argumento NO es un
  destino — es un patrón de fichero, el comando se queda clavado a 0 bytes.** El destino
  SIEMPRE con el flag `--local-dir <dir>` (la sintaxis nueva no acepta destino posicional).
  Además, con `--local-dir` el `.incomplete` vive DENTRO del destino
  (`<dest>/.cache/huggingface/download/`), no en el cache global de HF
  (`$HF_HOME/hub/.../blobs`) — para ver progreso real hay que mirar ahí, no en
  `~/.cache/huggingface`. Antes de matar una descarga "atascada", mide throughput con
  curl al CDN (`curl -sL -o /dev/null -w '%{speed_download}'` sobre la URL effective de un
  redirect 307): ~3 MB/s es normal y 33 GB ≈ 2,5-3 h; el proceso sigue vivo aunque el
  `.incomplete` parezca congelado.
- Sin login: estos repos son públicos; `curl -r 0-0` a un archivo devuelve 302
  (redirect al CDN) = acceso OK, sin necesidad de `hf auth login`.
