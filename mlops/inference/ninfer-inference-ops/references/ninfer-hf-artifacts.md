# Artefactos `.ninfer` en Hugging Face: qué hay y cómo bajarlos sin romper la verificación

Los `.ninfer` de Qwen4 los publica una sola organización (`WaveCut`) como contenedores v3, y no todos
traen el mismo checkpoint. Antes de bajar 20 GiB, comprueba en la API qué existe y si es accesible:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://huggingface.co/api/models/<org>/<repo>
# 200 = público · 401 = privado/fantasma (sin token no hay nada que hacer)
curl -s 'https://huggingface.co/api/models/<org>/<repo>?blobs=true' | jq -r '.siblings[]|select(.size>1000000000)|"\(.rfilename) \(.size/1073741824|floor)GiB"'
```

## Qué artefactos hay (Qwen4-35B-A3B, v3)

| repo | fichero | tamaño | notas |
|---|---|---:|---|
| `WaveCut/Qwen4-35B-A3B-NVFP4-Abliterated-NInfer-v3` | `...-Abliterated-ninfer-v3.ninfer` | 19,1 GiB | NVFP4, 7 matrices de atención editadas (abliterated) + variante HC8 de 22,3 |
| `WaveCut/Qwen4-35B-A3B-UD-Q4_K_M-NInfer-v3` | `...-UD-Q4_K_M-ninfer-v3.ninfer` | 23,1 GiB | mismo GGUF base que sirve RS: A/B aísla el motor |
| `WaveCut/Qwen4-35B-A3B-UD-IQ4_XS-NInfer-v3` | `...-UD-IQ4_XS-ninfer-v3.ninfer` | 20,15 GiB | 4 bits más ligero, sin abliterar |
| `WaveCut/Qwen4-35B-A3B-Q8_0-NInfer-v3` | `...-Q8_0-ninfer-v3.ninfer` | ~40 GiB | no cabe entero en 32 GB |
| `WaveCut/Qwen4-35B-A3B-NVFP4-NInfer-v3` | — | — | **privado (401)**: el NVFP4 sin abliterar no está publicado como `.ninfer` |

NVFP4 sin editar existe SOLO como safetensors, para convertir con el toolchain del motor:
`Integral-Inference/Qwen4-35B-A3B-NVFP4` (3 shards, 23,09 GiB, ModelOpt) y su espejo
`RadixArk/Qwen4-35B-A3B-NVFP4` (43,7 GiB con mmproj). Ese repo incluye además
`model-fp8-mtp-ple.safetensors` (19,82 GiB), que no es el modelo.

El `conversion.json` de cada artefacto (3-6 MB, se baja aparte) es la fuente de verdad de la geometría:
`architectures: Qwen4ExpForCausalLM`, 40 capas, hidden 2048, 256 expertos / 8 activos,
`max_position_embeddings: 1048576`. Ese 1M es del checkpoint, no del motor: no lo presentes como
contexto servible sin medir el KV.

## Descarga: `--include` es frágil, aria2 con URL `resolve` es lo que funciona

`hf download <repo> --include "<nombre>.ninfer" --local-dir <dir>` puede descargar **solo la metadata y
salir con exit 0**: si el patrón no coincide carácter a carácter con el blob real (típico: el nombre lleva
`ninfer` en minúscula donde esperabas `NInfer`), `--include` no matchea el fichero grande y no avisa — el
resultado es `SHA256SUMS` + `conversion.json` y ningún artefacto. Verifica SIEMPRE con `ls -la` que existe
el `.ninfer` antes de dar por buena la descarga.

Vía fiable y reanudable:

```bash
aria2c -x8 -s8 -k1M --continue=true --file-allocation=none --auto-file-renaming=false \
  -d <dir> -o <fichero>.ninfer \
  "https://huggingface.co/<org>/<repo>/resolve/main/<fichero>.ninfer"
```

Y la verificación que manda: `sha256sum` contra el `SHA256SUMS` del repo (URL `/raw/main/SHA256SUMS`).
El ETag de HF no sirve (claves Xet, no sha256 del contenido).

## Trampas de progreso y de "ya está bajado"

- Con `--file-allocation=none` el fichero es **sparse**: `ls -l` muestra el tamaño final desde el minuto 1 y
  `du` muestra lo realmente escrito. El progreso real está en el log de aria2 (`13GiB/21GiB(59%)`) y en la
  presencia del control `<fichero>.aria2`.
- **Un `.aria2` presente = incompleto**, aunque el tamaño aparente coincida con el remoto.
- Un `Content-Length` leído a mitad de descarga puede no ser el tamaño final (`curl -I` sobre `/resolve/`
  devuelve vacío o valores raros); no lo uses para decidir si falta poco.
- Matar aria2 y relanzarlo con `--continue` retoma desde el bitfield: no hay que re-bajar nada.
- No arranques el motor sobre un `.ninfer` con `.aria2` vivo ni mientras aria2 escribe en el mismo disco
  USB: el loader muere por asfixia de I/O, no por OOM.

## ¿El binario soporta este artefacto?

Comprobación barata antes de cargar (los `.ninfer` v3 declaran su motor en el README del repo):

```bash
strings <dir>/ninfer-serve | grep -ioE 'nvfp4|dflash2|NINFERNG|sm70' | sort | uniq -c | sort -rn
```

Presencia de `nvfp4`, `dflash2`, `NINFERNG` y `sm70` indica que el path W4A16/DFlash2 y el código del
contenedor v3 están compilados. Que estén las cadenas NO garantiza que acepte `container_version 3`: eso se
sabe arrancándolo y leyendo el error de apertura.

Ojo con la procedencia: los artefactos v3 de `WaveCut` dicen explícitamente que son para **NInfer-all**
(`master` de `iamwavecut/ninfer-all`). Un fork 3090 (asha) 0.2x puede cargarlos o no — no lo des por hecho
porque el README del motor liste Qwen4.
