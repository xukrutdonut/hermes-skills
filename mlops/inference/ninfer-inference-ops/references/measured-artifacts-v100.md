## Artefactos medidos en la V100 (2026-11-11, ninfer-serve :8090)

Bench por streaming (`/v1/chat/completions`, `stream_options.include_usage`, greedy, sin thinking):
decode real = `(completion_tokens-1)/(total-TTFT)`, no la cifra de resumen del CLI.
Para repetir la medida: `scripts/bench_openai_stream.py <etiqueta>` (tres pruebas: corto, prompt
~1,1k y generacion de 400 tokens; acepta `--url` y `--model` para LiteLLM o vLLM).

**El throughput no basta para comparar modelos: el bench de CALIDAD es lm-evaluation-harness contra
el endpoint (`local-chat-completions`, template + tokenizer del arbol del modelo).** Receta completa e
intentas (deps, base_url completa, traba de `openai-completions`) en
`references/lm-eval-against-ninfer.md`.

**Bench de calidad medido 2026-11-25 (GSM8K 0-shot, limit 100, flexible-extract, seed 42), cada
modelo con su tokenizer/template nativo via router :8090:**
| modelo | GSM8K | decode corto | decode sostenido | prefill |
|---|---|---:|---:|---:|---:|
| Bonsai 2 27B (ternario 1.58-bit, dflash2 K5) | 56 % | 102.8 | ~62-82 | 659 |
| orcarouter 27B (denso NVFP4/FP8, mtp K4) | 65 % | 78.5 | ~62 | 659 |
| Gemma 4 31B (denso QAT+MTP) | **80 %** | ~65 | — | — |
El denso NVFP4 razona mejor que el ternario; Gemma-4-31B gana en calidad a ambos (y supera al 26B
MoE que ya servias). Bonsai es el mas rapido en decode pero pierde calidad (razonamiento ternario).
**Inkling 2 Mini: NO LO SIRVE el fork JimmyMax; SÍ lo sirve el fork ashalliants (2026-11-28).** El motor JimmyMax parcheado (v1.7.2-56 y el rebuilt v1.8.0) reconoce y acepta `--spec dspark`, pero NINGUN artefacto Inkling carga en el — ni los WaveCut (APEX-I/UD-IQ4_XS: `missing dspark/fuse` en el plan), ni la conversion propia, ni siquiera la Warlaxz q8 (`Qwen3.5 config: text config: missing architectures`). Persiste aun inyectando `architectures` al `conversion.json` EXTERNO: el binario lee la config DENTRO del `.ninfer`, no el JSON junto al fichero — no perder tiempo editando ese JSON. La raiz es el toolchain de conversion del propio JimmyMax (6 fallos encadenados: tie_word_embeddings, spec dspark en parser+switch, receta `inkling2_gguf` sin cablear, `gguf_blocks.py` sin MXFP4). El camino que FUNCIONA es el **fork `ashalliants/ninfer-3090`** con release prebuilt V100 y su artefacto `Warlaxz/Inkling-2-Mini-NInfer-V100` (q8): sirve Inkling-2-Mini completo (razona, responde) en :8091. Receta completa y pitfalls en `references/ninfer-forks.md` (seccion ashalliants).
**ashalliants 0.21.0 (`ninfer-v100-linux-x64-0.21.0-rtx3090`) NO carga artefactos `-ninfer-v3`**
(planea y muere: `FATAL ... unknown member bos_token_id` en la config). Distinguir formato por la
presencia de `name.ninfer.conversion.json` (existe = v3/jimmymax; ausente = viejo/ashalliants) y
bench/servir solo los sin conversion.json en ese binario. El contenedor ashalliants (v0.21.0,
:8091) sirve un solo modelo por instancia (p.ej. `qwen3_8_27b.ninfer`).
**Bench de motores 2026-11-28 (V100 sola, 200-palabras/256 tok, greedy, timings nativos de la API —
ver `predicted_per_second`/`prompt_per_second` en el JSON, no hace falta streaming ni cálculo manual):**
ashalliants 0.21.0 -> qwen38-35b-a3b-distill-noproposal **130,5** tok/s decode (312-426 prefill);
qwen3_8_27b 36,0; swift-1.5-27b-dflash2 25,2; Ternary-Bonsai-2-27B 26,2. jimmymax 1.7.2-56-inkling (imagen
`ninfer-v100:v1.7.2-56-inkling`, binario `/build/apps/ninfer-serve`) -> gemma-4-26B-A4B-v3 **136,7**
(271-402 prefill), qwen38-35b-a3b-distill **129,1** (574-605). Ambos motores rinden parejo en los
modelos que ambos cargan; los artefactos NUEVOS no cargan en ninguno de los dos (ver errores abajo).
**Errores de compatibilidad artefacto-motor adicionales**: `missing output_gate_type` = config
Qwen4Exp/Flash-Next más nueva que el binario (ashalliants 0.21.0 rechaza los Flash-Next v3 aunque se le
pase `--kv-dtype int8`); `SparseMoe NVFP4 expert banks need an sm_120a build` = artefacto NVFP4
convertido contra un build sm_120a (Qwen3.6-35B-A3B-NVFP4-v3), el motor sm_70 no lo sirve —
reconvertir para sm_70; los v3 convertidos hoy (Inkling-2-Mini APEX y q8, recipe `inkling2_gguf`)
rechazan el motor 1.7.2 con `missing logical parameter dspark/fuse` → exigen el 1.8.0. La receta para
bench de un motor con contenedor dedicado, puerto libre y detección de contenedor muerto está en
`/mnt/data/modelos/ninfer/bench-asha-a.sh` y `bench-jimmy.sh` (plantilla reutilizable).
**GPU compartida: un "contenedor murió en segundos" con `cudaMalloc out of memory` puede ser el OTRO
motor residente (tu :8090/:8091), no incompatibilidad** — el mismo artefacto que muere con la GPU
ocupada carga limpio con `docker stop` del otro motor + `nvidia-smi` a 0 MiB. NO concluir
incompatible hasta probar con la GPU sola; y "contenedor Up" con `--network host` + puerto ocupado
no responde — usar un puerto realmente libre (`ss -tln | grep <puerto>` antes). Flash-Next Q2_0 (41 GB) e IQ3_S (58 GB) verificados sha OK (tabla n-gram compartida IQ4_NL ya
en /models); para servirlos: slot con `expert-residency = disk` (page cache, sin pin de RAM) + la tabla
`--ngram-table`, RAM host limitada (~18 GB libres) como limite.

**Como leer las tres lineas**: la cifra de decode que importa es la de la pata `.../gen` (generacion
sostenida de 400 tokens); la del `.../corto` (2 tokens de salida) sale muy baja y MISLEADING (p.ej.
86 vs 207 tok/s en el Gemma, 45 vs 130 en el 35B) — es un artefacto del arranque del stream, no
rendimiento. El prefill representativo es el de `.../largo` (~1,1k de prompt), no el del `corto`
(~17 tokens, ratio inestable). Citar siempre gen-decode y largo-prefill.

| artefacto | tam. | decode | prefill @1,1k | TTFT | VRAM |
|---|---:|---:|---:|---:|---:|
| `gemma-4-26B-A4B-it-QAT-Q4_0-MTP-ninfer-v3.ninfer` | 14,7 GiB | **207 tok/s** | 1437 tok/s | 0,26 s | ~20 GiB |
| `qwen3_6_35b_a3b-v3.ninfer` (convertido del v2) | 20,5 GiB | 119-131 tok/s | 799 tok/s | 0,05 s | 31,4 GiB |

El Gemma gana 1,7x en decode y 1,8x en prefill con 11 GiB menos de VRAM, y hace tool calling nativo
(`tool_calls` con `content: null`) y vision. El 35B guarda mas conocimiento pero deja 600 MiB libres.

**Xid 79: la temperatura es el disparador, no la carga.** Dos caidas del bus el mismo dia en esta
maquina: una sirviendo el 35B a 31,4 GiB de 32,8 y 79 °C con el SATA saturado (tareas en D >122 s en
el journal), y otra **en reposo** con el motor solo cargado (Gemma) y la tarjeta a 84 °C. A partir de
~80 °C sostenidos la V100 deja de ser fiable aunque no haya inferencia: el margen de VRAM agrava el
cuadro pero no es la causa. Antes de largas sesiones comprobar `nvidia-smi --query-gpu=temperature.gpu`
y bajar el ventilador manual hasta <70 °C en reposo-cargado; una segunda caida seguida descarta el
software y apunta al ventilador/alimentacion. No encadenar descarga + build + borrado de decenas de GB
con el motor cargado. Con el disco libre los pesos cargan a ~400 MiB/s (36 s el Gemma, ~50 s el 35B);
con I/O en paralelo bajan a 30-60 MiB/s y la misma carga se va a 20-35 min — si una carga parece
eterna, mirar `vmstat` antes de sospechar del artefacto.

**Los timestamps de `/tmp/serve.log` van una hora por detras del host** (el contenedor loguea en UTC
y el host en CET): al correlacionar un `Xid` del journal con la ultima linea del motor, restar/sumar
la hora antes de concluir que el fallo fue "al arrancar" o "al parar".

## Transporte OCuLink vs USB4 — Qwen4-35B-A3B (build 2026-12-13.5, `--spec mtp --draft-tokens 3`)

Misma V100 (32 GB, ECC activo en ambas fechas, 76-81 °C, 1230-1380 MHz, sin throttle).
Prefill en tok/s con el mismo probe (`probe_ninfer_prefill.py`, prompts de 5k/21k/84k):

| Prompt | 13-dic OCuLink | 20-dic USB4 (UT4G v1.6) | Δ |
|---:|---:|---:|---:|
| 5.148 tok | 1.497 | 1.487 | −1 % |
| 20.874 tok | 2.075 | 1.921 | −7 % |
| 84.092 tok | 2.068 | 1.913 | −7,5 % |

Con prompts propios sin cache de prefijo (86 / 3.272 / 12.880 / 51.361 / 102.804 / 134.708 tok):
USB4 dio prefill 1,11k / 2,11k / 1,95k / 1,67k / 1,62k / 1,58k tok/s. OCuLink con `--spec none`
(13-dic) daba 1,70-1,73k a 5k, 2,26-2,35k a 21k y 2,31-2,35k a 84k.
Decode USB4 (MTP 3): 122,6 tok/s en prosa (256 tok, aceptación 41,6%); 211,4 tok/s en lista de
números (aceptación 99,5%); 90,4 tok/s a 51k de contexto y 89,0 a 103k. OCuLink 13-dic: 94,7-136,4
según prosa/código.

Coste del enlace: ~7-20% de prefill en contexto largo, nada apreciable en corto y sin castigo en
decode. Causa: el KV disperso vive en RAM pinneada del host (22,5 GiB; 2,75 GiB en GPU = 32.768
pos/capa) y el prefill largo lo mueve por PCIe; el túnel USB4 (ASM2464PD) tiene más latencia y menos
banda que OCuLink Gen3 x4. No es ECC (activo en ambos) ni relojes/térmico.

**"Por OCuLink iba a 1.000 tok/s"**: esa cifra es el 936 tok/s de **RustingStrata** a 84k, no
NInfer (2,02-2,07k con MTP 3; 2,31-2,35k con `--spec none`). No confundir motores ni configs.

Script de bench limpio: `scripts/bench_clean_prefill.py` (prefijo único, espera :8090 libre,
reintenta si otro `req#N` se cruza, verifica cache 0).
