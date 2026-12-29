# Descarga fiable y rápida de artefactos .ninfer / GGUFs grandes de HF (17-24 GB)

Bajar `-ninfer-v3.ninfer`/`.gguf` grandes en la V100. El cuello es la red, no el disco: `hf download`
van a ~2.5 MB/s secuenciales; se tarda horas. Lo correcto abajo.

## La vía rápida y fiable: hf_transfer + shim hf

1. `pip install --break-system-packages hf_transfer` **en el python del shim**, es decir `python3
   -m pip install ...` — el shim `/usr/local/bin/hf` usa `#!/usr/bin/python3`. Si lo instalas en
   otro venv, `hf download` falla en runtime:
   `ValueError: hf_transfer package is not available in your environment` (PEP 668 bloquea el pip
   global salvo `--break-system-packages`).
2. `HF_HUB_ENABLE_HF_TRANSFER=1 hf download <repo> --local-dir /mnt/data/modelos/ninfer/`. Baja por
   trozos (22 threads, 60+ conexiones), reanuda, y mueve al `--local-dir` al completar cada blob.
3. Verifica con `sha256sum` contra el `SHA256SUMS` del repo (curl al raw). Varias repos (p.ej.
   WarlaxZ/NVFP4-QAD) NO publican SHA256SUMS → validar por tamaño exacto del blob.

## Pitfalls

- **`hf download <repo> --local-dir . \*` rompe**: el `\*` pasado a la shell llega al cliente como
  path literal `%2A` → `404 Entry Not Found`. NO pegues un glob como argumento; omítelo.
- **`aria2c --continue --allow-overwrite` sobre un .ninfer que hf dejó a medias** produce un fichero
  que llega a tamaño final pero el `sha256` NO cuadra con el manifest — control files `.aria2`
  residuales y 4 procesos eternos en "verificación" que nunca cierran. Regla: si el sha del fichero
  contra el SHA256SUMS oficial no coincide, está corrupto por más que el tamaño parezca completo.
  Bájaros desde cero a un nombre `.part` y `mv` al destino SOLO tras verificar el sha.
- **`pkill -f <patrón>` se auto-suicida** cuando el patrón coincide con el propio comando shell que
  lo lanza (SIGTERM al script). Para matar una descarga: `pgrep -f` ... | awk '{print $1}'` para
  listar PIDs exactos y `kill` esos; o usar `grep "[h]f download"` como patrón que no casa con el
  propio grep. Ocurre también con `ps aux | grep -c X` contando el proprio proceso.
- **El reboot del host mata las descargas**: persisten en `/mnt/data` (NVMe, sobreviven), pero el
  proceso `hf download` NO se reanuda solo. Al volver, relanzar el mismo comando (retoma del
  `.incomplete`). Si reinicias el host varias veces, los `.incomplete` se quedan a ~0 (HF revalida)
  y hay que volver a bajar: haz todos los reboots necesarios ANTES de lanzar descargas largas.

## Bench script: puerto y nombre de contenedor únicos

Un script de barrido que lanza varios contenedores con el MISMO `--port` y `--name` falla con
`cannot bind`/mata el contenedor anterior si un proceso residual quedó escuchando. Usa un puerto por
modelo (`8098+i`) y un `cn` único por iteración; espera a la API por encuesta real (`/v1/models`
contiene `"id"`), no por sleep. El wait debe cubrir la carga completa (55s+ tras arrancar si el
frigo NVMe está frío).

## El motor quiere un modelo cargado para no parecer "idle" ocupada

El `ninfer-serve :8090` revive con docker y se carga un modelo (20.5 GiB qwen) tras un reboot,
dejando la V100 a 0% util pero con VRAM ocupada; un contenedor de bench que intenta cargar otro
modelo falla entonces. Antes de un barrido: `docker stop` el serve de producción, verificar
`nvidia-smi --query-gpu=memory.used` = 0, y comprobar el puerto (`ss -tnlp`) libre.
