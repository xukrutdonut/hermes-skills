---
name: ninfer-inference-ops
description: Build and run ninfer (NInfer .ninfer artifacts) on the V100.
version: 1.1.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [ninfer, inference, cuda, v100, model-server]
    related_skills: [lm-studio-ops]
---

# NInfer on V100

## When to Use

Building the ninfer engine for the Tesla V100; downloading, verifying, swapping or serving a
`.ninfer` artifact (CLI or ninfer-serve); diagnosing an engine that dies at startup or a `:8090`
that does not answer after a reboot.

## Despliegue actual: ninfer-volta en contenedor docker (DFlash2 K=7, KV fp8, contexto 800k)

El `:8090` lo sirve el contenedor docker `ninfer-volta` (imagen local `ninfer-volta:local`,
`--restart unless-stopped --gpus all --network host -e TZ=Europe/Madrid --ulimit memlock=-1
--security-opt seccomp=unconfined`), SIN api-key (`auth disabled`). Monta
`~/modelos-local/ninfer-volta/current:/opt/ninfer:ro` (symlink a `builds/<sha12>`) y
`/mnt/data/modelos/ninfer/qwen4-unbound-volta-v2:/models:ro` (artefacto
`qwen4_35b_a3b_unbound.ninfer` de `drcain/Qwen4-35B-A3B-Unbound-NInfer-V100`). Flags vigentes:
`--model-id qwen4-35b-a3b --max-context 800000 --context-capacity auto --kv-dtype fp8
--linear-state-dtype fp32 --ple-placement auto --host-cache-capacity 0B --memory-headroom 512MiB
--prefill-chunk 8192 --max-concurrency 4 --spec dflash2 --draft-tokens 7 --proposal-head optimized
--cuda-graph --prefix-reuse --checkpoint-interval 4096 --no-thinking --vision
--vision-memory-budget 1GiB --gpu-timing`. Arranque verificado: `KV ~873.949 tokens | ~1.1 x
800000-token contexts`, `dflash2 | draft window 7`, `checkpoint interval 4096`, `/v1/models`
`max_model_len: 800000`. Logs con `docker logs --tail 4000 ninfer-volta`; `/metrics` con prefijo
`ninfer_` (no `llamacpp:`); `/v1/models` sin `status`. `ninfer-v100.service` (NInfer-all router) está
PARADA y deshabilitada y `mistral5-nano` ya no se sirve. Build, compatibilidad de artefactos
(WaveCut/NInfer-all ↔ upstream son incompatibles), bench y optimización para Hermes Agent:
`references/ninfer-volta-v100.md`. El cron `actualizacion-diaria-ninfer-volta` (03:30) compila el
commit nuevo de la rama `volta` en builder, prueba en :8097 y solo entonces repunta el symlink
`current` y recrea el contenedor (deja el build anterior para rollback).

**Recuperar :8090 tras caída de GPU o reboot**: antes de tocar `ninfer-volta`,
para y deshabilita unidades obsoletas de la etapa `ninfer-serve`
(`v100-runaway-watchdog.service`, `ninfer-serve.service`) que lanzan bucles
`docker start ninfer-serve` / `docker inspect` y dejan el daemon ocupado; luego
`docker ps -a | grep ninfer-volta`: si está `Exited`, `docker start ninfer-volta`
y espera `/health`. No asumir que la política de reinicio lo arranca tras una
caída.

## Despliegue anterior: router nativo NInfer-all (unidad systemd --user, parada y deshabilitada)

`ninfer-v100.service` NO fija un artefacto: arranca el `ninfer-serve` del `ninfer-all-<fecha>` que
figura en su `ExecStart` (leer la unidad: cada actualización reescribe esa ruta; no asumir la fecha
de memoria) en **modo router** (`--models-preset ~/modelos-local/ninfer/ninfer-router.ini
--models-max 1`) con dos secciones: `[qwen4-35b-a3b]` y `[mistral5-nano]` (ctx 65536 para Nano,
que Hermes exige >=64k; `no-thinking = true` lo ignora el template de Mistral). `/v1/models` lista
los dos ids y la primera peticion a uno no cargado descarga el LRU y carga el pedido dentro de la
misma peticion (swap medido: qwen4 ~57 s, mistral5-nano ~2 m 38 s; el timeout de stream local de
Hermes es 900 s). Añadir un modelo = seccion `[id]` en el ini + `systemctl --user restart
ninfer-v100`. `ninfer-mistral5-nano.service` queda deshabilitada como alternativa manual.

El `:8090` de Khazad-dum lo sirve la unidad systemd DE USUARIO `ninfer-v100.service`
(`~/.config/systemd/user/ninfer-v100.service`, enabled + linger): binario
`~/modelos-local/ninfer/bin/ninfer-all-<fecha>/ninfer-serve` sobre el `.ninfer` de
`~/modelos-local/ninfer/<dir-modelo>/`, con `--models-preset ~/modelos-local/ninfer/ninfer-router.ini
--models-max 1 --structured-output --host 0.0.0.0 --port 8090 --stats-port 8091 (SIN `--api-key` desde 2026-12-23: bug de auth del binario 2026-12-21.1, ver sección 401)
(los límites por modelo van en el ini; `--structured-output` es global y hace falta para tools estrictos
y `response_format`). Docs del servicio:
`~/produccion/ia-services-stack/docs/v100-ninfer-v100.md`. Operativa:
`systemctl --user status|restart ninfer-v100`, `journalctl --user -u ninfer-v100 -f`.
Con el router, el restart es inmediato (el motor no carga nada al arrancar; cada modelo paga su
carga en la primera peticion que lo pide) pero igualmente corta las generaciones en vuelo,
incluida la sesion de Hermes que depende del modelo: no reiniciar a la ligera.

### Actualizar NInfer-all (release `iamwavecut/ninfer-all`)

- Listar versiones: `gh release list -R iamwavecut/ninfer-all -L 5` (pueden salir muchas al día, tag
  `YYYY-MM-DD.N`). Para V100 descargar el paquete `ninfer-linux-x64-cuda12.9-sm60-61-70-75-80-86-89-<hash>.tar.zst.001`
  y su `SHA256SUMS-<mismo-sufijo>.txt`; si el release parte el paquete en `.002`..., bajar todas las
  partes del mismo prefijo. No usar el paquete `cuda12.9-13.4` (dual) ni `cuda13.4` (sin sm_70).
- Verificar `sha256sum -c SHA256SUMS-*.txt` antes de descomprimir (si hay varias partes:
  `cat part* | zstd -dc | tar ...`).
- Extraer: `zstd -dc <tar.zst.001> | tar x -C ~/modelos-local/ninfer/bin/ninfer-all-<tag> --strip-components=1`
  (el tarball trae un directorio de primer nivel `ninfer-linux-x64-...`; el `ExecStart` espera
  `ninfer-serve` directamente dentro de `ninfer-all-<tag>/`). Comprobar `./ninfer-serve --version`
  → `ninfer-serve <tag>+<hash>`.
- Editar la ruta en `~/.config/systemd/user/ninfer-v100.service` y
  `systemctl --user daemon-reload && systemctl --user restart ninfer-v100`. El router arranca vacío:
  `/v1/models` sale `unloaded` hasta la primera petición (qwen4 35B tarda ~70 s en cargar); no medir
  hasta que responda. Conservar las carpetas viejas en `bin/` para rollback (revertir la ruta de la unit).
- El cron diario `actualizacion-diaria-ninfer-volta` actualiza la rama `volta` de `drcain1/ninfer-volta`
  (ver `references/ninfer-volta-v100.md`); NInfer-all (`iamwavecut/ninfer-all`) se actualiza a mano con
  estos pasos. `ninfer-v100.service` está parada y deshabilitada; si se reactiva como fallback,
  reorientar antes el cron.

`--structured-output` es obligatorio para agentes: sin el, Mistral 5 Nano deja los tool calls con JSON malformado como texto (`[TOOL_CALLS]...[ARGS]{...}`) y `response_format` da HTTP 400 (`title_generation` falla siempre); con el, los tool calls estrictos van por gramatica XGrammar y `response_format` funciona (verificado 2026-12-23 en Nano: delegate_task anidado devuelto como tool_calls con args JSON valido).

**Pitfall Hermes 404 al cambiar de modelo en el menu**: si el picker lista varios ids servidos por
un motor de un solo slot, pedir uno no cargado da `HTTP 404: model '<id>' not found`
(`~/.hermes/logs/errors.log`). No arreglarlo con dos unidades en el mismo puerto ni con
`discover_models: false`: meter ambos ids como secciones `[id]` del ini del router (`--models-max 1`),
que hace el swap on-demand y se ve en `/v1/models` con `status.value: loaded|unloaded`.

## Vaivén de carga entre los modelos del router (swap ping-pong): diagnóstico

Cuando el usuario dice que ninfer "está cargando y descargando" los modelos, casi siempre es el
swap on-demand de `--models-max 1` expulsando uno porque otro cliente pide el otro — NO una
descarga de red (confirmarlo: no hay procesos `hf`/`aria2`/`curl`, el `.ninfer` está completo en
disco; lo que se ve en el journal son líneas `loading weights N%` a ~330-370 MiB/s desde disco).

Mecanismo: con un solo slot, cada petición a un modelo no cargado descarga el residente y carga el
pedido (qwen4 ~1 min, mistral5-nano ~2-3 min). Si dos clientes piden modelos diferentes a la vez,
cada turno de uno expulsa al otro, las peticiones largas del otro lado (prompts de 150-190k tokens)
se encolan y ambas sesiones quedan `waiting for stream response (... first_chunk)`; en el journal
es el patrón `req#N done` → `starting engine` → `engine ready | <otro modelo>` repitiéndose cada
pocos minutos.

Pasos de diagnóstico (sin reiniciar el motor: el restart corta generaciones en vuelo):

1. `journalctl --user -u ninfer-v100.service --since '3 hours ago' --no-pager -o cat | grep -E 'engine ready|starting engine'`
   → secuencia de cargas y sus duraciones. Cada carga va precedida del `req#N done` del modelo
   anterior que duró más que la ventana: ese es el cliente que cede.
2. `journalctl ... | grep -E 'req#[0-9]+ started'` — los bloques con `tools 36` y ~80-100 mensajes
   son el chat de escritorio largo (qwen4-35b-a3b); los de `tools 5/27` y `2 messages` suelen ser
   sesiones de cron.
3. `ss -tnp | grep ':8090'`: si todas las conexiones pertenecen al mismo pid del gateway de Hermes,
   los clientes son sesiones/perfiles de Hermes (no hay que buscar procesos ajenos).
4. Identificar qué sesión pide cada modelo en `~/.hermes/state.db` (abrir con
   `sqlite3.connect('file:...?mode=ro', uri=True)`):
   `select id,source,model,title,message_count,last_activity_at,last_activity_description from sessions order by last_activity_at desc limit 15`
   y `select session_id,model,task,last_seen from session_model_usage order by last_seen desc limit 20`.
   Sesiones `source=cron` con el modelo por defecto del perfil frente a sesiones `source=local` con
   otro modelo = el vaivén. `~/.hermes/cron/executions.db` tabla `executions` (`status='running'`)
   da los job_id en vuelo; en `~/.hermes/cron/jobs.json`, `model: None` significa que el job usa el
   `model.default` del perfil (no lo fija, y puede caer en el modelo más lento).
5. Causa habitual: `model.default` de `~/.hermes/config.yaml` (o del perfil) es un modelo y los
   chats de escritorio usan otro alias del mismo router. Arreglo: alinear todo a un modelo (pinar
   los cron jobs a qwen4-35b-a3b o cambiar `model.default`), no tocar `--models-max` ni reiniciar
   a la ligera. Si se decide matar ejecuciones cron atascadas, comprobar antes que no son las que
   sostienen trabajo real.

El despliegue docker anterior — Compose `ninfer-server` de `~/produccion/ia-services-stack`
(router ninfer PID 1, imagen `ninfer-serve-asha`, preset `ninfer/ninfer-router.ini`,
`ninfer-mgr.sh`/`ninfer-router.sh`/`ninfer-serve.sh`) — queda HISTÓRICO: sus contenedores
están Exited, aunque los scripts y el ini siguen en disco por si se revierte. Las
instrucciones con `sleep infinity`/`docker exec ninfer-serve` son de esa época.

**Regla: verificar la forma real del servicio antes de operarlo.** El usuario lo denomina
'ninfer-v100 / el contenedor de docker' por costumbre y la documentación interna puede
estar desfasada en cualquier dirección; ni el nombre del provider ni la memoria bastan.
Decisivo: `ss -tlnp` sobre el puerto (pid + binario reales) y `/proc/<pid>/cgroup`
(unidad systemd de usuario vs cgroup docker).

## Lentitud con tareas concurrentes: medir antes de tocar KV

**Pitfall de medida**: el campo `throughput`/`tokens_per_second` de `/stats` es un promedio
ACUMULADO desde el arranque (`committed_decode_tokens / uptime`), no la velocidad actual; leerlo
como "ahora va a 6 tok/s" produce un diagnóstico falso. La velocidad real está en el journal:
`journalctl --user -u ninfer-v100 --since -2h` líneas `throughput | 5.0s | ... decode Y tok/s
| running N (decode-ready b) | batch Z | host H% (us)`. Para tok/s por lane filtrar solo líneas
con todas las lanes en `decode-ready` y dividir el agregado entre N (sin `prefill` en el paréntesis).
Además, el motor puede tener peticiones de otro cliente en vuelo (`ss -tnp | grep :8090`: suele
ser `hermes`): un bench K=4 encolará dos si ya hay dos lanes ocupadas → TTFT de varios segundos.

Medido en qwen4-35b-a3b (`--spec mtp --draft-tokens 3 --max-concurrency 4`, contextos 70-130k
tokens): 1 lane 91 tok/s; 2 lanes 134 tok/s agregado (67/lane); 4 lanes 163 (41/lane). El
agregado satura en ~150-190 tok/s: N tareas concurrentes se reparten ~90/N tok/s, es el techo de
cómputo de una V100, no un problema de caché.

Antes de proponer más KV:
- `:8090/metrics`: `kv_cache_usage_ratio` (0.2 en uso normal) y `kv_cache_tokens`; la capacidad
  `kv_capacity_tokens` del `/stats` es `max_context × max_concurrency` (4 × 262144 = 1M tokens).
- En las líneas de throughput, `host 0.0% (0 us)` = la KV activa nunca se lee de la RAM. Si es 0%
  y la ratio es baja, ampliar KV / `--kv-host-mib` no cambia nada. Ojo: `occupancy.host_kv_bytes`
  del `/stats` (4-8 GiB) es el tier Host del prefix cache (`--host-kv-mib`, default 8192 MiB), no
  la KV activa; no confundirlo con spill.
- Un proceso ninfer por "réplica" no cabe: pesos ~23 GiB de 32, ~1 GiB libre de VRAM.

Palancas reales para la experiencia concurrente (acordar antes: el restart corta las generaciones en
vuelo, ~40-60 s):
- `--prefill-stall-budget-ms round`: trocea el prefill a ~un round de decode mientras otras lanes
  generan (default 0 = chunk entero con concurrencia ≤8; con una lane prefilling la tasa agregada
  cae de ~134 a ~60 tok/s y el batch a 1.43).
- `--max-concurrency 8` (máximo con `--spec`) solo evita la cola a partir de la 5ª petición: cada
  lane baja a ~20 tok/s y el agregado no sube.
- `--kv-capacity`, `--kv-host-mib` (default 0/off), `--host-cache-mib` / `--host-kv-mib` (tier Host
  del prefix cache) están en `--help` del propio binario (`ninfer-serve --help`).

## Bench limpio de prefill/decode (y coste del transporte USB4 vs OCuLink)

**Reglas de medida (un bench que no las cumple no vale):**

- **Prefijo único en cada prompt** (`[espécimen <hash>] ...`) y verificar `cache 0 (0.0%)` en la línea
  `req#N done`. Con `cache N%` (prefix/long anchor) el campo `prefill X tok/s` divide el prompt
  COMPLETO entre el TTFT de los tokens nuevos: da cifras infladas y no comparables. Con cache 0,
  `prefill` del motor = `prompt_tokens / TTFT` y es la cifra a citar.
- **Esperar a que :8090 esté libre antes de cada medida**:
  `ss -Htn state established '( sport = :8090 )'` debe dar 0. Otro perfil de Hermes (p.ej. `localai`)
  puede estar usando qwen4 y disparar peticiones cada 2-5 s que bajan el decode por lane y ensucian el
  el prefill. Después, leer `journalctl --user -u ninfer-v100 --since @<t0>` y confirmar que solo hubo
  UN `req#N started` en la ventana; si hubo otro, repetir. Script: `scripts/bench_clean_prefill.py`
  (espera hueco, hace prompts únicos, detecta solapamiento y recoge `req#done`). Con `ninfer-volta` el
  estado en vuelo se lee en `curl -s http://127.0.0.1:8090/metrics | grep ^ninfer_requests_running`
  (debe ser 0 antes y después) y el log en `docker logs --tail 4000 ninfer-volta` (se pierde al
  recrear el contenedor: leerlo antes de `docker rm`). Un bench contra :8090 mientras otra sesión de
  Hermes genera (p.ej. 52k→6.9k tokens) da ~30-45 % menos tok/s (81/142 en vez de 124/232).
- **Probe común por API para comparar motores**: `scripts/bench_openai_probe.py --engine <nombre>
  --url http://127.0.0.1:<puerto> --model <id> --out <json>` sirve igual para NInfer, ninfer-volta y
  RustingStrata: prefill sintético único 5k/21k/84k (`max_tokens=1`, tok/s = prompt_tokens/wall) y
  decode 400 tok temp 0.7 (tok/s efectivo = completion_tokens/wall); guarda JSON crudo. NInfer y RS
  ≥1.8.9 devuelven además `timings` (`predicted_per_second`, `draft_n_accepted/draft_n`) que se puede
  citar al lado del efectivo.
- **Ojo con `req#done` en sesiones Hermes**: sus `prefill ~500 tok/s` son con 98% de cache de prefijo
  (prompt completo / TTFT de ~400 tokens), no es la velocidad real de prefill.
- **MTP vs `--spec none`**: con `--spec mtp --draft-tokens 3` el prefill baja ~10% y el decode sube
  20-80% (la aceptación se dispara con texto predecible: hasta 2x, p.ej. 211 tok/s con 99,5% vs
  122 tok/s en prosa con ~42%). No mezcles configs al comparar; si el modelo se para antes de
  `max_tokens`, pide una tarea que fuerce longitud para medir decode sostenido.
- **DFlash2 no siempre gana a MTP**: antes de pasar `--spec dflash2`, comprueba que el `conversion.json`
  del `.ninfer` tenga componente `dflash2` (los UD-Q4_K_M/UD-IQ4_XS solo llevan `mtp`). En Qwen4-35B-A3B
  sobre la V100, con el artefacto Q4_K_S que sí trae ambos, el MTP afinado rinde ~10% más en prosa que
  DFlash2 6 drafts y la aceptación de DFlash2 es mucho menor; ver `references/qwen4-ninfer-artifacts.md`.
- **Cifras de prefill de runs distintos no son comparables**: la V100 de este host tiene thermal-guard
  (~78-80 °C baja el SM clock a ~1.230-1.400 MHz) y el prefill es compute-bound; entre runs del mismo
  día puede oscilar ~30%. Para un A/B de flags/versiones, intercalar y anotar `temperature.gpu, clocks.sm,
  power.draw` por run (el probe `scripts/bench_openai_probe.py` los guarda en `gpu_before/gpu_after`).

**Transporte (OCuLink vs USB4, mismo build 2026-12-13.5 y mismos flags MTP 3):**

- OCuLink: prefill 1,50k @5k · 2,08k @21k · 2,07k @84k (con `--spec none`: 2,31-2,35k).
- USB4 (UT4G v1.6, enlace PCIe Gen3 x4): 1,49k @5k · 1,92k @21k · 1,91k @84k con el mismo probe;
  1,58-2,11k en prompts propios sin caché entre 3k y 135k. **USB4 pierde ~7-20% de prefill, más
  cuanto más largo es el contexto; el decode no baja** (122 tok/s en prosa corta; 90 tok/s a 50-100k).
- **Por qué**: el KV de atención dispersa vive en RAM pinneada del host (22,5 GiB; solo 2,75 GiB en
  GPU = 32.768 pos/capa) y en contexto largo el prefill lo mueve por PCIe en cada chunk; el túnel
  USB4 (ASM2464PD) tiene más latencia y menos banda que OCuLink Gen3 x4 directo. No es térmico ni de
  relojes (76-81 °C, 1230-1380 MHz, sin throttle); ECC estaba activo en ambas fechas, así que
  tampoco explica la diferencia.
- **No des por buena la cifra recordada**: "por OCuLink iba a 1.000 tok/s" suele ser el 936 tok/s de
  **RustingStrata** a 84k, no NInfer (que en OCuLink daba 2,0-2,3k). Re-medir con el mismo probe
  `~/v100-benchmarks/rustingstrata/probe_ninfer_prefill.py` antes de concluir que hay regresión;
  ese probe reutiliza prefijo y da cache 22-24% (long anchor), así que usa su campo `prefill` del
  motor o resta los tokens cacheados.
- **Topología por transporte tras un reinicio**: OCuLink = root port `0000:00:06.0` con la V100 en
  `0000:01:00.0` (link 8 GT/s x4); USB4 = `00:07.1` → `2c:00.0`/`2d:00.0` → `2e:00.00`. Si tras
  reiniciar con OCuLink `lspci` no muestra NI `00:06.0` NI `10de`, el enlace no entrenó (el root
  port ni se crea): es físico (cable OCuLink, asiento del M.2, 12 V de la tarjeta; cycle de 12 V de
  ~30 s); `/sys/bus/pci/rescan` no lo resucita. `v100-recover.service` solo conoce la ruta USB4
  (`2e:00.0`) y falla con "no enumerada" en este caso.

## Runtime de unica fuente (renombrado `ninfer-jimmy` -> `ninfer-v100`; partes históricas)

El runtime vivo es **`~/workspace/ninfer-v100`** (antes `ninfer-jimmy`; fork JimmyMax, imagen
local `ninfer-v100:bench`; el `mv` fue en el mismo filesystem, instantaneo aunque sean ~54 GB). El
binario vive DENTRO de la imagen (`/build/apps/ninfer-serve`); solo se
bind-mountean `models/` y `grafts/`. Todo path nuevo (compose, unit, `ninfer-serve.sh`) va contra
`~/workspace/ninfer-v100` | `ninfer-v100:bench`; grep `ninfer-jimmy` en
`~/produccion/ia-services-stack/` y el skill para cazar restos. Modelos en
`~/workspace/ninfer-v100/models/` (el 35b renombrado a `qwen3_6_35b_a3b.ninfer`; default Flash-Next
IQ4_NL vía `NINFER_MODEL`). Tras un `mv` del runtime hay que RETAGGEAR la imagen
(`docker tag <viejo>:bench ninfer-v100:bench`) y RECREAR el contenedor:
`docker create --name ninfer-serve --device nvidia.com/gpu=all --security-opt seccomp=unconfined
-v ~/workspace/ninfer-v100/models:/models:ro -v ~/workspace/ninfer-v100/grafts:/grafts:ro --ipc host
ninfer-v100:bench sleep infinity` + `docker update --restart unless-stopped ninfer-serve` — un
contenedor creado antes del mv sigue leyendo el path viejo. Verificar el mount real con
`docker inspect ninfer-serve --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'`.
Un `docker compose up` sin cambios NO recrea un contenedor creado con `docker create`.

**GATE antes de eliminar un runtime/worktree/imagen que sirve produccion**: el engine puede
colgar de ello via un binary bind-mounted y una imagen de backup, y borrarlo deja el servicio
systemd habilitado apuntando a un binario inexistente. Grep de antemano, en este orden:
`grep -rniE '<runtime>|ninfer-serve' /etc/systemd/system/`, `~/produccion/ia-services-stack/*.sh`
y el `docker-compose`/`compose.yaml`, y `docker inspect <container>` por mounts. Confirmar tambien
que la imagen lleva el binary DENTRO (`docker run --rm <img> bash -c 'ls /build/apps/ninfer-serve'`)
antes de borrar el worktree que antes lo bind-mounteaba; si no, re-encarrilar el contenedor a la
imagen autocontenida (recreate + mounts de `models`/`grafts`) ANTES de la eliminacion, no despues.

**Regla: verificar el CONTEXTO de ejecucion antes de operar docker (no solo el servicio).** El
backend del terminal de Hermes puede rotar a un contenedor-sandbox a mitad de sesion: `whoami` pasa
a `hermeswebui`, `docker`/`sudo` desaparecen del PATH y no hay `/var/run/docker.sock` aunque el
daemon siga vivo en el host (las interfaces docker0/172.x se ven porque el sandbox comparte la red).
`docker: command not found` NO significa daemon caido: probe de una linea al empezar cada bloque de
trabajo docker — `whoami; command -v docker` — y si falta el binario no pierdas turnos buscandolo
por el arbol ni probando SSH por contrasena en este host (solo admite publickey): reintenta en el
siguiente turno y, si el contexto no vuelve, entrega al usuario los comandos exactos en vez de
afirmar operaciones (push/rm) que no pudiste ejecutar.

## Actualizar el motor (Inkling2/Flint/DeepSeek) — script reutilizable, NO cron

El motor desplegado era un binario fijo (`60dc003`, v1.7.2-52, **sin cron** de update); YA REBUILT a v1.7.2-56-gff8e8a8 + **3 parches** (imagen `ninfer-v100:v1.7.2-56-inkling`, desplegada y pusheada a .101:5555). El fuente main soporta **Inkling 2 Mini, Flint, DeepSeek-V4.1-Flash, Edge0** (`src/models/{inkling2,flint,deepseek}` en registry.cpp). Los 3 parches alinean el CLI/config con el runtime (el commit ff8e8a8 no los wired por completo): (1) `qwen3_5/config.cpp` tie_word_embeddings opcional default false; (2)+(3) `product/speculative_options.h` — el `parse_speculative_backend` y el switch de validacion `--spec` aceptan dspark/dspine (antes solo mtp|dflash|dflash2, aunque el runtime manejaba DSpark). INKLING: los artefactos WaveCut (APEX-I y UD-IQ4_XS) NO arrancan aun en el motor parcheado — el componente dspark carece del parametro `dspark/fuse` que `src/models/inkling2/model.cpp:388` exige y de `tie_word_embeddings` (schema de iamwavecut). **Solucion definitiva = convertir con el tools/convert del FORK, receta `inkling2_gguf`**: `--recipe inkling2_gguf --source gguf=Inkling-2-Mini-UD-IQ4_XS.gguf --source vision=mmproj-BF16.gguf --source dspark=dspark-Inkling-2-Mini-Q8_0.gguf --components text,vision,dspark --model <dir HF config/tokenizer> --device cpu` — GGUFs de unsloth/Inkling-2-Mini-GGUF (~17 GB) en `/mnt/data/modelos/ninfer-src/inkling-src/`; eso escribe el componente dspark completo (fuse/joint/hidden_out/layers/*). Para actualizar el motor: **`~/produccion/ia-services-stack/ninfer/ninfer-build.sh`** `[--pull] [--verify] [--deploy]` — compila sm_70 desde el fuente en contenedor aparte `ninfer-build`, aborta si el fuente no registra Inkling2/Flint, y `--deploy` construye la imagen runtime (`Dockerfile.registry`, copia `appbin/`->`/build/apps/`), retaggea (backup viejo) y recrea `ninfer-server`. Fuente vivo = `/mnt/data/modelos/ninfer-build-ff8e8a8` (clone git de JimmyMax, origin configurado). No ejecutar dos ninja a la vez sobre el mismo build-dir. No cron ciego: recompilar a mano cuando se quiera un modelo nuevo, verificar, desplegar.

## Build

Source: `~/workspace/ninfer-v100/src` (fork JimmyMax, sm_70 + qwen4_exp/Flash-Next; bypass docs). Build INSIDE the
long-lived container `ninfer-build` (image nvidia/cuda:12.8.1-devel-ubuntu24.04, src at /src,
models at /models, started with `--device nvidia.com/gpu=all --security-opt seccomp=unconfined`).
Los benchmarks v100 del fork viven en `ninfer-v100/bench/v100/`.

```bash
# Build sm_70+Volta (VERIFICADO 2026-11-25): las defines -DNINFER_SM8X_COMPAT/-DNINFER_TIER_VOLTA
# son OBLIGATORIAS para el tier Volta (sin ellas un build nuevo no registra toda la arquitectura),
# y el CUTLASS offline evita el clon FetchContent con red flaca. Montar un checkout CUTLASS previo
# (build/_deps/cutlass-src, ~235 MB) como /cutlass-src:ro en el contenedor de build.
docker create --name ninfer-build --device nvidia.com/gpu=all --network host --ipc host \
  -v "$SRC":/src -v "$CUT":/cutlass-src:ro nvidia/cuda:12.8.1-devel-ubuntu24.04 sleep infinity
docker exec ninfer-build bash -c 'cmake -S /src -B /src/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc -DCMAKE_CUDA_ARCHITECTURES=70 \
  -DCMAKE_CUDA_FLAGS="-DNINFER_SM8X_COMPAT=1 -DNINFER_TIER_VOLTA=1" \
  -DFETCHCONTENT_SOURCE_DIR_CUTLASS=/cutlass-src'
docker exec ninfer-build bash -c 'cd /src/build && ninja -j12 ninfer-serve'
```
Para el flujo completo (pull + build + verify + deploy + push al registry) usar el script
`~/produccion/ia-services-stack/ninfer/ninfer-build.sh` (ver "Actualizar el motor" arriba). Un build
Un build nuevo desde un fuente posterior a v1.7.2-56 incluye Inkling2/Flint/DeepSeek; verificar en el binario
antes de servir con `strings bin/ninfer-serve | grep -ciE 'inkling2|flintfor'` (0 = no los compila).

**Convencion de nombres de contenedor (preferencia del usuario, 2026-11-28): formato
`<rol>-<repo>-v<version>`, SIN la palabra `test`, y usando la VERSION de release del engine no el hash
de build/commit.** Ej. `ninfer-build-jimmymax-v1.8.0-inkling2`, `ninfer-serve-jimmymax-v1.7.2-56-inkling`,
`ninfer-serve-ashalliants-v0.21.0`. El versionado viene del tag del propio motor (VERSION/dockerfile de
release, p.ej. 1.8.0-inkling2) — no `-<commit-sha>` ni `-test`. Esto distingue el motor que compila del
que sirve y un fork de otro; usarlo al crear CUALQUIER contenedor ninfer nuevo.

## Desplegar un motor recien compilado sin tocar produccion: usar contenedor de test para la prueba de carga

Para probar que un binario nuevo carga un artefacto ANTES de reemplazar el motor de produccion :8090,
lanzar un contenedor efimero `--network host` con el binario montado (`-v <build>/apps:/appbin`) y el
modelo (`-v /mnt/data/modelos/ninfer:/models`), e instalar en la imagen las libs RUNTIME de ninfer
(`libavformat60 libavcodec60 libavutil58 libswscale7 libcurl4 libgomp1`) — ausentes en cuda devel AND
runtime sin apt; el binario muere con `libavformat.so.60 cannot open` sin ellas. `docker commit`
despues de instalar libs, y recrear el contenedor final desde ESA imagen (commit CONGELA el estado apt;
recrear de la base lo pierde). Para el primer cue: el binario imprime help/version rapido
(`--version` -> `ninfer 1.7.2+unknown`) y el arranque real tarda (21.3 GiB ~2 min); esperar engine-ready
en el log, no un health 200 que responde durante la carga.

Binaries land in `build-v100/apps/` (`ninfer`, `ninfer-serve`, `ninfer-perplexity`).

- Recreating the container loses apt packages: on a fresh container install `ffmpeg python3
  libcurl4` (and build deps: build-essential, cmake, ninja) BEFORE any run; the binaries link
  libavformat.so.60 and libcurl.so.4 at runtime.
- `--gpus all` fails on this host (AMD CDI spec missing); always use `--device nvidia.com/gpu=all`.
- When a change requires recreating the container (e.g. adding a port mapping for ninfer-serve),
  `docker commit ninfer-build ninfer-run:latest` first and run THAT image with the new flags -
  committing freezes the apt state into an image, recreating a plain base image throws it away.
- Serving Open WebUI goes through the LiteLLM mesh, not LM Studio: see
  `references/litellm-openwebui.md`.

## Model path convention

CLI takes an absolute path (`/models/qwen3_6_35b_a3b_v2.ninfer` inside the container); a relative
`models/...` silently resolves against the container cwd and fails with `No such file or directory`.

## Artifacts: catalog, swapping, adding models

> Detalle completo en `references/artifacts-catalog-swapping-adding-models.md` (movido 2026-12-18, aligerado).
>
> Catalogo recomendado completo del fork (Ternary Bonsai 2, Inkling 2 Mini, Flash-Next IQ3_S, 27B

## Router mode (varios artefactos bajo un :8090, elegibles desde Hermes)

> Detalle completo en `references/router-mode-varios-artefactos-bajo-un-8090-elegibles-desde-hermes.md` (movido 2026-12-18, aligerado).
>
> Ninfer sirve un catalogo de artefactos en una sola instancia, cada uno configurado ``como si`` fuera

## Conversion in-repo (tools/convert) — gotchas verificados 2026-11-12

> Detalle completo en `references/conversion-in-repo-toolsconvert-gotchas-verificados-2026-11-12.md` (movido 2026-12-18, aligerado).
>
> El converter vive en el runtime vivo `~/workspace/ninfer-v100/tools/convert` (paquete: corre como

## Verify before building anything heavy

Check the artifact's container version against what the build reads BEFORE trusting a downloaded
model. Header magic is 8 bytes at offset 0: `NINFER\x00\x02` = v2, `\x00\x03` = v3.
```bash
xxd -l 8 model.ninfer
```
The Volta fork reads v2 only. HF upstream artifacts get re-published as v3; when a downloaded
file fails with `artifact magic is not NInfer v2`, fetch the v2 artifact from the OLDER HF commit
(`GET /api/models/<org>/<repo>/commits/main` lists history; `.../raw/<commit>/artifact-manifest.json`
confirms `container_version: 2`, then `resolve/<commit>/<file>` to download). Verify sha256
against THAT revision's `SHA256SUMS` and its `artifact-manifest.json` sha (the local
`sha256.txt` copied alongside the download may belong to the newer v3 upload). aria2c with
16 connections pulls 21GB in ~35 min; curl single-stream takes hours.

## 401 `invalid_api_key` en :8090 — triage sin reiniciar

1. **Leer la clave REAL del proceso**, no de docs ni configs: `ss -tlnp` da el pid del
   listener y `tr '\0' '\n' < /proc/<pid>/cmdline` enseña el `--api-key` vivo (la clave del
   stack ha sido `ninfer` tanto en el CMD docker viejo como en la unidad nativa, pero puede
   cambiar entre despliegues). Probar con `curl -H "Authorization: Bearer <***" :8090/v1/models`.
2. **Liveness sin clave**: `:8091/health` (stats-port) y `GET /` (WebUI embebida) responden
   sin API key aunque `/v1/*` la exija — sirven para saber si el motor vive, no para diagnosticar auth.
3. **Separar cliente de servidor con el journal**: cada petición queda como `req#N
   started/done` (`journalctl --user -u ninfer-v100`). Si hay `done` de otros clientes
   mientras tu cliente recibe 401, la clave del servidor es buena y el fallo es del cliente
   o de esa petición concreta — no reiniciar el motor (corta sesiones en vuelo, incluida
   la de diagnóstico).

**Causa raíz y workaround (diagnóstico 2026-12-23, bundle 2026-12-21.1 / ninfer-all 7de0de8):**
el binario tiene la auth rota en dos estados opuestos. Una instancia FRESCA sin modelo
cargado es LENIENTA: acepta cualquier `Bearer <cualquiera>` y solo rechaza la petición sin
cabecera. La producción, tras cargar un modelo, es ESTRICTA-Y-ROTA: rechaza TODAS las
conexiones nuevas incluso con la clave correcta del cmdline (401 `invalid_api_key`, sin
rastro en el journal). El source publicado en el commit que declara BUILD-INFO hace
comparación exacta — el binario no la ejecuta; el bundle está íntegro (SHA256SUMS OK),
así que no es corrupción local. Los clientes de larga vida (gateway de Hermes) sobreviven
porque sus conexiones se autenticaron en la ventana laxa del arranque y quedan cacheadas;
cualquier cliente nuevo (pi, curl, httpx) recibe 401 — reiniciar NO lo arregla (en cuanto
se recarga el modelo, vuelve la estrictez). No hay fix upstream en 2026-12-23.3 (commits
posteriores solo tocan GGUF/muse/mistral). **Workaround desplegado: unidad `ninfer-v100`
sin `--api-key`** → línea `listening ... | auth disabled`; pasa todo cliente (probe pi en
agent/dbg-lfm/zotero verificado 2026-12-23). Si se re-añade la clave, esperar el mismo 401
para clientes nuevos tras la primera carga. Descartado por prueba: valor de la clave,
`--host 0.0.0.0` vs `127.0.0.1`, `--structured-output`, User-Agent, forma de la petición
(tools/stream/max_tokens), CWD, envs (`CUDA_VISIBLE_DEVICES`, `NINFER_LOG_LEVEL`), reuso de
conexión keep-alive, carga fallida de modelo (sigue laxa).

## Motor caido: triage en 4 medidas (antes de tocar flags)

(Si el `:8090` lo sirve la unidad nativa `ninfer-v100`, los pasos 2-4 equivalen a
`systemctl --user status ninfer-v100` y `journalctl --user -u ninfer-v100`; no hay
`docker exec` que consultar.)

Un contenedor `Up` no prueba nada: su CMD es `sleep infinity` y `docker logs` solo devuelve el
banner de CUDA. Medir en este orden y parar en la primera senal roja:

1. `nvidia-smi --query-gpu=memory.used --format=csv,noheader` -> `0 MiB`/`4 MiB` = el motor no esta
   cargado, no hay proceso vivo.
2. `systemctl status ninfer-serve` -> `failed` con `status=143` en ExecStart = el script se mato a
   si mismo (patron de `pgrep` no anclado), no un fallo del artefacto.
3. `docker exec ninfer-serve sh -c 'tail -20 /tmp/serve.log'` — `/tmp` SOBREVIVE a `docker restart`,
   asi que ahi esta el ultimo error real del engine.
4. `docker exec ninfer-serve sh -c 'ls -la /models | grep ninfer; ls -la /grafts'` — `/grafts`
   vacio desactiva cualquier parche/attachment; comprobarlo antes de culpar al artefacto.

Errores de arranque y su causa (el engine muere en <1 s y `:8090` nunca llega a abrir):

| linea del log | causa | accion |
|---|---|---|
| `missing Use text/layers/N/moe/experts/0/gate@...` | artefacto no encaja con el build | reproducir con CLI pelado; si repite, cambiar de artefacto |
| `is a <modelo> n-gram table, not a model; pass it with --ngram-table next to the model` | el fichero es tabla n-gram, no modelo | servir el `.ninfer` del modelo y pasar la tabla con `--ngram-table` |
| `artifact magic is not NInfer v2` | artefacto v3 | bajar el commit v2 |
| `entry length differs from directory` | `.ninfer` TRUNCADO (descarga incompleta) | comparar con `content-length` del resolve y re-bajar; el indice se lee, los pesos no |
| `cudaGetDeviceCount failed: cudaErrorNoDevice` + `Unable to determine the device handle` | **Xid 79: la GPU se cayo del bus** (lspci la sigue viendo) | `journalctl -k \| grep Xid`. Si el enlace está caído (`current_link_width=63`, `current_link_speed=Unknown`, header `0x7f`, `nvidia-smi: No devices found`), `nvidia-smi -r` no puede alcanzarla y sysfs unbind/remove/reset/SBR se quedan en D-state: reinicia el host (power cycle si no vuelve). No se arregla reiniciando el contenedor |
| `Unable to determine the device handle for GPU0 ... 0000:01:00.0: Unknown Error` en nvidia-smi del HOST y TAMBIEN dentro de `docker run --device nvidia.com/gpu=all` | driver NVIDIA colgado, no solo el host | la confirmacion dentro de un contenedor CDI descarta que sea enumeracion del host (nvidia-smi del host degradado a veces es solo la deteccion): si falla en ambos, es la GPU; recovery = reset del modulo o reboot, ambos root |
| `only N bytes are free before loading weights` | VRAM retenida por un engine anterior | kill -9 y esperar a que `--query-compute-apps` quede vacio |

Antes de fiarse de un `.ninfer` local, contrastar tamanos con HF:
`https://huggingface.co/api/models/<org>/<repo>?blobs=true` lista cada fichero con su tamano real.
Un `.conversion.json` de GB donde upstream tiene ~10 MB, o un `.ninfer` cuya talla no cuadra, es una
**descarga rota**: borrar fichero y `.aria2` y rebajar. Si `ninfer-serve.sh` o la unit cambian de
`mtime` mientras diagnosticas, hay otra sesion/agente trabajando en lo mismo: no reescribir el
default ni lanzar una segunda descarga — reportar el estado medido y coordinar.

## Validar un artefacto nuevo sin tocar produccion (bench/load-test)

El engine produccion (`ninfer-serve` en :8090) y un artefacto nuevo compiten por la MISMA VRAM de
32 GiB. `cudaMalloc failed: cudaErrorMemoryAllocation: out of memory` al cargar el nuevo = no es
que el .ninfer este mal: es que la V100 la tiene el motor residente (el 35B va a 20,2 GiB + KV).
Para validar/bench un artefacto distinto: parar produccion primero (`pkill -f '^/build/apps/ninfer-serve'`
dentro del contenedor), esperar a que `--query-compute-apps` quede solo con lo del host (ComfyUI
puede tener 7 GiB residentes y no es tuyo — no matarlo), medir, y restaurar produccion AL FINAL vía
`ninfer-serve.sh`.

**No lanzar bench con un heredoc dentro de `docker exec ... sh -c '<<EOF'`**: las comillas anidadas
se comen las variables del script (el nombre del modelo sale vacio y el CLI arranca contra `/models/`
vacio -> summary sin modelo o fallo silencioso). Escribir el script en el HOST con write_file y
`docker cp` al contenedor, luego `docker exec -d ninfer-serve sh -c 'nohup /bin/sh /tmp/run.sh &'`;
leer el log con `docker exec ninfer-serve cat /tmp/out.log`. Verificar el artefacto por sha256 en
cada pata del sweep (`sha256sum /models/$M | cut -c1-12`) para no anotar numeros del modelo
equivocado.

`run_serve_corpus.py` (el bench canonico del repo) exige `ninfer-serve` EN el host, pero el binario
solo vive en el contenedor (build-linux/apps no existe): para eld CLI basta el binario dentro del
contenedor (`/build/apps/ninfer`).

## Run / verify

```bash
./build-v100/apps/ninfer /models/X.ninfer --prompt 'Responde solo: OK' \
  --max-context 4096 --max-new 32 --greedy
```

`ninfer-serve` también recibe el artefacto como argumento POSICIONAL (`ninfer-serve <model.ninfer> [flags]`): no existe `--model` y con él el binario solo imprime el help y sale sin cargar nada.
Readiness signals: engine startup logs to stderr; with `--greedy` the first run proves the build.
Check GPU is free before starting (`nvidia-smi --query-compute-apps`) - other engines
(strata, now retired; llama-swap) compete for the same V100.

First test-start of big artifacts: load is slow (22GB+ from SATA), so run in background and poll.

**NO lanzar ninfer-serve con `terminal(background=true)`**: Hermes lo mete en un scope de systemd con
`MemoryMax` (~4 GiB) y el OOM killer lo mata al cargar (~22-26 GiB de pesos) — el sintoma es `-9` y
`.../hermes-worker-proc_*.scope: Failed with result 'oom-kill'`, no un fallo del motor. Para un test
suelto, `systemd-run --user --unit=ninfer-test --collect --working-directory=<dir> <bin> <args>`:
nace en unidad de usuario con `MemoryMax=infinity`, se sondea con `systemctl --user is-active` y se
baja con `systemctl --user stop`; reusar el nombre exige `reset-failed` antes. Elegir un puerto
realmente libre antes (aqui `:8092` lo ocupa el contenedor `searxng-mcp`: bind falla con `cannot bind`).

## Serving (production)

> Detalle completo en `references/serving-production.md` (movido 2026-12-18, aligerado).
>
> `ninfer-serve` binds 127.0.0.1 by default: ALWAYS pass `--host 0.0.0.0` or port-mapped docker

## Open WebUI: "no encuentra el modelo" = motor caido, no config de OWUI

Open WebUI apunta directo a `http://host.docker.internal:8090/v1` (prefijo `mesh` -> el modelo
se llama `mesh.ninfer`). Antes de tocar la config de OWUI comprobar desde dentro del contenedor:
`docker exec open-webui python -c "import httpx;print(httpx.get('http://host.docker.internal:8090/v1/models',timeout=8).text)"`.
Si eso falla, el problema es el motor (contenedor parado, reboot, OOM); si responde, mirar OWUI.
Verificacion con auth real, sin tocar la UI: forjar JWT admin con `WEBUI_SECRET_KEY` y el uuid de
`select id from user where role='admin'` dentro de `webui.db`, y `GET /api/models` +
`POST /openai/chat/completions` (el proxy de OWUI usa la ruta `/openai/...`, no `/v1/...`).
`docker exec` sin `-i` NO lee stdin: copiar el script con `docker cp` en vez de heredoc.

## Mesh integration

Sin gateway en la actualidad: cada cliente (Hermes, pi, Open Interpreter) apunta directo a
`http://127.0.0.1:8090/v1` con model id `ninfer`; el contrato vigente esta en
`ia-services-stack/MESH.md`. La etapa de malla (alias de LiteLLM, router, fallbacks, prefijo
`mesh.`) y el paso a paso para volver a publicar el motor en Open WebUI estan en
`references/litellm-openwebui.md`.

## Benchmarks (V100, measured 2026-11-09)

> Detalle completo en `references/benchmarks-v100-measured-2026-11-09.md` (movido 2026-12-18, aligerado).
>
> qwen3_6_35b_a3b v2 CLI greedy: load ~75 s (SATA, ~380 MiB/s); prefill 284 tok/s (short prompt);

## Cargar/descargar modelos desde Hermes: ninfer-mgr.sh

La superficie canonica para que Hermes (o el usuario) cargue/descargue es
`~/produccion/ia-services-stack/ninfer-mgr.sh` — un wrapper fino sobre
`ninfer-serve.sh` (ahi vive toda la logica de flags/familia y el kill anclado).
No requiere sudo: todo via docker exec al contenedor ninfer-serve.

- **Si el wrapper falla con `python3: can't open file '/home/arkantu/produccion/ia-services-stack/ninfer/ninfer-mgr.py'`**
  (ruta sin `ia/`), ejecutar el script directamente:
  `python3 /home/arkantu/produccion/ia/ia-services-stack/ninfer/ninfer-mgr.py status|unload|...`.
  `unload`/`load` funcionan así contra el router nativo (vacian/cargan VRAM).

```bash
./ninfer-mgr.sh list                    # artefactos servibles + cual esta cargado (=>)
./ninfer-mgr.sh status                  # GPU, PID, modelo cargado, salud :8090
./ninfer-mgr.sh load <modelo|alias> [ctx] [conc] [draft]   # swap (verifica :8090 y VRAM)
./ninfer-mgr.sh unload                  # detiene el motor, libera la VRAM
./ninfer-mgr.sh restart                 # relanza el modelo actual
./ninfer-mgr.sh ps                      # compute apps de la V100
```

- Alias: `gemma` (default prod), `qwen35`/`nvfp4` (Qwen3.6-35B-A3B-NVFP4-v3),
  `qwen35-v3`; o un nombre de fichero. El n-gram-table se lista con tag y `load`
  lo rechaza a proposito (no es modelo).
- **Estado del modelo cargado**: el fichero `~/.ninfer-current` (escrito en `load`
  y borrado en `unload`) es la fuente autoritativa. Si no existe (motor lanzado a
  mano), `current_model()` lo infiere comparando el campo `size` de `/v1/models`
  con el `stat -c%s` de cada artefacto con tolerancia de 50 MB — el engine
  reporta ~20-30 MB menos que el fichero en disco (deduplica secciones), asi que
  NO usar el tamano del log `loading weights` (la ultima linea es de progreso y
  no cosecha) ni comparacion exacta de bytes.
- `load`/`unload` delegan en `ninfer-serve.sh`, que ya maneja TERM/KILL anclado
  (`^/build/apps/ninfer-serve`), espera a que la VRAM se libere y aplica los
  flags/familia. Verificacion post-carga: poll de `:8090` hasta 60 s y chequeo de
  compute app >1 GiB tras `unload`.
- NUNCA unload mientras Open WebUI genera si se puede evitar: detener el motor
  corta las peticiones en curso y recargar 14.8 GiB cuesta ~35-50 s de ventana
  caida en :8090. Es una operacion disruptiva; si la pide el usuario, avisar del
  corte. El `size` del estado es el ORIGINAL en disco, no el que reporta la API.

## OpenVINO (OVMS :8006, iGPU Arc): ovms-mgr.sh

El equivalente de ovms-model para Hermes es `~/produccion/ia-services-stack/ovms-mgr.sh`.
Mismos verbos que ninfer-mgr (list/status/load/unload/on/reload). El trabajo peligroso
lo delega en tu `~/.local/bin/ovms-model` probado; el wrapper solo anade resolucion
de alias a id EXACTO y guarda de directorio.

```bash
./ovms-mgr.sh list                     # LLM en disco + cargado (=>) + master-sin-dir + embeds
./ovms-mgr.sh status                   # /v1/models + estados /v1/config
./ovms-mgr.sh load <modelo|alias>      # ovms-model only <id>  (embeds + un solo LLM)
./ovms-mgr.sh on / off                 # Qwen3+LFM2 (riesgo hang) / default Qwen3+embeds
./ovms-mgr.sh reload
```

- **OVMS manda varios modelos a la vez** (config), NO un slot como ninfer. Los
  embeddings (nomic + qwen3-embedding) SIEMPRE estan activos; `unload` en OVMS = `off`
  (vuelve a Qwen3+emb; no hay estado sin LLM por diseno).
- Alias: `qwen3`/`qwen30` => Qwen3-30B-A3B-Instruct-2507-int4-ov (id EXACTO y con
  mayusculas, OVMS da 404 si no cuadra).
- **Regla de oro**: solo un LLM grande por vez — dos agotan el GTT compartido y
  huelen el driver xe (CL_OUT_OF_RESOURCES -> freeze). ovms-model ya descarga los
  grandes antes de cambiar.
- **Fuente de verdad de servibles = directorios en /home/arkantu/modelos/.openvino-ir/**,
  NO el master config.all-models.json (lista LFM2-24B, gpt-oss-20b, LFM2.5-350M,
  8B-A1B que NO tienen dir -> load/on los rechazan antes de tocar el config; si no,
  el modelo iria a END y el reload fallaria).
- live apply (load/on/off/reload) relanza el modelo y deja :8006 un rato caido;
  no ejecutarlo mientras la mesh/Open WebUI este generando si se puede esperar.
- **OVMS puede quedar caido tras un exit limpio aunque lleve `restart: unless-stopped`**: es el
  `unless-*` (no `always`), asi que un `docker compose stop`/exit manual deja el contenedor parado y
  NADA lo re-anima al siguiente boot (no hay healthcheck timer ni `up -d` automatico). Tras un reinicio
  del host o una caida, verificar `docker ps` de verdad y subirlo con
  `docker compose up -d ia-gpu-intel-openvino`; no asumir que el restart policy lo levanta tras un
  exit(0).
- **Para servir solo vision (no LLM, no embeddings) en el Arc, no reutilices el config con LLM**: el
  `config.json` de `.openvino-ir/` es lo que OVMS lee al arrancar; una config solo-vision declara un
  clasificador/detector ONNX con `target_device: GPU` y ~280 MB de RSS, dejando toda la RAM al V100.
  Al bajar modelos de vision desde HF: download.01.org (Intel OMZ) puede estar caido mientras HF
  responde — un clasificador ONNX de `onnx-community/...` se descarga y sirve directo, sin omz ni
  conversion. Los consumidores de embeddings deben apuntar al endpoint NPU `:8012` (qwen3-emb), no a
  los embeddings en OVMS/GPU, para no competir con ninfer por la RAM

## Hermes Agent sobre ninfer-volta (contexto largo)

- En `~/.hermes/config.yaml` y `~/.hermes/profiles/localai/config.yaml`, alinear la ventana con el
  motor: `model.aliases.qwen4.context_length`, `model.aliases.auto.context_length`,
  `model.context_length` (localai) y `model_overrides.custom.qwen4-35b-a3b.context_window` a 800000
  con `hermes config set` (si no, Hermes compacta a 262k/65k y no usa la ventana del motor).
- Motor: `--prefix-reuse --checkpoint-interval 4096` da ~99,8 % de cache de prefijo entre turnos de
  agente (TTFT 44 ms vs 2,2 s con 10k tokens); `--no-thinking` mantiene directos los tool calls.
- Auto router `:18092` (`neuralsplice/auto_router.py`): peticiones `auto` con `tools` o >16k tokens
  SIEMPRE a V100 (calidad 35B, contexto 800k); solo las ligeras sin tools (pt≤2048, mt≤512) alternan
  RX480 ↔ Arc (triviales pt≤64/mt≤32 → LFM). Mantener `ENGINES[v100].ctx` sincronizado con
  `--max-context` (800000).

## Servir a un perfil de Hermes (menu /model, alias, minimo de 64k)

> Detalle completo en `references/servir-a-un-perfil-de-hermes-menu-model-alias-minimo-de-64k.md` (movido 2026-12-18, aligerado).
>
> *Cada perfil es UN config.yaml propio**: el desplegable del perfil `default` lee

## menu /model y alias (minimo de 64k) — config de un provider

Una entrada en el menu de modelos de un perfil (`hermes -p <perfil> model`, o el lanzador
`~/.local/bin/<perfil>` que solo hace `exec hermes -p <perfil>`) necesita DOS cosas en
`~/.hermes/profiles/<perfil>/config.yaml`: un provider con endpoint y un alias que lo use. El alias
solo, con `provider: custom`, no aparece en el selector.

```yaml
providers:
  ninfer:
    api: http://127.0.0.1:8090/v1
    models: [qwen3.8-35b-a3b, qwen3.6-35b-a3b-v3, gemma-4]   # ids del router
    discover_models: true
model:
  aliases:
    ninfer:
      provider: ninfer
      base_url: http://127.0.0.1:8090/v1
      model: ninfer
      context_length: 65536
```

- **Hermes exige >= 64.000 tokens de ventana** (`agent_init._enforce_minimum_context` aborta con
  `Model X has a context window of 32,768 tokens, which is below the minimum 64,000`). Sirve el motor
  con `--max-context 65536` (Gemma 4 26B-A4B con 64k son ~23 GiB, cabe) y declara el mismo numero en
  `context_length`; un alias con 32768 solo produce un error al primer turno.
- Verificar el alias con un one-shot, no leyendo la config:
  `hermes -p <perfil> -m ninfer -z 'Responde solo: OK'`. Falla rapido y con traza en `hermes -p <perfil> logs`.
- **Para editar la config de Hermes no sirven `write_file`/`patch` sobre `~/.hermes/config.yaml`
  (el host los rechaza por config sensible)**: usar el CLI. `hermes config set
  'model.aliases.<alias>' '{"provider":"ninfer-v100","base_url":"http://127.0.0.1:8090/v1","model":"<id>","context_length":65536,"api_key":"ninfer"}'`
  y `hermes config set providers.<p>.models '["a","b","nuevo"]'` (lista completa, JSON) —
  acepta objetos/listas JSON en una sola línea y conserva comentarios; comprobar con `hermes config
  get <ruta>`.
- Si aun así se editara el YAML a mano, reescribirlo completo (`yaml.safe_load` + `safe_dump`) es
  seguro pero borra comentarios y normaliza comillas; hacer copia a scratch y comprobar despues que
  solo cambian `model`/`providers` (`yaml.safe_load` de ambos y diff por clave).
- **Un modelo de servidor menor de 64k no se puede desplegar en el menu aunque corra con menos**:
  el alias debe declarar `context_length: 65536` y la unidad `--max-context 65536` si quieres que
  Hermes lo use (p.ej. Mistral 5 Nano: en bench rinde algo más con 32768, pero para Hermes va a 65536).

## Host destino / arquitectura: mover la V100 a otra placa (aarch64, PCIe x1)

> Detalle completo en `references/host-destino-arquitectura-mover-la-v100-a-otra-placa-aarch64-pcie-x1.md` (movido 2026-12-18, aligerado).
>
> Antes de portar el runtime a otro host, separa lo que depende del host de lo que depende de la GPU:

## Motor para Inkling en la V100 (2026-11-28)

- **Para servir Inkling-2-Mini en la V100 hay que usar el fork ashalliants/ninfer-3090** (release binario prebuilt `ninfer-v100-linux-x64-0.21.0-rtx3090.tar.gz`, ~343MB; SHA en SHA256SUMS-v0.21.0-linux-v100.txt). jimmymax (1.7.2 y 1.8.0) NO carga ningún artefacto Inkling (`missing logical parameter dspark/fuse` en el APEX-v3, `missing architectures` en el q8 de Warlaxz).
- Falta instalár el flag de arranque que pide Inkling: `--device-state-slots` (o deja que el serve lo autoasigne; forzarlo a 1 hace que falle). Sirve desde GGUF Unsloth `inkling2-mini-q8.ninfer` (WarlaxZ, 23.9GB): carga 21.3 GiB en ~22s, decode ~73 tok/s, tool-calling nativo.
- **Bench apples-to-apples qwen3.8-27b (mismo artefacto, sin spéculation): ashalliants 35.2 tok/s decode, jimmymax 14.9** → ashalliants ~2.4× más rápido en la V100. Prefill 20.1 vs 11.0 tok/s, latencia 0.35 vs 0.83s.
- **Repo de benchmarks de la V100**: GitHub publico `xukrutdonut/v100-benchmarks`, clon en
  `~/v100-benchmarks` (rama main). Al terminar un bench nuevo: crear carpeta temática
  (`<modelo>-<comparativa>/`) con `README.md` (hardware, artefactos+sha256, tabla y conclusiones),
  `resultados.md`, `data/*.jsonl` crudo y los scripts usados; añadir una entrada en la lista "Cómo elegir
  una carpeta" del `README.md` raíz; `git add -A && git commit && git push` sin pedir confirmación
  (preferencia del usuario: auto-push). No usar `/tmp/1cat-bench` (efímero) ni
  `v100-benchmarks-rustingstrata` para trabajo de NInfer.

## Publicar el bench (repo v100-benchmarks)

- `~/v100-benchmarks` = `xukrutdonut/v100-benchmarks`; carpetas temáticas por motor/comparativa. Para
  el bench de dos artefactos NInfer nuevos, la orquestación que funcionó: script Python en
  `systemd-run --user --unit=ninfer-bench-orchestrator --collect` (sobrevive al turno), que para
  `ninfer-v100`, lanza cada brazo con `systemd-run --user --unit=ninfer-bench-run --collect
  --working-directory=<dir> --setenv=CUDA_VISIBLE_DEVICES=0 <engine>/ninfer-serve ... --api-key ninfer`,
  espera `/v1/models`, mide por streaming y al final restaura `ninfer-v100`. Mismo protocolo que
  `scripts/bench_clean_prefill.py` (prefijo único, cache 0, 1 petición). Los archivos semilla de los
  modelos se copian del dir de modelos a la carpeta del repo (`~/modelos-local/ninfer/bench-*.{md,jsonl}`).

## Mistral 5 / NemoChonk en NInfer-all

> Repos WaveCut `*-MXFP4-NInfer-all` (Nano 95B-A7B 61 GB, Flash 422B-A24B 253 GB), reqs de RAM y
> tamaños, focus del bench V100 (Nano 40-47 tok/s decode, Muse 14-15, vs Qwen4 98-100) y expectativas
> del autor: `references/mistral5-nemochonk-ninfer-all.md`. Requieren NInfer-all ≥ 2026-12-18.7; para
> este bench, la publicación vive en `xukrutdonut/v100-benchmarks` → `mistral5-nano-muse/`
> (ver "Publicar el bench").
>
> Nano en Hermes: arrancar el servidor con `--structured-output` (tools estrictos y response_format;
> sin él llegan `[TOOL_CALLS]` con JSON mal formado como texto y los títulos dan HTTP 400), enrutar
> `auxiliary.title_generation`/`compression` fuera del motor V100 (si no, queman 14 hilos de CPU) y
> recordar que `expert-residency host` en PCIe x4 pinta ~14 hilos al 90-100 % y 45-60 tok/s.

## Loop adapter de Qwen4 (Looped-Qwen4 v2.2) — solo NInfer-all

El adapter de recurrencia pura de Qwen4-35B-A3B (`sliderforthewin/Looped-Qwen4-35B-A3B` v2.2, 24,4 MB;
overlay `WaveCut/Looped-Qwen4-35B-A3B-Adapter-NInfer-all` en `.ninfer` v3/v4) necesita un motor con
`--loop-adapter` / `--loop-passes`: NInfer-all ≥ 2026-12-17.1 **o** `mizuno1982/ninfer-volta` (fork
Volta-only de NInfer-all, releases `vX.Y.Z`, imagen `ghcr.io/mizuno1982/ninfer-volta:<tag>`; trae
`docs/looped-qwen4.md`, `configs/looped-*.ini` e `include/ninfer/ops/loop.h`). El fork de producción
`drcain1/ninfer-volta` NO lo tiene en ninguna rama (sigue a Neroued/ninfer) y su artefacto VoltaQpn
no carga en NInfer-all → para probarlo hace falta un artefacto WaveCut NInfer-all aparte. El port a `drcain1/ninfer-volta` vive en `xukrutdonut/ninfer-volta` rama `feat/loop-adapter` (clone en
`~/modelos-local/nv-fork`): Ops + reader overlay + flags `--loop-adapter`/`--loop-passes` ya están;
engranche al execution path HECHO (advance_layers con prefix/core/suffix, hooks loop_enter/loop_mixer/
loop_exit en TextRun, WorkspaceArena alias, copy_bytes). Build sm_70 nativo con CUDA 12.4 (el host no
tiene 12.8+): requiere guards — `cudaMemcpyBatchAsync`/`cudaStreamGetDevice` (12.8+) bajo
`#if CUDART_VERSION >= 12080` con fallback secuencial/assume-current; `cuda_fp4.h` bajo
`__CUDACC_VER_MAJOR__ >= 12 && __CUDACC_VER_MINOR__ >= 8` con struct `__nv_fp4x2_e2m1` manual
(operadores `__device__`, `__nv_cvt_float2_to_fp4x2` devuelve `std::uint8_t`, 3 args); lambdas C++20
con template params fallan en nvcc 12.4 → dispatch con `std::integral_constant`; símbolos de
`ninfer::ops::common` (kWarpSize, warp_sum, sigmoid, softplus) necesitan `using` en kernels de
`ninfer::ops`; `Tensor` exige `Device::cuda(0)` como 2º arg; falta `current_device_pascal()` →
definir con `cudaDeviceGetAttribute`. Deps: libhwloc-dev liburing-dev libavformat-dev libavcodec-dev
libavutil-dev libswscale-dev libcurl4-openssl-dev. `NinferPlatform.cmake` rechaza arch no-listado
(rtx5090 exige 120a, da '70') → relajar validación. El fork compila completo (100 %) con `make -j1`;
pendiente de prueba: adapter WaveCut v2.2 (reconstruir con `--components text`) y comparación contra
qwen4-35b-a3b.

**Build del fork (nv-fork, CUDA 12.4 nativo en Khazad-dum):**

- **nvcc segfaultea bajo paralelismo** (`-j$(nproc)` y `-j4` dan Error 139, "TBAA access tag" de
  LLVM) en shapes de proyección q8; `-j1` los pasa todos. Usar `-j1` para este fork.
- **nvcc 12.4 no admite declaraciones template dentro del cuerpo de una función** (ni lambdas con
  parámetros template ni structs locales con member function template: "a template declaration is not
  allowed here" / "type name is not allowed"). El patrón que compila: mover el launcher a nivel de
  namespace (fuera de la función, en el anonymous namespace si es interno) como struct template con
  `template <class Geometry> void operator()()`, y despachar con un switch que instancie el struct con
  argumentos de plantilla explícitos (`Launcher<Storage, Ragged>{args}()` por case). Los lambdas
  `[&]<class T>` del código upstream hay que sustituirlos uno a uno; el build para en el primer error,
  así que cada arreglo exige relanzar `make -j1` completo.
- **Helpers que despachan con `launch.template operator()<N>()`** (p.ej. `with_column_tile` en
  `grouped_swiglu.cu`): cambiar la firma para que pase `std::integral_constant<int, N>{}` como
  argumento en vez de llamar `.template operator()<N>()`, y actualizar todos los lambdas que lo usan
  de `[&]<int N>` a `[&](auto N_c) { constexpr int N = decltype(N_c)::value; ... }`. El helper
  queda `switch (columns) { case 32: launch(std::integral_constant<int, 32>{}); break; ... }`.
- **Símbolos FP4 de `ninfer::ops::common`** (`__NV_E2M1`, `__nv_cvt_float2_to_fp4x2`) los usan los
  kernels de `qsa` sin importar: añadir `using common::__NV_E2M1; using common::__nv_cvt_float2_to_fp4x2;`
  en el namespace qsa (cache.cuh).
- **El build puede detenerse en silencio** (make muere sin error visible, log congelado en un
  archivo). Verificar con `pgrep -f "make -j1"`; si no está, relanzar `make -j1 2>&1 | tee build.log`.
- **Engranche del execution path (`src/models/qwen4/execution/text.cpp`)**: los ops del loop reciben
  `const Tensor&`, NO WeightId — convertir cada peso con
  `parameter_tensor(parameters_.model.weight(id))`; para los gates construir `ops::LoopGateRow` con sus
  tres Tensors (base/pass/remaining) y cualificar el tipo siempre como `ops::LoopGateRow` (sin prefijo no
  es un tipo). Pasar el arena `execution_.workspace`, no el `scope` de `workspace.scope()`: un
  `MemoryArena::Scope` no convierte a `WorkspaceArena&` y el error aparece en el último argumento.
- **El artefacto del adapter debe reconstruirse con `--components text`** (tools/convert): un adapter sin
  componente text hace que el motor aborte al cargar con `components must contain text`, no es un fallo del
  binario ni del overlay.
- **El config del artefacto va EMBEBIDO en la cabecera del `.ninfer`** (JSON tras el magic `NINFER`), no en
  el sidecar `.conversion.json`: editar el sidecar NO cambia lo que lee el motor. Un artefacto viejo sin la
  clave `hidden_act` aborta al arrancar con `key 'hidden_act' not found` (Qwen4 la espera `silu`, ver
  `src/models/qwen4/config.cpp`); la única vía es reconstruir el artefacto, no parchear el JSON externo.
- **tools/convert pide FUENTES safetensors, no el `.ninfer`**: pasarle un artefacto convertido como `--model`
  falla intentando parsear su índice como JSON (UnicodeDecodeError). Para reconstruir el adapter hacen falta
  los pesos originales — en HF: `Qwen/Qwen4-35B-A3B` (descargar con `huggingface-cli download <repo>
  --local-dir <dir>` y pasar ese dir).
- **Feedback periódico durante builds largos**: el usuario pide actualización de progreso cada
  pocos minutos (`tail -1 build.log` + `pgrep`). No dejar el build corriendo sin reportar.
- Deps: libhwloc-dev liburing-dev libavformat-dev libavcodec-dev libavutil-dev libswscale-dev
  libcurl4-openssl-dev. `NinferPlatform.cmake` rechaza arch no-listado (rtx5090 exige 120a, da
  '70') → relajar validación.
Detalle (hashes, flags, comportamiento medido por el autor, receta de prueba en :8093, estructura del adapter,
checklist del port y pitfalls del engranche) en `references/qwen4-ninfer-all.md`.

## ¿Sirve un modelo nuevo en la V100? Evaluación en dos niveles

Antes de recomendar sustituir el modelo de :8090, comprobar en este orden:

1. **Arquitecturas registradas en el motor desplegado** — no fiarse del catálogo ni de la memoria:
   `strings <build>/src/models/libninfer_model_loading.a | grep -E 'ForCausalLM|^[A-Z][a-z]+[0-9]'`
   (o `grep -ciE '<familia>'` sobre el binario). En ninfer-volta solo hay Qwen3_5, Qwen4, Inkling2,
   Glm5Next y DFlash: cualquier familia fuera de esa lista (nemotron_h/Mamba, etc.) NO carga, por
   buena que sea la compatibilidad de hardware.
2. **Hardware**: la V100 es sm_70, 32 GiB, sin bf16 nativo. Un modelo de ~30B en Q4 (~18-19 GiB) cabe
   con contexto amplio. Para arquitecturas no cubiertas por ninfer, la vía es llama.cpp en paralelo
   (convive con ninfer, no lo sustituye): `nemotron_h` está mergeado en main; ik_llama.cpp añade
   `nemotron_h_moe` con kernels CUDA Mamba-2; para Volta existe build sm_70 + CUDA 12.9 (CUDA 13 ya
   descartó Volta). Ojo con las restricciones de los kernels Mamba-2 (d_state 96/128/256,
   d_head %16==0, d_conv 3/4/5/9/15, d_inner %128==0) y con que el path Mamba-2 es 1 secuencia por
   contexto (`-np 1`, sin batches concurrentes) y sin MTP/DFlash: para un router con varias peticiones
   concurrentes se pierde aceleración especulativa.

## Comparing other engines

To build or run another engine on the V100 against ninfer (xInfer/vllm.rs, 1Cat-vLLM/1Cat-LLM,
etc.), see `references/alt-engines-v100.md`. It covers the name disambiguation, the sm_70 Docker build
flags, the xInfer run command + API, three benchmark-reading pitfalls (thermal throttling, server-log
measurements, max_num_seqs=1 queue), the fair comparison protocol, and the 1Cat-vLLM deploy/buil/devl
Fort del port Volta propio (`drcain1/ninfer-volta`, sin releases, compilar con preset `v100-release`):
`references/ninfer-volta-v100.md`.

> Para usar un mismo GGUF repartido entre las 3 GPUs del host (V100 CUDA + RX480 Vulkan + Arc iGPU Vulkan)
> con llama.cpp multi-backend, y por qué solo sirve para capacidad y no para velocidad:
> `references/llama-cpp-multibackend-heterogeneous.md`.

## Fork ashalliants/ninfer-3090 vs jimmymax/ninfer-v100 en la V100 (2026-11-28) — CLAVE

Dos forks del mismo motor ninfer sirven la V100 (sm_70); NO son intercambiables. Diferencias determinantes:

- **jimmymax/ninfer-v100** (motor histórico del homelab, build 1.7.2-56 / 1.8.0): carga los artefactos
  `-ninfer-v3` (convertidos con SU `tools/convert`). **NO carga ningún artefacto Inkling** disponible en
  HF (falla `missing logical parameter dspark/fuse` con APEX-v3, `missing architectures` con q8-Warlaxz).
- **ashalliants/ninfer-3090** (release `ninfer-v100-linux-x64-0.21.0-rtx3090.tar.gz`, 343 MB): carga los
  `.ninfer` **sin** sufijo (p.ej. `qwen3_8_27b.ninfer`) y **SÍ sirve Inkling-2-Mini** (q8-Warlaxz, 21.3 GiB →
  22.5s, tool-calling nativo, ~73 tok/s). Es el ÚNICO de los dos que sirve Inkling en la V100.
- **Bench apples-to-apples qwen3.8-27b (mismo artefacto/mismo modelo, sin spéculation, API real):**
  ashalliants **35.2** vs jimmymax **14.9** tok/s decode, y 2.4× en latencia y prefill → ashalliants
  netamente más rápido en sm_70 para el mismo modelo.

Reglas operativas:
- Para servir **qwen/gemma/--ninfer-v3**: sirve jimmymax (motor produccion :8090). Para **Inkling** o
  máxima velocidad qwen: con ashalliants.
- jimmymax sirve Inkling solo si el `.ninfer` se convierte con su `tools/convert` recipe `inkling2_gguf`
  (desde GGUF de Unsloth UD-IQ4_XS o IsValorum APEX + dspark-Q8 + mmproj-Q8). Verificado 2026-11-28.
- Contenedor de prueba: imagen base `nvidia/cuda:12.8.1-devel`, `--device nvidia.com/gpu=all --network host`,
  hay que `apt-get install libavformat60 libavcodec60 libavutil58 libswscale7 libcurl4` (las libs ffmpeg/curl
  no vienen en devel). Los flags `--device-state-slots N` (CLI) hacen falta en Inkling; en serve no forzar
  slots ('device_state_slots/host_capacity_bytes' = pasar ese flag, no 0).

## Expert RAM offload (`expert-residency host`) — medido 2026-11-15 en la V100
- El fork de produccion (build 1.7.2) lo soporta para AMBOS modelos (qwen3_5 y gemma4); en ini: `expert-residency = host` en `[*]`.

## Flash-Next en RAM ajustada (2026-11-26) — clave: liberar el swap tmpfs
El Flash-Next Q2_0 (125B MoE) a 2-4 tok/s con `expert-residency = disk` era inutilizable (miss de expertos a disco). EL BOLLO DE RAM eran las COPIAS TMPFS del swap en `/dev/shm` (qwen 22.4 + gemma 15.8 = ~36 GB RAM fija): los slots apuntaban a `model = /dev/shm/qwen.ninfer` (entrypoint las copia de /models). Solucion: apuntar los slots a `/models/*.ninfer` (NVMe, swap mas lento ~40s vs 10s) y borrar las copias `/dev/shm` (root: `docker exec ninfer-serve rm /dev/shm/qwen.ninfer /dev/shm/gemma.ninfer`; arkantu no puede, sticky tmpfs + owner root) -> RAM libre 13→~50 GB. Con `expert-residency = host` (34 GB pin) el Flash-Next Q2_0 decodifica ~20-33 tok/s y prefill 336 (aun lejos del 69 del repo, falta hit-rate de cache de expertos). Flash-Next NO cabe en host sin liberar ese tmpfs.
- **Requisitos no obvios**: (1) contenedor con `--ulimit memlock=-1` (el viejo traia 8 MiB — recrear con mismos binds + `--device nvidia.com/gpu=all --network host --ipc host`); (2) **`no-cuda-graph = true` OBLIGATORIO**: con graphs el warmup de gemma cuelga muerto y la primera gen larga de qwen aborta con `expert_delivery.cu:930 cudaGetLastError() cudaErrorInvalidValue`; (3) `kv-capacity` EXPLICITO por modelo (auto se traga toda la VRAM y no deja sitio para el segundo motor).
- Coexistencia medida: qwen (3.2 GiB pesos + KV 200k + cache expertos 4 GiB) + gemma (2.8 + KV 65k + cache 4) = 21.5 GiB VRAM usados, ~10.9 libres; RAM pinned ~31 GiB de 36 disponibles (justisimo, vigilar).
- **Bench host-experts (cache caliente, sin graphs)**: qwen3.8-35b-a3b decode 23.3 gen / 12.7 largo (vs 125/151 device = **5-10x caida**); gemma-4 decode 53.1 gen / 23.7 largo (vs 192-228 device = **~4x**). Prefill gemma aguanta (412 vs 1644); qwen colapsa en prompts cortos (21 tok/s).
- Veredicto: no apto para produccion interactiva; emergencia para liberar VRAM (p.ej. ComfyUI) tolerando 20-50 tok/s. Revertir: `./ninfer-router.sh` (ini produccion, models-max 1, graphs on).

## Free disk before downloads

Check `df -h` first: two .ninfer copies of one model are ~45GB (y la conversion v2->v3 necesita
otro tanto). `aria2c -c -x8 -s8` supera a curl con diferencia; curl mono-conexion a
`huggingface.co` baja ~2 MB/s, asi que un 20 GB por curl son horas.

- **`-x16` rompe el DNS de este host**: las 16 resoluciones concurrentes a `us.aws.cdn.hf.co`
  caducan y aria2 muere con `Name resolution ... failed: Timeout while contacting DNS servers` sin
  escribir un byte. Usar `-x8 -s8 --async-dns=false --max-tries=50 --retry-wait=10`.
- **Una descarga a la vez**: dos `aria2c` sobre ficheros dispersos del mismo dir se pisan los
  `.aria2` y dejan ficheros dispersos a medias. `killall aria2c`, `rm -f *.ninfer.aria2` y relanzar
  de uno en uno; `-c` reanuda desde el `.aria2` que quede.
- **Multi-fichero = `aria2c -i urls.txt` (un URL por linea), NO la expansion posicional
  `"${array[@]}"`**: en un subshell en background la expansion posicional bajo un comando compuesto
  (`&&` con `mapfile`) encerero entrego SOLO el primer URL (log "Downloading 1 item(s)") aunque el
  array tuviera 28 elementos; la vía `-i` descarga todos y deriva cada nombre de su ultimo segmento
  de path. Idem `hf download --include --local-dir` puede salir `exit 0` habiendo materializado UN
  fichero (el resto quedo en cache sin commit al `--local-dir`): **verificar SIEMPRE que los
  ficheros objetivo existen con el tamano correcto antes de fiarte del exit code** (`ls`, `du`, o
  `stat` por shard); para bulk grande de safetensors usa aria2 `-i` contra `resolve/main/<file>`, no
  `hf download`.
- **Progreso real = `stat -c %b` x 512**, nunca el tamano logico: aria2 con
  `--file-allocation=none` deja un fichero disperso con el tamano final desde el primer minuto.
  `python3 -c "import os;s=os.stat(f);print(s.st_blocks*512, s.st_size)"` distingue el 6 % del 100 %.
  Un `.incomplete` de 0 bytes tras un minuto = esa via no avanza (probar otra), no "ya casi".
- **Descargas largas fuera del ciclo de la sesion**: `systemd-run --user --unit=ninfer-dl-<x>
  --working-directory=<dir> /usr/bin/aria2c ...` las deja en manos de systemd (sobreviven al cierre
  de turno y a que Hermes mate el job en background). Reusar el nombre exige antes
  `systemctl --user reset-failed ninfer-dl-<x>`; estado con `systemctl --user is-active <unit>`.
- Verificar el sha256 contra el `SHA256SUMS` del MISMO repo/commit antes de servir. Un fichero con
  el tamano EXACTO del remoto puede seguir corrupto: `curl -C -` reanudando sobre un fichero que
  aria2 dejo disperso da talla correcta y sha256 distinto. Si el sha no cuadra, no reanudar: bajar
  entero a `<file>.part` y `mv` solo tras verificar.
- **aria2 puede quedarse mudo** sin morir (proceso vivo, `rchar` congelado, reloj subiendo): comprobar
  `/proc/<pid>/io` dos veces separadas 15 s; si no crece, `pkill -f '^/usr/bin/aria2c'` y seguir con
  curl. NUNCA `pkill -f 'aria2c -c -x8'`: casa con la cmdline del propio shell de Hermes y lo mata.

## Artefactos medidos y notas de campo (V100)

Tablas de bench (streaming y GSM8K), motores ashalliants/jimmymax, errores de
compatibilidad artefacto-motor, GPU compartida, Xid 79/temperatura y timings:
`references/measured-artifacts-v100.md`.
