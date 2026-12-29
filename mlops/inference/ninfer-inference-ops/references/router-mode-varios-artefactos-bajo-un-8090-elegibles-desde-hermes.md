# Router mode (varios artefactos bajo un :8090, elegibles desde Hermes)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Ninfer sirve un catalogo de artefactos en una sola instancia, cada uno configurado ``como si`` fuera
un servidor mono-modelo con SUS flags. Es la via para que el desplegable de Hermes pueda elegir
entre varios artefactos (p.ej. qwen3.8-distill / qwen3.6-v3 / gemma-4) sin swaps manuales.

```bash
# ini en formato llama.cpp-preset; [*] = flags para todos, [seccion] = por modelo
# (id = nombre de seccion = lo que ve /v1/models y el desplegable)
ninfer-serve --models-preset /tmp/router.ini \
  --host 0.0.0.0 --port 8090 --models-max 1
```

```ini
[*]
max-context = 65536
max-concurrency = 1
default-max-tokens = 8192
prefill-cublas = true
prefill-chunk = 2048
spec = mtp
vision = true

[qwen3.8-35b-a3b]
model = /models/qwen38-35b-a3b-distill.ninfer
kv-dtype = rk4v4
draft-tokens = 3
lm-head-draft = true
mtp-experts-q4 = true
gdn-state-fp16 = true

[gemma-4]
model = /models/gemma-4-26B-A4B-it-QAT-Q4_0-MTP-ninfer-v3.ninfer
kv-dtype = bf16
draft-tokens = 2
```

- **Id de modelo = nombre de seccion del ini, NO el stem del fichero.** Un fichero
  `qwen38-35b-a3b-distill.ninfer` con seccion `[qwen3.8-35b-a3b]` aparece como `qwen3.8-35b-a3b`
  — ponerle al id la estructura dot/dash legible (`.` para version, `-` para nombre) y la misma en
  todos los perfiles, no heredar el guion bajo del repo HF. El desplegable muestra el id crudo.
- **`--models-max 1` y SOLO descarga (unload), nunca `--model-suspend`.** Con suspend activado el
  router intenta DORMIR la LRU para hacer hueco, y modelos que no soportan suspend (Gemma: el POST
  `/models/sleep` devuelve `model suspend applies to Generation Engines`) hacen fallar la carga del
  nuevo con `cuMemCreate ... OUT_OF_MEMORY` (la LRU sigue residente). Sin suspend el router
  DESCARGA el LRU y carga el nuevo — swap limpio, 45-70 s, Verificado en v100 router
  (`ninfer-router.sh`/`ninfer-router.ini` en `~/produccion/ia-services-stack/`, unit systemd
  apuntando a `ninfer-router.sh`).
- **Acortar el swap (45-70 s) si se alterna a menudo entre modelos del router: el cuello es el
  disco SATA a ~390 MB/s, NO el motor — medido en la V100 (gemma-4/35B):** carga fria desde
  SATA 42-49 s, con el .ninfer en page-cache del kernel 49 s (idem: ninfer lee el artefacto
  saltandose el cache, el page-cache NO le sirve), y con el `.ninfer` copiado a un `tmpfs`
  (p.ej. `/dev/shm` del contenedor, RAM) **8,6 s / pesos a 2,96 GiB/s = 5x**
  (`weights ready 2.96 GiB/s` vs `387 MiB/s` desde disco). La vía suspend queda descartada para
  gemma (`model suspend applies to Generation Engines`), asi que el tmpfs es la unica palanca
  real para swap rapido. COSTE: los pesos residentes en tmpfs son RAM fija (~15 GB gemma, ~36 GB
  ambos modelos — medido MemAvailable 49 -> 3 GB), suficiente para un modelo, no para los dos si
  el host comparte RAM con OVMS/browser. DESPLEGADO 2026-11-25 (a peticion del usuario): AMBOS en tmpfs (qwen 22,4 + gemma 15,8 = 36 GB), con
  `unload-idle-seconds` ELIMINADO del `[*]` (el modelo reside mientras viva el router) y el entrypoint
  `ninfer-container-entrypoint.sh` recopiando los DOS a `/dev/shm/<qwen|gemma>.ninfer` al arrancar,
  condicionado por TAMANO (stat -c%s, no sha256 — hashear cada arranque es lento; el tmpfs sobrevive al
  reinicio del router, no al del contenedor). Swap medido limpio: gemma ~9 s (engine ready total 8,4 / 9,7 s),
  qwen ~24-28 s. RAM 46,9 -> 21,6 GB libres (OVMS ligero).
- **Medir el swap por el LOG del router, no por time_total de un curl**: tu propio trafico de Hermes
  (sesion generando tool calls de 70+ mensajes) dispara el time_total del curl decenas de segundos y lo
  lees como "swap lento" cuando el swap real fue ~9 s. El dato aislado y fiable es el log del motor:
  `docker logs ninfer-serve | grep 'engine ready'` -> `total 8,4 s`. El curl solo confirma que responde.
- **Un slot del catalogo en DISCO rompe el swap rapido**: un tercer id apuntando a `/models/...` (fuera
  del tmpfs) que algo pida (una sesion, un cliente) carga desde disco lento, expulsa al residente y deja
  el siguiente swap en ~45-70 s aunque los otros dos esten en tmpfs; la carga aparece en logs sin req
  correlacionado (`loading weights 16,9 GiB` sin `req#N`). Para swap rapido fiable: mover el modelo al
  tmpfs o QUITAR el slot del catalogo (sin olvidar sincronizar `providers.<x>.models` del config.yaml).

**RAM de host para decidir el tmpfs: auditame ANTES de prometer "ambos caben".** Contra una objecion
del tipo "no se que ocupa la RAM, tenemos 96 GB", audita con
`free -g` + `grep -E 'MemFree|MemAvailable|Cached|AnonPages|Shmem' /proc/meminfo`, pero lee el
resultado CORRECTO: **`Cached` cuenta Shmem/tmpfs DENTRO de si mismo**, asi que la cifra de decenas
de GB que parece "cache reclamable" es en su mayoria RAM fija impostora. El cache de ficheros
realmente reclamable es `Cached − Shmem − SReclaimable` (en la V100 medida: ~1-2 GB, no 50).
MemFree/MemAvailable reales fuera de eso son poquisimo. Huella fija real = AnonPages + Shmem
(en este host ~74 GB de 96 con el stack vivo). **No afirmes "el cache da margen para 36 GB"** — esa
conclusion es falsa: montar AMBOS modelos en tmpfs (36 GB) colapso MemAvailable 22 -> 1,5 GB y
arranco el zram swap activo a 20/48 G, host al limite y paginando. Verificar el cache antes de
prometerlo: la cache suelta real suele ser < 5 GB, insuficiente para dos modelos. Un solo modelo
en tmpfs es lo asumible; los DOS exigen retirar RAM del host de verdad (bajar stack no esencial,
y **OVMS ES la palanca real de RAM de host** (aunque su contenedor muestre solo ~2 GB RSS: el iGPU de
memoria unificada reserva RAM del host como shmem/GTT cuando un modelo grande esta residente).
Medido 2026-11-21: parando OVMS con Qwen3-30B residente, MemAvailable salto 0,4 -> 19,9 GB, Shmem -7,6 GB
y ~5,5 GB de swap liberado — si OVMS no se usa al montar ambos, dejarlo PARADO es la fuente de los ~20 GB
necesarios; un LLM grande cargado en el Arc vacia el margen. REEV prescindible es marginal (~135 MB).

Si el usuario insiste en los dos (el swap de ambos se acelera igual: medido gemma 43->9,6 s,
qwen 67->24,9 s, aunque qwen solo llega a ~1,07 GiB/s desde tmpfs por un cuello del artefacto
rk4v4, no de la ubicacion), el resultado depende del margen del MOMENTO y NO es siempre "sin
margen": el colapso documentado (MemAvailable 22->1,5 GB, zram paginando) ocurrio con OVMS
cargando un LLM grande (Qwen3-30B) que ya se tragaba ~20 GB de shmem/GTT. Con OVMS en modo ligero
(Qwen3B-4B) y 46 GB libres de partida, precopiar los DOS dejo MemAvailable 46,9 -> 21,6 GB y sin
paginado: cabe (el tmpfs cacheado es reclamable). Auditar SIEMPRE `MemAvailable` actual y si OVMS
tiene un LLM grande residente ANTES de montar ambos; si el margen quedara < ~10 GB, ofrecer parar
OVMS o revertir a solo-gemma. El zram ampliado (48 G) es red anti-OOM, no crea RAM real para los
pesos.

**Decision por uso, no por talla: deja el modelo que se usa POCO fuera de tmpfs, apuntando su
`model=` al path de DISCO (`/models/<x>.ninfer`).** El tmpfs no es todo-o-nada: en un router de 2
modelos, dejar el secundario (raro) como una sola copia en disco libera su talla entera de
RAM/residente sin bajar el margen del modelo de produccion (que si patrocina el swap rapido).
Verificado 2026-11: sacar qwen (22,4 GB) de `/dev/shm` -> MemAvailable 27 -> 48 GB, swap zram
33 -> 10 GB, Shmem 23,5 -> ~15 GB, sin downtime (el modelo cargado sigue respondiendo durante el
recargado del router). El swap frio del modelo fuera sube a ~45-70 s: aceptarlo solo cuando ese
modelo se pide con poca frecuencia. Editando `ninfer-router.ini` (seccion `[<id>]`, campo `model`
apuntando a `/models/...`) + `./ninfer-router.sh` se aplica SIN reiniciar el servicio (el router
recarga el preset al arrancar; la carga en curso no se corta). Quitar la linea `copy_to_shm <x>`
de `ninfer-router.sh` para que no lo recopie al tmpfs en el proximo arranque del contenedor.
Para revertir basta devolver el `model=` a `/dev/shm/<x>.ninfer` y restaurar la `copy_to_shm`.

**Los ficheros de `/dev/shm` del router son root-owned y el tmpfs lo monta el contenedor con
`ipc: host`**: un borrado desde el host (`sudo -n rm`) falla con sudo interactivo exigido, pero
`docker exec ninfer-serve rm -f /dev/shm/<x>.ninfer` lo borra (el contenedor corre como root y
comparte el mismo tmpfs). Medir la liberacion con `free -h` ANTES/DESPUES de recargar el router
(el `/dev/shm` del host puede mostrar la copia mientras el proceso la tenga mapeada; el reflejo
correcto de RAM es `MemAvailable`/`Shmem` en /proc/meminfo).

zram NO crea RAM real. Este host tiene `zram0` zstd de 16 G (`zram-swap.service`, ampliable
editando `ZRAM_SIZE=`; ver `/usr/local/sbin/zram-swap.sh`). Para ANADIR swap sin interrumpir el
activo, no redimensiones el que esta lleno (el `swapoff` devuelve los GB en uso a RAM y puede
pinchar): crea un SEGUNDO dispositivo `echo N > /sys/class/zram-control/hot_add` + `disksize` +
`mkswap` + `swapon -p 90` (persistir con un `zram-swap2.service` minusculo). Si el usuario prefiere
un SOLO swap, redimensionar `zram0` (swapoff -> editar ZRAM_SIZE -> restart de la unit) es mas
limpio y requiere margen para el swapoff. Un swap/zram ampliado es red de seguridad anti-OOM, no un
aumento de RAM utilizable: los pesos de los modelos no se comprimen, asi que ampliar zram NO suelta
RAM real para un tmpfs de modelos.
- `GET /models` lista el catalogo con estado (`unloaded`/`loading`/`loaded`), formato real de
  pesos (`meta.ftype`) y flags efectivos (`status.args`, p.ej. `--kv-dtype`); `GET /v1/models`
  lista los ids del preset completo, que es lo que discovery de Hermes lee para poblar el menu.
- Un request nombra su modelo en el body (`model` field, OpenAI-compat); el router lo carga
  on-demand y vacia el LRU al pedir otro. Id desconocido = 404, fallo de carga = 503.

**Editar el catalogo (quitar/añadir un slot)**: el router lee el ini en cada arranque, asi que
cambiar la config es editar `ninfer-router.ini` + reiniciar la unit (sudo interactivo: dar al
usuario `sudo systemctl restart ninfer-serve`, primero daemon-reload si cambiaste la unit). Quitar un
modelo tambien LIBERA disco si borras su artefacto, no basta con ya no servirlo:
1. `patch ~/produccion/ia-services-stack/ninfer-router.ini` — borrar la seccion `[<id>]` completa
   (cabecera de comentario incluida).
2. `systemctl restart ninfer-serve` — arranca de nuevo y vuelve a los ids restantes del preset.
3. Confirmar `GET /v1/models` -> SOLO los ids que quedaron, ningun slot fantasma.
4. `rm ~/produccion/ninfer-v100/models/<artefacto>.ninfer` y medir la liberacion con `df -h`
   **despues** contra `du -sh` del fichero ANTES (DOS copias de un archivo pueden ocupar
   2x el tamano logico, p.ej. `...-v3.ninfer` + `...-v3.ninfer.ninfer` 22 GB cada uno = 44 GB).
   Un modelo puede existir en disco en mas de una variante que el router ya no referencia
   (una vieja + una `-v%`) — borrar todas las que no se sirven.

**Evaluar una recomendacion HF ("hay un modelo X mejor")**: leer primero los `tags` de
`GET /api/models/<org>/<repo>` ANTES de concluir que es un modelo superior. Un id con
`Flash`/`DFlash`/`speculative-decoding-draft`/`block-diffusion` en los tags es un **draft model de
speculative decoding** (p.ej. `z-lab/Qwen3.6-35B-A3B-DFlash`, 771 MB): NO es standalone, no genera ni
afecta calidad, solo acelera (propone tokens en bloque que el target verifica). Y ademas exige un
runtime que soporte el algoritmo DFLASH (SGLang con build DFlash, o vLLM con el PR de DFlash) y va
emparejado a UN target concreto (aqui: `Qwen/Qwen3.6-35B-A3B`) — no sirve para otro modelo. En ninfer
yu su equivalente es `spec=mtp`+`--lm-head-draft`, que es justo lo que ya usas; un DFlash no cabe en
ninfer. Confundirlo con "el mismo modelo pero mejor" lleva a traer de vuelta un target que borraste
para nada.

**Benchear el router en produccion (3 modelos)**: el swap entre modelos lo hace el propio router
(`--models-max 1`), asi que NO hay que parar el motor ni reiniciar nada — basta pedir cada id en
secuencia con `bench_openai_stream.py --model <id>`. El primer TTFT de cada modelo nuevo incluye el
swap de carga (45-70 s) y es chicha, no latencia real: descartarlo de la lectura y citar solo
`.../gen` (decode) y `.../largo` (prefill). ANTES de medir, parar los consumidores swarm de :8090
(wp-editorial_reviewer y wp-translator_translator sirven qwen3.8 via el mesh y se intercalan con el
bench): `ssh_run105.py 'docker service scale <svc>=0 ...'`, medir, y `scale <svc>=1` al final +
verificar que el modelo de produccion (gemma) vuelve cargado.
- **Un modelo que cargas puede ser EVICTADO ~4 s despues por un cliente que re-pide el modelo
  anterior** (el router es models-max 1): el log muestra el `engine ready` del tuyo seguido de un
  segundo `engine ready` del anterior (ping-pong) y tu target vuelve a `unloaded` justo cuando vas a
  medir. No basta con parar los swarm ni con ver `loaded` tras cargar: confirmar que el target SIGUE
  `loaded` a lo largo de todo el bench (poll cada pata) y, si lo evictan, parar tambien los clientes
  loopback del host y re-cargar.

Medido a **140 W cap + fan 45 % (~4900 RPM, V100_DUTY_CAP=45), sin throttle (mask 0x0, ~65 C)**:
qwen3.8-35b-a3b-decode ~125 tok/s (prefill ~1124), qwen3.6-35b-a3b-v3 ~123/1134, gemma-4 ~192/1645.
El cap de potencia + capping de ventilador NO penaliza el decode ni prefill respecto a sin cap; el
Distill sigue sin mejorar velocidad sobre el v3 (~121 vs ~123 gen). El patron 43 tok/s de la pata
`corto` es arranque de stream, no rendimiento (ver su nota en "Artefactos medidos").

**Bench = lanzar directo, no pre-verificacion**: cuando el usuario pide un benchmark de un router
que ya esta sirviendo, correr `bench_openai_stream.py` contra cada id directamente y presentar
números. No hacer una ronda previa de estado de GPU/ventilador/consumidores-como-demostracion — el
bench en si ya arranca colgado de un swap si hace falta y el output habla solo. Verificar salud GPU
importa solo para NO reportar numeros de un throttle (ver regla en "Benchmark sweep procedure"), una
sola comprobacion, no un tour.

