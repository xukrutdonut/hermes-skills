# Artefactos y binarios ninfer en la V100 (inventario, montaje, palancas)

## Antes de nada: el disco de modelos no está montado solo

- Los `.ninfer` y los GGUFs viven en **sdb2** (label `DATA`), que **no se monta al arrancar** (su línea
  de `/etc/fstab` está comentada). Montarlo sin sudo: `udisksctl mount -b /dev/sdb2` → `/run/media/arkantu/DATA`.
- Los symlinks `~/modelos` y `~/produccion/ninfer-v100/models` apuntan a `/mnt/data/modelos`. Con el disco
  en `/run/media/...` **quedan rotos**, y un `ninfer-serve --models-dir /mnt/data/modelos/ninfer` sale con
  exit 255 sin decir por qué. Comprobar `mountpoint -q /mnt/data` y `ls /run/media/arkantu/DATA/modelos/ninfer`
  antes de recrear el contenedor.
- `find / -name '*.ninfer'` sin el disco montado devuelve **cero**: «no hay artefactos» es casi siempre
  «el disco no está montado», no «se borraron».

## Inventario típico en `modelos/ninfer/`

| artefacto | tamaño | nota |
|---|---|---|
| `qwen38-35b-a3b-distill-noproposal.ninfer` | ~22,2 GB | workhorse histórico de `:8090` |
| `swift-1.5-qwen3.8-27b-orcarouter-dflash2-nvfp4.ninfer` | ~22,8 GB | ya trae NVFP4 + DFlash2: molde para probar `spec` |
| `inkling2-mini-q8.ninfer` | ~23,9 GB | multimodal; con `--vision` +330 MiB |
| `Ternary-Bonsai-2-27B-ninfer-v3.ninfer` | ~9,5 GB | PTQ ternario |

Junto a los artefactos: `ashalliants/ninfer-v100-linux-x64-<ver>-rtx3090/` (binario `ninfer-serve` +
`ninfer_bench` + `profiles/`), `ninfer-all/ninfer-linux-x64-cuda12.9-sm70-...` y árboles de fuente con
`tools/convert` (conversor GGUF→`.ninfer`).

## Detectar un artefacto que NO está descargado

Un directorio con solo `artifact-manifest.json`, `README.md`, `LICENSE` y `SHA256SUMS` es una **descarga
pendiente**, no un artefacto. El manifest declara `artifact.filename`, `bytes` y `sha256` esperados:
contrástalos con el disco antes de afirmar «ya lo tenemos». Ojo también con shards truncados (un
`*-00001-of-0000N.gguf` de ~10 MB es metadata) y con `.aria2`/`.incomplete` presentes: invalidan cualquier
medición sobre ese fichero.

## De dónde salen los artefactos nuevos (HF)

- Publicadores de `.ninfer` (container v3): `WaveCut/*-NInfer-v3` (`?author=WaveCut&search=Qwen4`), con
  variantes NVFP4, UD-Q4_K_M, Q8_0, GSQ-RCO IQ3_S/IQ2_S/IQ1_S y tabla n-gram aparte.
- El filtro `?library=ninfer` de la API de HF **no filtra de verdad**: devuelve cualquier repo que mencione
  el modelo. Busca por autor o por nombre de fichero.
- Tamaños de referencia para Qwen4-35B-A3B: NVFP4 `21,5-22,3 GiB` (normal / HC8), UD-Q4_K_M `23,1 GiB`.
- El drafter DFlash2 va en repo aparte (`RadixArk/Qwen4-35B-A3B-Dflash2`, safetensors ~754 MiB).
- Con un GGUF ya en disco, `tools/convert` del árbol de fuentes construye el `.ninfer` localmente: evita
  bajar 21-25 GiB cuando solo falta el contenedor.

## Las palancas de decode van en el profile JSON, no en flags

`ninfer-serve --help` documenta poco; lo que gobierna decode/prefill está en `profiles/*.json`:

```json
{"kv-dtype":"rk4v4","spec":"dflash2","draft-tokens":7,"lm-head-draft":true,
 "gdn-state-fp16":true,"prefill-cublas":true,"prefill-chunk":4096,
 "max-pending-requests":16,"hot-embedding-rows":8192}
```

- Leer `profiles/` y `RELEASE_NOTES_<ver>.md` del paquete **antes** de inventar banderas de CLI.
- `rk4v4`/`rk8v4` (KV de 4/8 bits por valor) recortan buena parte del hueco de calidad frente a `int8`
  en 27B y 35B-A3B al mismo tamaño: es la palanca de contexto largo en 32 GB, no bajar el quant de pesos.

## Un modelo nuevo: manda el release notes, no el vídeo

- El release notes declara qué arquitecturas están **validadas con pesos reales** y cuáles solo con
  checkpoints sintéticos (geometría del GGUF, sin dato de velocidad ni calidad). Si la arch está en el
  segundo grupo, no prometas tok/s: mide.
- Aritmética de control para cifras de comunidad: `decode_con_spec ≈ decode_base × aceptación_media`.
  Con el techo sin spec del 35B-A3B (~117 tok/s), 285 tok/s implica aceptación ~2,4; un múltiplo mayor
  casi siempre es corpus repetitivo o un `bench`, no un `serve`.
- El corpus de bench sintético del repo repite un patrón de 2.048 tokens: la aceptación de cualquier drafter
  se dispara ahí. Mide **prosa real, copia literal y tool-call por separado** antes de citar tok/s.
- Un drafter se entrena contra un target concreto: la misma cabeza rinde muy distinto sobre otro quant del
  mismo modelo. Mide aceptación, no solo tok/s.
