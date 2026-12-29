# Artefactos Qwen4 `.ninfer` (NInfer v3): qué existe y qué es público

Inventario verificado contra la API de HF (`?blobs=true` da `size` por fichero) y el `SHA256SUMS` de cada repo.
Antes de bajar 20 GiB, comprueba aquí qué variante es pública y si sirve para lo que vas a medir.

## Públicos y sin abliterar (los que se pueden usar de verdad)

| Repo | `.ninfer` | Notas |
|---|---:|---|
| `WaveCut/Qwen4-35B-A3B-UD-Q4_K_M-NInfer-v3` | 23,11 GiB | Base `unsloth/...-UD-Q4_K_M`, **el mismo quant que sirve RustingStrata**: el A/B aísla el motor |
| `WaveCut/Qwen4-35B-A3B-UD-IQ4_XS-NInfer-v3` | 20,15 GiB | 4 bits más ligero, el más descargado de la familia |
| `WaveCut/Qwen4-35B-A3B-Q8_0-NInfer-v3` | — | Q8_0; pensado para tarjetas con VRAM de sobra |

## NVFP4 en ninfer: público como `-NInfer-all` (NInfer-all, no el fork asha)

| Repo | Estado |
|---|---|
| `WaveCut/Qwen4-35B-A3B-NVFP4-NInfer-all` | Público: checkpoint oficial NVIDIA ModelOpt NVFP4, dos ficheros (normal 23.911.944.448 B = 22,27 GiB; `-HC8` 23.579.123.968 B = 21,96 GiB). Trae MTP afinado + **DFlash2**; card: solo NInfer-all, pero los releases `cuda12.9` de NInfer-all incluyen sm_70 (Volta decodifica NVFP4 en registros, más lento que nativo) |
| `WaveCut/Qwen4-35B-A3B-NVFP4-Abliterated-NInfer-all` | Público; versión abliterated (7 matrices de atención editadas; KL declarado 0,00816). Los nombres viejos `...-NInfer-v3` ya no son el repo vivo |
| `Integral-Inference/Qwen4-35B-A3B-NVFP4` | Público, **safetensors**: 3 shards NVFP4 + `model-fp8-mtp-ple.safetensors`. `RadixArk/Qwen4-35B-A3B-NVFP4` es espejo (43,7 GiB). Solo hace falta si se quiere convertir con `tools/convert` |

## DFlash2 en artefactos Qwen4: qué fichero lo lleva

El `conversion.json` manda: lista `components` (`text`, `vision`, `mtp`, `dflash2`, `dspark`, `ngram`).
Los `UD-Q4_K_M` / `UD-IQ4_XS` / `NVFP4-Abliterated` habituales **solo llevan `mtp`** (bloque de Qwen o afinado)
y NO pueden usar `--spec dflash2` (no es cuestión de flags: no hay drafter en el fichero).

- **Con DFlash2 incluido**: `WaveCut/Qwen4-35B-A3B-GSQ-RCO-Q4_K_S-NInfer-all` (20,99 GiB, Q4_K_S, el más
  cercano en tamaño a nuestro UD-Q4_K_M; drafter DFlash2 de OceanZ, 5 capas sobre las features de las capas
  19/23/27/31/35, ~0,5 GiB en GPU, y MTP afinado) y `WaveCut/Qwen4-35B-A3B-NVFP4-NInfer-all` (checkpoint
  NVIDIA oficial, 2 ficheros). Flags: `--spec dflash2 --draft-tokens 6 --draft-min-p 0.6` (el `--spec mtp`
  del mismo fichero usa el head afinado).
- **Overlay DMTP**: `WaveCut/Qwen4-35B-A3B-DMTP-NInfer-all` → `Qwen4-35B-A3B-DMTP-BF16-ninfer-v3.ninfer`
  (684,5 MiB, drafter BF16 que propone hasta 7 tokens; se carga con `--spec dmtp --draft-model <fichero>`
  junto al target + tabla n-gram; no genera solo).
- La tabla n-gram de otro cuant Qwen4 (nuestra IQ4_NL) vale: cambia el texto que propone el lookup, no la
  aritmética del modelo.

### Medido en V100: MTP afinado vs DFlash2 (NInfer-all 2026-12-25.13, mismo fichero Q4_K_S, probe común)

| Spec | Prefill 5k / 21k / 84k | Decode prosa (motor) | Decode código (motor) | Aceptación prosa / código |
|---|---:|---:|---:|---:|
| **MTP 3** | 2.460 / 2.476 / 2.328 tok/s | 97,5 (100,3) | 145,4 (154,0) | 38,6 % / 75,7 % |
| **DFlash2 6, `--draft-min-p 0.6`** | 1.927 / 1.607 / 2.315 | 87,8 (90,0) | 147,2 (156,4) | 14,6 % / 45,5 % |

- En la V100 el drafter DFlash2 de OceanZ **no supera al MTP afinado** del mismo fichero: prosa −10 %,
  código +1 %, y aceptación mucho más baja (14,6/45,5 % frente a 38,6/75,7 %) pese a tirar 2-3× más
  drafts (`draft_n` 1.260/642 vs 546/366). Citado por el propio motor en `timings`
  (`draft_n_accepted/draft_n`) — medir aceptación antes de creer la ganancia publicada de DFlash2.
- Usar `--draft-min-p 0.6` y `--draft-tokens 6` como punto de partida del README; si se quiere afinar,
  probar A/B adyacente en prosa y código (los textos predecibles favorecen más al MTP).
- Prefill de esta tabla contiene ruido térmico: la V100 osciló 71-82 °C y 1.230-1.380 MHz entre runs
  (thermal-guard a 78 °C); no atribuir a MTP/DFlash2 diferencias de prefill >10 % sin intercalar A/B.

## Reglas de compatibilidad

- Los README de WaveCut declaran los v3 para **NInfer-all** (`master` de `iamwavecut/ninfer-all`), no para el
  fork asha. `strings ninfer-serve | grep -icE 'nvfp4|dflash2|NINFERNG|sm70'` demuestra que el binario lleva
  el formato compilado dentro, pero **no** demuestra que acepte `container_version 3`: eso solo se sabe
  abriendo el artefacto y leyendo el log del load.
- Verifica siempre `sha256sum` contra el `SHA256SUMS` del repo; cuando su tamaño y el de la API discrepan, el
  que manda es el que reporta el CDN (`Content-Length` del `/resolve/main/...`).
- Geometría Qwen4Exp en el `conversion.json`: 40 capas, hidden 2048, 256 expertos / 8 activos,
  `max_position_embeddings 1048576` (el "1M de contexto" es del checkpoint, no del motor) y `hc_count` 4
  (la variante HC8 lleva 8 hyper-connections). Sirve para comprobar que el artefacto es el que crees sin
  cargarlo.

## Si comparas con cifras publicadas del motor

Decode 285 / prefill 4.500 tok/s en "1× V100 32 GB" se midieron con artefacto NVFP4 + DFlash2 y prompt corto.
Antes de atribuir la diferencia al motor, normaliza por reloj y potencia (`tok/s_esperado ≈ medido × 1530 / clock`)
— 4.500 es 2,2× el mejor engine de la tabla de referencia en esa GPU (SGLang 2.010), y buena parte del resto es
una V100-SXM2 a 300 W frente a una PCIe capada por temperatura — y mide en la MISMA tarjeta, mismo prompt y
greedy, anotando `clocks.sm`, `temperature.gpu` y `power.draw` por run.
