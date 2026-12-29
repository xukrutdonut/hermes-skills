# Catalogo de modelos del fork ninfer-v100 (V100): recomendados y verificados

La fuente de verdad de que un modelo es servible en el fork (JimmyMax/ninfer-v100, sm_70,
COMMIT 60dc003 = v1.7.2-52) es la **tabla de artefactos del README** + `docs/README.md#model-artifacts`
+ la lista `GET /api/models/<org>/<repo>?blobs=true` (tamano real y sha LFS). No evaluar una
recomendacion sin mirar esos sitios primero. Verificar sha256 contra el `SHA256SUMS`/LFS del repo y
exigir SIEMPRE texto coherente (no solo `loaded`/200) antes de declarar un modelo listo.

## Regla DFlash2 vs MTP (recomendada por el propio repo)

MTP es el backend recomendado en Volta para decodificacion general. DFlash2 (K=7) gana solo
estrechamente a 2K/32K de contexto; MTP manda a 8K/16K/150K. DFlash2 va **embebido** en los
artefactos Qwen3.8-27B (bundled), no es una pieza aparte para el 35B. Si el objetivo es velocidad
general, usar MTP + lm-head-draft + draft-tokens, no perseguir DFlash2 como upgrade universal.

## 27B denso — usar SOLO el perfil orcarouter/NVFP4-FP8, nunca groupwise-int

El contra-arte de esta arq quiebra con quant groupwise-int (Q4/Q5/Q8) en este build; la ruta nativa
nvfp4/fp8 (receta `qwen3_8_27b_nvfp4_orcarouter`) decodifica bien. Artefacto canonico del README:
`kvnxiao/swift-1.5-qwen3.8-27b-orcarouter-dflash2-nvfp4-ninfer` (v3, 22.78 GB, sha 10d8dcf9…;
bundle text+vision+MTP+DFlash2+proposal). Slot: `spec = mtp`, `draft-tokens = 4`, `lm-head-draft = true`,
`kv-dtype = int8` (~78 tok/s). NO es el Qwen3.8-27B stock: es Swift 1.5 (uncensored/abliterated),
derivado de la familia que el build sirve denso a velocidad decente. Mide en V100: decode ~78.5 tok/s corto / ~62 sostenido (300 tok), prefill ~659 tok/s @2.6k, GSM8K 0-shot 100 muestras (mismas condiciones que Bonsai): **65% exact_match** — supera al Bonsai ternario (56%): el denso NVFP4 razona mejor que el ternario.

## Ternary Bonsai 2 27B — la recomendacion cabecera del repo

`WaveCut/Ternary-Bonsai-2-27B-NInfer-v3` (Apache-2.0, gated=false). Fichero
`Ternary-Bonsai-2-27B-ninfer-v3.ninfer`, **9.52 GB**, sha `cdc4810b…` (LFS). Fusion de
prism-ml/Ternary-Bonsai-2-27B-gguf + ProCreations MTP + DFlash2. 1.58-bit ternario (pesos
{−1,0,+1} con escala FP16/128), derivado de Qwen3.8-27B con arq intacta. **VERIFICADO servible en
este build 2026-11-25** (decodifica coherente). Los 397 tok/s del card son de RTX 4090/5090, NO de
la V100: aqui mide ~102 tok/s decode corto / ~63 sostenido (300 tok) y ~659 tok/s prefill a 2.4k
— aun asi es el decode mas rapido del catalogo en esta maquina. Contexto hasta 1,048,576 (YaRN). Calidad GSM8K 0-shot (lm-eval 0.4.13, 100 muestras, seed 42): **56% exact_match** (flexible-extract; strict 0 — razona pero no da el numero en formato exacto).
Config VERIFICADA, no la generica: `spec = dflash2`, `draft-tokens = 5`, `lm-head-draft = true`,
`gdn-state-fp16 = true`, `kv-dtype = rk8v4` (DFlash2 con 5 drafts es el single-stream mas rapido
segun el README; no usar `spec = mtp` para Bonsai por defecto).

## Inkling 2 Mini — complemento agente/codigo (unico del catalogo)

Thinking Machines, Apache-2.0, lanzado 2026-11-20. MoE **loopado de 26.4B con 3.4B activos/token**,
vision, hasta 1M de contexto, drafter **DSpark**, orientado a coding-agents/tool-use/RAG.
**NO SERVIBLE en este build (VERIFICADO 2026-11-25): el fork v1.7.2/60dc003 falla al cargarlo
(`startup failed | starting engine | 71-138 ms`) incluso con config minima (`spec = dflash2`, sin
kv/expert override) — arq looped mas nueva que el engine, no es config.** El artefacto queda
descargado+verificado para un build futuro (ninfer-all master mas reciente), pero NO prometerlo
como listo en esta maquina. ~94 tok/s es la cifra upstream (ninfer-all/A40), no de este fork. Dos
artefactos ninfer v3 de WaveCut (mismo arbol ninfer-all del fork):
- **`Inkling-2-Mini-APEX-I-MiniPlus-V2.1-ninfer-v3` — 14.48 GB** sha `0a0024af…` (recomendado:
mas nuevo, 2118 dl, fine-tune agéntico; de `IsValorum/Inkling-2-Mini-APEX-I-MiniPlus-V2.1-GGUF`).
- `Inkling-2-Mini-UD-IQ4_XS-ninfer-v3` — 16.79 GB sha `3701f1bf…` (solo 34 dl; de unsloth GGUF).
Ambos con Q8_0 vision tower + DSpark. Preferir el APEX-I/Smaller.

## Flash-Next (MoE 125B) — RAM de host es el limite, no la VRAM

Los releases del fork: `WaveCut/Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-ninfer-v3` (58.2 GB, sha
`2e93970d…`, IQ3_S 3.50 bpw, MTP+DFlash2) y el Q2_0. El rendimiento bueno (~54.7 tok/s decode,
679 prefill @20K) exige la **cache de expertos residente en RAM host al 99.5-100%** (~92 GB RAM).
En un host con 91 GB y el stack vivo (solo ~18 GB libres) NO cabe: se serviria con re-lectura
constante de expertos (decode cae a una fraccion) o OOM. No bajarlo de 58 GB salvo que se acepte
ese colapso o se retire RAM de verdad. El `Qwen3.8-Flash-Next-ngram-table-IQ4_NL-ninfer-v3` (28.9 GB)
es la variante en disco y con tabla n-gram; para servir Flash-Next usar `--expert-residency disk`
para no pinchar RAM.

## Proceso de alta de un modelo nuevo en el catalogo

1. Confirmar en el README del fork / `docs/README.md#model-artifacts` que el artefacto es de la
   linea ninfer-all/WaveCut o conversion del propio fork (no un `.ninfer` suelto de perfil
   groupwise para denso). Si es un `groupwise-int` plano de Qwen3.5 dense, descartar.
2. `GET /api/models/<org>/<repo>?blobs=true` -> tamano real + sha LFS del `.ninfer`; descargar
   con `aria2c -o <nombre>.ninfer <url /resolve/main/>` (fuerza nombre y evita el problema
   name-hash de resolve-cache). Verificar sha256 contra el LFS de ese repo.
3. Slot `[<id>]` en el ini con la config del README del repo (spec/draft/kv); `vision` global on
   si el artefacto trae torre vision. Recrear el router y exigir decode coherente (una frase,
   no CJK/pseudopalabras vacias) antes de prometer "listo".
4. **Un arranque que muere en <150 ms con `startup failed | starting engine` = arquitectura no
   soportada por el build, NO config.** Probar UNA vez con config minima (solo `model` + `spec` del
   backend del drafter), y si repite, concluir que el engine (fork v1.7.2/60dc003) no sirve esa
   arq (p.ej. el Inkling looped). No pelear flags/kv/expert: el artefacto se queda descargado para
   un build futuro, no se promete como servible.
