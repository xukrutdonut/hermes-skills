# Serving (production)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


`ninfer-serve` binds 127.0.0.1 by default: ALWAYS pass `--host 0.0.0.0` or port-mapped docker
clients get connection refused. Working launch (detached, survives exec disconnect):
`docker exec -d ninfer-serve bash -c 'exec setsid .../ninfer-serve /models/X.ninfer --host 0.0.0.0
--port 8090 --max-context 262144 --max-concurrency 2 --default-max-tokens 8192 --spec mtp
--draft-tokens 2 >/tmp/serve.log 2>&1 </dev/null'`.

**Concurrencia (`--max-concurrency`): sin el flag queda en 1** (una sola decodificacion a la vez, el
resto en cola `waiting`). Subirlo multiplica el caudal AGREGADO sin penalizar un chat en solitario
(es un techo, no un reparto fijo) y cuesta VRAM despreciable (~+100 MiB). Medido en la V100 (Qwen4-35B
A3B Q4_K_M, build 2026-12-13.5, `--spec mtp 3`): K=4 a 200 tok cada uno pasa de 79 a 152 tok/s
agregados y de 10,1 a 5,3 s de wall; con K=8 el agregado ya no sube (150), asi que 4 es el punto
dulce. **`--spec` capa `--max-concurrency` a 8** (1..64 sin spec). El motor dimensiona la KV como
`max_context x max_concurrency` (`/stats` -> `kv_capacity_tokens`), asi que N lanes con ventanas
grandes reparten ese presupuesto: para N chats largos a la vez, bajar `--max-context` o vigilarlo.
**Arranque tras reboot**: el contenedor `ninfer-serve` es `sleep infinity`, asi que cualquier reinicio
de la maquina deja el motor muerto y los clientes sin modelos. Desde la reorganizacion del stack se
declara en `~/produccion/ia-services-stack/docker-compose.yml` como servicio **`ninfer-server`**
(`container_name: ninfer-serve`, `network_mode: host`, `ipc: host`, `devices:
[nvidia.com/gpu=all]`, `models` y `grafts` en RO, CMD `sleep infinity`); el motor lo lanza
`ninfer-serve.sh`, igual que la unidad systemd `ninfer-serve.service` (oneshot + RemainAfterExit),
que sigue siendo el camino tras un reboot.

```bash
docker compose --profile ninfer up -d ninfer-server   # exige la V100 enumerada
./ninfer-serve.sh                                     # o: systemctl start ninfer-serve
```

- **El servicio va en `profiles: ["ninfer"]` a proposito.** Con `devices: [nvidia.com/gpu=all]`,
  si la eGPU no esta enumerada el arranque muere con
  `failed to stat CDI host device "/dev/nvidia-uvm"` y **aborta el `up -d` de TODO el stack**, no
  solo ese servicio. Prueba de que no esta: `lspci -nn | grep -i 10de` vacio, sin `/dev/nvidia*`,
  `dmesg | grep NVRM` -> `No NVIDIA GPU found`. Por eso va en perfil aparte: el resto del stack
  arranca sin la V100.
- `container_name` fijo: si ya existe un `ninfer-serve` creado a mano (`docker create`), el `up`
  falla por nombre duplicado -> `docker rm -f ninfer-serve` antes del primer `up`.
- Con `network_mode: host` el `--host 0.0.0.0` deja de hacer falta y publica 8090 en toda la LAN;
  si solo lo consume Hermes en local, bindear `127.0.0.1`.

**Verificacion tras reboot o GPU caida**: no declarar el servicio arriba por `active (exited)`, un
contenedor `Up` o una respuesta de `/v1/models`; tras un fallo de GPU, ese endpoint puede contestar
mientras las generaciones quedan colgadas. Comprobar en este orden:

```bash
nvidia-smi
curl -sS --max-time 5 http://127.0.0.1:8090/v1/models
curl -sS --max-time 120 http://127.0.0.1:8090/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"ninfer","messages":[{"role":"user","content":"Responde solo: OK"}],"max_tokens":8,"temperature":0}'
```

Si `nvidia-smi` devuelve `Unknown Error`, revisar `sudo dmesg | grep -Ei 'nvidia|nvrm|xid|pcie'`.
Con Xid 79 (`GPU has fallen off the bus`) o `Device config space inaccessible`, parar `ninfer-serve`
y resolver primero el estado de GPU/host; no relanzar el motor ni repetir inferencias contra un
backend que solo conserva el socket.

**Huella de Xid 79** = `lspci -s <slot>` sigue listando la Tesla pero `nvidia-smi` dice
`Unable to determine the device handle for GPU0 ... No devices were found`, y cualquier engine muere
en 2 s con `cudaErrorNoDevice`. No se recupera sola, ni reiniciando el contenedor, ni con TERM/KILL:
`nvidia-smi -r -i <slot>` o reboot, ambos root. El mensaje compañero `Xid 154 ... GPU Reset Required`
confirma que hace falta reset, no basta reconfigurar.

**Antes de relanzar el motor tras un "ya he reiniciado", verificar que el arranque es OTRO**:
`who -b` y `journalctl --list-boots --no-pager | tail -3` (el boot 0 con hora vieja = no hubo reboot;
`uptime -p` de horas lo delata igual). El usuario puede haber reiniciado el contenedor, otra maquina o
nada; relanzar el motor sobre un boot sin GPU solo produce otro `cudaErrorNoDevice`. Si el boot sigue
siendo el mismo, decirlo con la evidencia (`who -b`, uptime, nº de mensajes NVRM recientes) en vez de
repetir el intento.

### El llama-server de Hermes NO sirve la V100; sirvela ninfer

El runtime llama.cpp que Hermes empaqueta con su runtime (build `llamacpp-cuda-<build>` de ~/.hermes/tools)
solo trae kernels **sm_75 (Turing)**: ante la V100 (sm_70) falla con `no kernel image is available for
execution on the device` / `failed to initialize CUDA: no CUDA-capable device detected`, y el router de
Hermes reintenta en bucle spawn->abort. **Ese bucle de reintentos se lee como una descarga infinita**, aunque el
modelo ya este en disco y no haya ningun `.part`/`.incomplete`. No diagnosticarlo como descarga: verificar que
los ficheros estan (`ls ~/.hermes/models`), leer el preset en
`~/.hermes/runtimes/llamacpp/presets.ini`, y comprobar la arquitectura del build CUDA en `~/.hermes/tools/`.
La V100 la sirve ninfer :8090 via el alias del perfil, nunca el llama-server de Hermes (idem llama-swap/strata).

**Liberar el peso de un modelo que no toca cargarse** (llena disco y alimenta el bucle de reintentos):
1. Matar el llama-server en loop sobre ese modelo (`pgrep -af 'port.*18434'`, kill; o el puerto del preset).
2. `rm` de los ficheros del modelo Y de sus `assets/` (mmproj / draft): el draft y el mmproj son ~1 GB cada uno.
3. Quitar la seccion `[<modelo>]` de `presets.ini` y volver `hermes-decision.model_id` a `null`; si queda,
   Hermes lo reintenta/redescarga. El fichero puede haber sido reescrito por el runtime con otra config
   (ctx/draft distintos de tu ultima lectura): releer con read_file y `patch` el tramo exacto, no sobrescribir.
4. Liberado real en disco = diff de `df -h` antes/despues, no el tamano logico (los GGUF borrados del mismo
   dir frian el resto del sector).

**Handle NVIDIA oculto de embeddings**: `openvino-embedding.service` puede abrir
`/dev/nvidia0`, `/dev/nvidiactl` y `/dev/nvidia-uvm` aunque compute en Intel; esas referencias
impiden descargar `nvidia_uvm` antes de una recuperacion. Mantener este drop-in, reiniciar el
servicio y confirmar con `sudo lsof /dev/nvidia0 /dev/nvidiactl /dev/nvidia-uvm` que no quedan
handles antes de tocar modulos:

```ini
# /etc/systemd/system/openvino-embedding.service.d/override.conf
[Service]
Environment="CUDA_VISIBLE_DEVICES="
```

`CUDA_VISIBLE_DEVICES=` evita que ese servidor vuelva a abrir la NVIDIA tras un reinicio; no cambia
su backend OpenVINO.

**Renombrar/consolidar un runtime dir**: es un mv + retag + recreate + sed de referencias, en este orden
sobre el runtime vivo:
1. `mv <dir>` (mismo filesystem -> instantaneo aunque sea decenas de GB); `docker tag <vieja>:t <nueva>:t` y
   `docker rmi <vieja>:t` (misma imagen, solo cambia el tag).
2. Recrear el contenedor que mounte ese dir con los nuevos paths (`docker rm` + `docker create ...
   -v <nuevo>/models:/models`), y `docker update --restart unless-stopped`.
3. `sed -i` del path/tag en `ninfer-serve.sh`, la unit en `~/produccion/ia-services-stack/`, y `compose.yaml`.
4. Actualizar SKILL.md de este skill (los worktree/imagen se nombran por su path canonico).
Un rename puede dejar un `ninfer-build` parado con mounts que resulevvan de nuevo al dir renombrado:
revisar sus mounts con `docker inspect ninfer-build` tras el mv.

Actualizar `/etc/systemd/system/ninfer-serve.service` requiere sudo interactivo (el sandbox no lo
tiene): escribir la unit nueva en `~/produccion/ia-services-stack/ninfer-serve.service` y dar al
usuario `sudo cp` + `sudo systemctl daemon-reload` + `sudo systemctl restart ninfer-serve`
(esté ultimo solo cuando `nvidia-smi` liste la V100 tras un `GPU fallen off the bus`).

**La unit puede tener la linea `ExecStop` silenciosamente MUERTA**: cuando systemd loguea
`Ignoring unknown escape sequences` al cargar la unit (escapes `\$`/`\$(...)` mal escritos en
`ExecStart`/`ExecStop`), NO ejecuta esa linea — y sin un `ExecStop` funcional, `systemctl stop` no
mata nunca el motor: una generacion colgada sigue quemando la GPU "sin sentido" mientras el usuario
cree que la paro. Sintoma externo: `systemctl stop ninfer-serve` no libera la VRAM. Verificar
siempre `journalctl -u ninfer-serve.service -b | grep -i 'escape'` al diagnosticar; la correccion
es reescribir la linea sin las secuencias de escape y `daemon-reload`.

**Un cuelgue del host con el ventilador V100 a tope NO es fallo del ventilador**: el fanctl de
`.101` escala a duty maximo cuando MUERE la telemetria del host (`:9101`) — un host colgado corta la
telemetria y el fan sube como failsafe correcto, mientras la inferencia colgada sigue a plena GPU.
Antes de culpar al fan/curva, confirmar el cuelgue del host: `journalctl -b -1 -e` cortado en seco
SIN linea de shutdown = crash/reset duro (no apagado), y `ls /var/lib/systemd/pstore/` reciente
VACIO = no es panic de kernel (no hay trace que investigar). El fan "quemando sin sentido" es el
failsafe obrando + una generacion sin timeout; el fan no es el problema.

**El arranque del motor esta `enabled` y el contenedor `restart=unless-stopped`**: cada boot intenta
cargar el 35B aunque nadie vaya a usarla (y con la GPU apagada falla con `Exit 255`, lo cual es
correcto e inofensivo). Si el "calor sin sentido" se da en arranques sin uso, la pieza es el arranque
automatico, no el engine: `systemctl disable ninfer-serve` y arrancarlo solo `ninfer-mgr.sh restart`
cuando se vaya a servir.

Production container `ninfer-serve` (2026-11-11) = `docker create` from the SELF-CONTAINED
`ninfer-v100:bench` image (`/build/apps/ninfer-serve` lives IN the image; only `models` + `grafts`
are bind-mounted). CMD is `sleep infinity`, restart unless-stopped, so `docker restart` does NOT
bring the engine back - kill the PID with the ANCHORED pattern (`pgrep -f '^/build/apps/ninfer-serve'`)
and re-exec the launch; `pgrep -f ninfer-serve` sin anclar coincide con la cmdline del `sh -c` que lo
lanza y mata el arranque entero (`status=143` en la unit).
Si el motor quedo **defunct** (el hijo ninfer-serve se ve `<defunct>` y el `sh -c setsid ...`
padre sigue vivo), puede que no se deje matar: su dueño es `root` y este sandbox es `arkantu`, asi que
`kill`/`kill -9` fallan con `Operation not permitted` antes siquiera de evaluar si hay hang (estado
que puede pasar a `D` si el driver esta tambien colgado). No reintentar: es senial de GPU colgada,
ver la fila Xid 79/`Unable to determine the device handle` de la tabla de arranque; la VRAM no se
libera hasta que un proceso root mata al padre y la GPU se recupera (reflejo del caso "only N bytes
are free before loading weights").
NEVER `docker exec ... pkill -f ninfer-serve`: the pattern matches the exec's own bash cmdline and it
kills itself / the container. Registry `.101:5555`: la imagen de record es ahora
**`ninfer-v100:1.7.2-sm70`** (9.6 GB, digest `11cac5808140…`), construida con
`~/produccion/ninfer-v100/Dockerfile.registry`: base cuda 12.8.1-runtime + libavformat60/codec60 +
libcurl4/libgomp1/python3, y DENTRO `/build/apps` (5 binarios sm70, 1.7 GB) y `/src` (src, tools, docs,
scripts, third_party, CMakeLists del commit f4aab2a). Push verificado comparando el digest local con
`GET /v2/ninfer-v100/manifests/<tag>` del registry. Los tags `r1` y `bench` son historicos y `r1` es
SOLO la base CUDA 12.8 (sin `/build/apps`): no es un runtime de respaldo. El default de `ninfer-serve.sh` NO puede ser la
tabla n-gram de Qwen3.8-Flash-Next (el motor la rechaza como modelo: necesita `--ngram-table` junto
a un modelo real); el default util es un artefacto de modelo (`qwen3_6_35b_a3b.ninfer` o el 35B NVFP4
v3 de `WaveCut/Qwen3.6-35B-A3B-NVFP4-NInfer-v3`, 21 GiB). Benchmark + final config:
`xukrutdonut/ia-services-gpu-stack` -> `benchmark/ninfer-v100-benchmark-2026-11-09.md`.

### KV / context sizing (V100 32GB, qwen3.6-35b-a3b v2)

`--kv-capacity` (explicit) is sized as `max_context x max_concurrency`, 64 tokens per page; the
startup line `capacity | KV N tokens, bf16, explicit | pages A/B | runtime X GiB | free Y GiB` is the
truth to read after every relaunch. Measured on this artifact: ~13 KiB of VRAM per token, weights
20.4 GiB, so 262144 x 2 = 524288 tokens -> runtime 8.39 GiB, free 3.96 GiB, GPU 28.4/32.8 GiB.

`--default-max-tokens` defaults to **8192 and is RESERVED from the context**: with `--max-context
16384` any prompt over ~8k tokens was rejected mid-flight with `HTTP 400 context length exceeded`
("rejected during prepare"), which the client surfaces as a truncated stream
(`TransferEncodingError: Not enough data to satisfy transfer length header`) and LiteLLM as
`prepared prompt exceeds Engine max_context`. Long Open WebUI chats with 40+ MCP tool schemas hit
this constantly. Fix the engine's max_context, not the client, and declare the same numbers in
LiteLLM `model_info` (`context_length`, `max_input_tokens`, `max_output_tokens`) so the mesh stops
touting 16k.

Prefill on a 70k-token prompt measured 325 tok/s (TTFT 3m35s); 200k+ prompts take ~10 min, so an
aborted long-prompt test keeps prefilling server-side after the client dies - kill the engine (or
wait) instead of assuming the disconnect cancelled it.

