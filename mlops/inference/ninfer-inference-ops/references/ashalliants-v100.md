# ashalliants/ninfer-3090 en la V100 — despliegue, router, conversión (2026-11-28)

Motor DECIDIDO de la V100: **ashalliants/ninfer-3090** (release prebuilt v100, binario
`ninfer-v100-linux-x64-<ver>.tar.gz`, 343 MB). Sustituyó a jimmymax/ninfer-v100: ~2.4x más rápido
(qwen3.8-27b decode 35.2 vs 14.9 tok/s) y es el UNICO fork que sirve Inkling-2-Mini en sm_70.

## Despliegue de producción (:8090, router con swap)

El servicio compose `ninfer-server` (container `ninfer-serve-asha`) arranca ashalliants en modo
**router** de un artefacto en VRAM (`--models-max 1` = swap como tenia jimmymax):

```
/opt/ninfer/ninfer-serve --models-dir /models --models-max 1 \
  --unload-idle-seconds 120 --max-context 65536 --fit-context 16384 --auto-host-cache \
  --host 0.0.0.0 --port 8090 --api-key <key>
```

- **GATE contexto para servir a Hermes: NUNCA arrancar sin `--max-context` explicito.** Por defecto
  el router reserva solo KV 8192 -> el system prompt de Hermes (con tools) lo supera y la primera
  generacion falla con `HTTP 400: prepared prompt exceeds Engine max_context 8192` (el usuario lo
  ve como "no funciona desde hermes desktop"). Fijar `--max-context <lo que declara el perfil>`;
  eso NO basta sin `--auto-host-cache` (KV offload a RAM del host): los pesos de 27B+ (19-22 GiB)
  no dejarian VRAM libre para 64k de KV on-device. `--fit-context MIN` arranca al mayor contexto
  multiple de 1024 que cabe tras los pesos (>= MIN), bajando si hace falta.
- **api_key en el config de Hermes**: la clave del router (`ninfer`) debe declararse a nivel de
  **provider** (`providers.<nombre>.api_key`), NO solo en el bloque `model.default`. Hermes
  resuelve alias/provider por separado y, sin la api_key en el provider, deniega la clave aunque
  el bloque default la tenga correcta.
- `--models-dir` escanea TODO el dir y expone cada `.ninfer` como id con su nombre de fichero.
- NO pongas `--no-models-autoload` si quieres swap: sin el flag, autoloada el modelo pedido;
  con el flag cualquier generacion falla con `model_not_loaded ... autoload is off`.
- La imagen de produccion debe llevar el **binario embebido** (`COPY bin/ /opt/ninfer/`), nunca
  montado por `-v` — un contenedor de test sirve con bind, produccion necesita imagen autoalojable.
- Base de la imagen: `nvidia/cuda:12.8.1-devel-ubuntu24.04` + apt `libavformat60 libavcodec60
  libavutil58 libswscale7 libcurl4 libgomp1` (sin ellas el binario no carga; devel no las trae).
- Publicada en el registry local: `192.168.0.101:5555/ninfer-asha:<ver>`.

## Updater — ninfer-asha-build.sh

Para una release binaria (no una imagen por commit): `~produccion/ia-services-stack/ninfer/ninfer-asha-build.sh`
detecta la release mas reciente via GitHub API → descarga el tar → extrae los 3 binarios
(`ninfer-serve`, `ninfer`, `ninfer_bench`, que el tar guarda bajo `ninfer-v100-linux-x64-<ver>/`)
→ construye la imagen con el binario embebido → `--deploy` la publica en el registry y recrea
`ninfer-server`. Uso: `... --latest` / `... <version>` / `... --deploy`.

El compose del servicio se actualiza a la imagen ashalliants (sin el entrypoint/router.ini de
jimmymax; `command` directo con `--models-dir`).

### Compilar `master` (no release) para una arch nueva — p.ej. Qwen4 (2026-12-05)

Cuando la release binaria SOLO carga una arch nueva pero las optimizaciones de velocidad viven en
PRs mergeados a `master` DESPUÉS del tag (caso Qwen4: la release 0.23.0 lee Qwen4 correcto pero
sin afinar; el `feat/qwen4-lanes` que da lanes/batched-prefill/tensor-cores sm_70 va solo en master),
compilar el binario desde el source, no servir el tar.gz:

- **SIEMPRE dentro del contenedor con el source montado en `/src`**, no en el host. El
  `scripts/v100_build.sh` graba en el CMakeCache las rutas `/src` y `/src/build-v100` (donde vivió
  el contenedor que lo configuró); relanzarlo en el host con el mismo `build-v100/` falla
  "CMakeCache.txt directory ... is different than /src/build-v100". Y ese `build-v100/` queda
  owner-root (lo creó el contenedor) → el host no puede `rm` ni `chown` para limpiarlo.
- Vía que SÍ funciona (corre como root, las rutas del cache cuadran, build incremental reutiliza
  solo lo cambiado):
  `docker run --name ninfer-build -v <src>:/src nvidia/cuda:12.8.1-devel-ubuntu24.04 bash -c
  'apt-get update -qq && apt-get install -y -qq cmake ninja-build g++ ccache pkg-config libzstd-dev
  libcurl4-openssl-dev libavformat-dev libavcodec-dev libavutil-dev libswscale-dev && cd /src &&
  ./scripts/v100_build.sh ninfer ninfer-serve'`.
- El host no tiene el toolkit CUDA completo para Volta; verificar el binario sm_70 con
  `strings build-v100/apps/ninfer-serve | grep -c ':sm_70'`.
- Antes de decidir binario: `git -C <src> fetch origin && git log origin/master -1 --oneline` para
  ver si hay PRs de la arch posteriores al tag del release — una release de hace horas puede no
  tener la veloc-arch nueva.

## Compatibilidad de artefactos (regla clave)

- ashalliants carga los `.ninfer` **sin sufijo** de los repos neroued/WarlaxZ/ashalliants
  (`qwen3_8_27b`, `qwen3_6_35b`, `qwen3_8_27b_nvfp4_qad`, `inkling2-mini-q8`, `swift-...`,
  `Ternary-Bonsai-2-27B-ninfer-v3`).
- **NO carga los `-ninfer-v3` de WaveCut/jimmymax**: falla `missing logical parameter dspark/fuse`
  (APEX) o `missing architectures` (q8-Warlaxz) — son de otro toolchain, no del motor.
- Para servir Inkling / max velocidad qwen: ashalliants. Para `-ninfer-v3` (gemma, flash-next):
  ya no hay motor — se descartaron al quitar jimmymax.

## Conversion de Inkling con el toolchain jimmymax — ROTA, no insistir

`tools/convert/inkling2.py` importa `GGML_MXFP4`, `bf16_source`, `mxfp4_as_q8_0` que **no
existen** en `gguf_blocks.py` de ese source (merge a medias de la rama inkling2; tampoco en el
upstream ni en ashalliants). `ImportError: cannot import name 'GGML_MXFP4'`. No vale parchear
el `__main__.py` para registrar la recipe inkling2 — el hueco esta en gguf_blocks, no en el
dispatcher. Conclusión: jimmymax no puede servir ni convertir Inkling; usa ashalliants.

## Trampas de descarga de modelos grandes (HF)

- **`aria2c --continue` sobre un fichero a medias puede corromper** (deja el control `.aria2` sin
  cerrar y presenta un fichero parcial como completo para su sha). Para bajar ficheros de 15-23GB:
  escribir a `.part` con `-o f.part`, VERIFICAR sha256 contra el `SHA256SUMS` oficial del repo, y
  solo entonces `mv .part final`.
- **`hf download` con `HF_HUB_ENABLE_HF_TRANSFER=1`** es lo mas rapido y reanuda por trozos.
  Requiere `hf_transfer` en el python que usa el shim `hf` (`#! /usr/bin/python3`): instalar con
  `pip install --break-system-packages hf_transfer` (PEP 668 bloquea el sistema). Sin el paquete
  el comando falla con `ValueError: ... 'hf_transfer' package is not available`.
- **`pkill -f <patron>` mata tambien el shell que lanza el comando** cuando el patron aparece en
  la propia linea de mando (p.ej. `pkill -f "hf download"` se suicida). Usa patron acotado con
  escapes que no coincidan con la linea, o `pgrep` primero y `kill` por PID.
- Varios procesos de descarga compitiendo por el MISMO nombre de contenedor/puerto se pisan
  (un `docker rm` de la instancia envia la otra a `OOM`/`cannot bind`). Un solo proceso/script a la vez.
- El `--help` de ninfer-serve necesita GPU: sin `--device nvidia.com/gpu=all` falla al cargar
  libcuda (`file too short`) y no muestra la ayuda. Siempre corre el binario con el device.
