# Descargar un `.ninfer` grande (17-23 GB) — pitfalls verificados 2026-11-28

Reglas para traer artefactos grandes de HuggingFace sin corromperlos ni perder horas.

## El flujo correcto

- Usar `hf download <repo> --local-dir .` con `HF_HUB_ENABLE_HF_TRANSFER=1` (acelerador Xet por
  trozos; reanuda y verifica el checksum por trozo). Para ficheros >10 GB es lo fiable.
- Verificar SIEMPRE `sha256sum <fichero>.ninfer` contra el `SHA256SUMS` de la repo ANTES de
  usarlo o servirlo. Un tamaño apto NO prueba integridad: see pitfall aria2 abajo.

## Pitfalls que cuestan horas

- **NO usar `aria2c --continue=true` sobre un fichero que `hf` ya dejó a medias.** Reabre el
  mismo inodo, deja el `.aria2` control file abierto, y al terminar entrega un fichero de tamaño
  final pero con sha256 EQUIVOCO (parece completo, está corrupto). El sha mismatch es la única
  señal fiable. Si ya pasó: borrar el fichero y re-bajar limpio (con hf_transfer), NO intentar
  rematar con más --continue.
- **`hf_transfer` puede no instalarse en el python que usa el shim `hf`.** El shim tiene shebang
  `#!/usr/bin/python3`; si `pip install hf_transfer` a secas falla o va a otro python, el download
  con `HF_HUB_ENABLE_HF_TRANSFER=1` muere con `ValueError: ... 'hf_transfer' package is not
  available`. Instalar en el python del shebang: `pip install --break-system-packages hf_transfer`
  y comprobar `python3 -c "import hf_transfer"`.
- **No pasar `\*` como argumento extra a `hf download repo --local-dir .`.** Se resuelve como
  path literal `%2A` y devuelve 404 (no descarga nada). El comando correcto no lleva ese
  argumento.
- **Un reboot del host mata los `hf download`/`aria2c` en background** (no retoman solos, hay que
  relanzarlos a mano). El cache `.incomplete` persiste en disco, así que `hf download` reanuda
  desde donde estaba — el progreso no se pierde.
- **Los artefactos pre-publicados de HF de convertidores ajenos pueden no cargar en el motor del
  homelab.** Un `.ninfer` que falla con `missing logical parameter dspark/fuse` o `missing
  architectures` a la carga suele venir de un toolchain distinto (WaveCut/Warlaxz vs el fork
  local). Vía correcta: convertirlo con el `tools/convert` del motor (recipe `inkling2_gguf`,
  desde GGUF de Unsloth o IsValorum + dspark-Q8 + mmproj-Q8), no pelearse con flags del serve.

## Footguns de shell durante estas tareas

- **`pkill -f <patron>` se mata a sí mismo** cuando el patrón coincide con el propio comando en
  construcción (p.ej. `pkill -f "hf download"` o `pkill -f "8097"`): acaba el script que lo
  invoca, de nuevo killed -15. Para listar/matar: `ps -eo pid,args | grep "[h]f"` — el corchete
  evita que grep se vea a sí mismo; matar por PID.
- **Puerto residual rompe el bench/serve**: `cannot bind 127.0.0.1:PORT` suele ser un listener
  fantasma (`ss -tnlp`) de un contenedor previo cuyo daemon no soltó el socket tras un reboot.
  Usar un puerto distinto en vez de pelear.
- **El contenedor de producción `:8090` se levanta solo con docker al reiniciar** y retiene el
  modelo cargado en VRAM (20+ GiB, 0% util = parece idle pero la tarjeta está ocupada). Para un
  bench que necesita cargar otros modelos: `docker stop ninfer-serve-jimmymax-v1.7.2-56-inkling`
  antes (libera la VRAM), y volverlo a start al terminar.
- **El repo de benchmark en `/tmp` se pierde en cada reboot** — clonar/persistir en un lugar del
  NVMe (p.ej. `/mnt/data/...`), no en `/tmp`. Los reboots de este host son frecuentes tras
  descargas largas.
