---
name: homelab-inference-mesh
description: Use when operating the homelab inference stack.
---

# Stack de inferencia del homelab (inferencia directa: ninfer + OVMS + Hailo/NPU)

**Sin gateway obligatorio.** LiteLLM (`:4000`), Open WebUI (`:3000`) y `mesh-orchestrator` (`:4010`)
estan retirados: cada cliente (Hermes, pi, Open Interpreter) declara cada proveedor por su
URL `/v1` y elige modelo por nombre. NeuralSplice `:18092` existe como puerta unificada de
todo el host (modo http-proxy, enrutado por id de modelo; delante lleva `neuralsplice-auto`
(:18096) que anade `model: "auto"` heuristico por tamano de prompt y carga) para quien quiera
un solo endpoint; su decode gestionado con Strata en la V100 (sm_70) da mas decode en prosa
(84 vs 57 tok/s) pero prefill ~2,9x mas lento que NInfer. El drafter DFlash2 de serie rechaza
sm_70 por un gate conservador; con el backport del parche de Volta al pin ya arranca y da
`spec.offered>0` (aceptacion 35 % prosa / 85 % predecible; 166 tok/s en predecible) y los
opt-in de Volta suben el prefill a 796-849 tok/s, pero NInfer sigue ganando en todo (98/208/157
tok/s y 1942-1998 tok/s prefill). Mantener NInfer como motor de produccion de `qwen4-35b-a3b`. Las secciones marcadas *Historico*
mas abajo cuentan lo que habia — no son estado actual.

## Piezas y puertos (`~/produccion/ia/ia-services-stack`)

| pieza | donde | puerto |
|---|---|---|
| OVMS (Arc iGPU) | compose svc `ia-gpu-intel-openvino` | host 8006 -> interno 8000 |
| ninfer-serve (V100) | compose svc `ninfer-server`, perfil `ninfer` (CMD `sleep infinity`) | 8090 loopback (red host) |
| NeuralSplice (front door unificado) | compose svc `neuralsplice-front` (nginx) -> `neuralsplice-auto` -> `neuralsplice` (splice-engine-door) | 18092 front / 18096 router auto / 18093 door loopback; `/v1/embeddings` -> NPU 8012 |
| Enrutador `model: auto` | compose svc `neuralsplice-auto` (`neuralsplice/auto_router.py`, stdlib) | 18096 loopback |
| proxy auth RX480 | compose svc `rx480-auth-proxy` (nginx, inyecta Bearer) | 18082 loopback |
| Hailo-8L (Pi5 `.80`) | externo, `ocr-pdf-hailo` | 8089 |
| NPU Intel | `systemd --user npu-embeddings.service` | 8012 |
| SearXNG (motor) | compose svc `searxng` | 8085 |
| MCP de busqueda | compose svc `searxng-mcp` (SSE) | 8092 |
| open-terminal | compose svc `open-terminal` | 8003 |
| Hermes WebUI | compose svc `hermes-webui` + `hermes-agent-init` | 8787 loopback |

El contrato proveedor -> model-id real vive en `~/produccion/ia-services-stack/MESH.md`
y en `README.md`; desde el bridge de Compose OVMS es `http://ia-gpu-intel-openvino:8000/v1`,
desde red host `http://127.0.0.1:8006/v1`.

La V100 sirve **un solo motor a la vez** (misma VRAM): RustingStrata en `:8080` (workhorse de GGUF, ver
`rustingstrata-v100-ops`) o `ninfer-serve` en `:8090` (swap de artefacto, ver `ninfer-inference-ops`);
llama-swap y LM Studio quedaron fuera. Si un cliente no responde, comprueba **a qué puerto apunta**: los
perfiles de Hermes pueden seguir apuntando a `:8090` mientras el que sirve es `:8080`, y el fallo parece
«motor caido» cuando es de cableado. Ojo: el contenedor de ninfer arranca con `sleep infinity`,
asi que un `docker restart` NO levanta el motor (ver seccion "Motor unico").

## OVMS: servir VARIOS LLM en un contenedor (`--config_path`)

OVMS en modo CLI single-model (`--model_name X --model_path /models/X --tool_parser ...`) sirve
UN solo LLM. Para servir dos o mas LLM en la misma iGPU hay que pasar el compose a modo
config multi-servable; NO lance un segundo contenedor OVMS (la iGPU Arc es de un solo
proceso: el segundo no abre la GPU mientras el principal la usa y ambos fallan con
`Can't get PERFORMANCE_HINT property as no supported devices found`). Aislar por hardware es
imposible en una Arc; lo que se aísla es la **cola de generacion por servable**, no el motor.

1. Bajar el modelo OpenVINO IR a el arbol que el contenedor monta (comprobar el `Source` con
   `docker inspect ia-gpu-intel-openvino --format '{{json .Mounts}}'`), no a otra copia
   paralela: varios directorios `.openvino-ir` conviven (`/home/arkantu/produccion/openvino-models/`
   y el arbol de `~/modelos`/`/mnt/data/...`) y `ovms-mgr.sh` escribe en uno que puede NO ser
   el que el contenedor lee.
2. Cada modelo queda en su propio `<modelo>/graph.pbtxt` con sus `LLMCalculatorOptions`
   (per-model `tool_parser`, `reasoning_parser`, `max_num_seqs`, `cache_size`,
   `enable_prefix_caching`, `device`) — replican los flags que servia el modo CLI. Ejemplo
   valido de configuración en el repo: `demos/continuous_batching/graph_gpu.pbtxt`.
3. `servables.json` en la raiz del mount con `mediapipe_config_list` (no `model_config_list`):
   dos entradas `name`/`base_path`. El config del compose pasa a
   `--config_path /models/servables.json --rest_port 8000 --port 9000 --log_level INFO`.
4. Recrear con `docker compose up -d` (guard del terminal: lanzarlo en background y esperar),
   verificar con `curl :8006/v1/config` que AMBOS quedan `AVAILABLE`, y con trafico real por
   servable (un LLM sin parser configurado autodetecta `lfm2`, por ejemplo).

Pitfalls al probar en un contenedor desechable antes de tocar el productivo:
- El flag docker `--device` se rompe con rutas by-path que llevan `:` (`pci-0000:00:02.0-render`).
  Montar el nodo real al que resuelve el by-path: el render de la iGPU es `renderD129` (el
  `renderD128` del compose es solo el nombre interno del target); montar `renderD128` da
  "no supported devices found".
- Elegir un puerto libre para la prueba: `8007`/`8008` suelen estar usados por servicios del
  stack; comprobar con `ss -tlnp` antes.
- Alcanzar el contenedor de prueba desde `curl` no replica la config del cliente final; la
  verificacion que cuenta es `/v1/config` (estados) + generacion real por servable.

## Aceleradores pequenos: NPU Intel y Hailo-8L

Si `npu-embeddings` reinicia con `Could not open ... openvino_model.xml`, comprobar `findmnt` y la ruta real: DATA puede no estar montado o estar en `/run/media/arkantu/DATA` aunque `/mnt/data` exista vacio. El servicio acepta `NPU_EMB_MODEL` en su unidad de usuario; apuntarlo a `/mnt/data/modelos/openvino/ir/qwen3-embedding-0.6b-int4-ov`, recargar systemd y verificar `POST /v1/embeddings` con vectores finitos de 1024 dimensiones. El montaje estable en `/mnt/data` usa fstab por UUID, `nofail,x-systemd.automount,x-systemd.device-timeout=30s`; verificar que `mnt-data.mount` y `.automount` no esten enmascaradas y que `local-fs.target` incluya el automount. El montaje de sesion no garantiza disponibilidad en arranque.

Dos carriles que no compiten con las GPUs, cada uno con su trampa:

| alias | hardware | donde | pooling / forma |
|---|---|---|---|
| `embed-npu` | NPU Intel (`/dev/accel/accel0`) | host, `systemd --user npu-embeddings.service`, `:8012` | last-token, forma estatica `1x512` |
| `embed-vision` | Hailo-8L del Pi5 `.80` | contenedor `ocr-pdf-hailo`, `:8089` | CLIP ResNet-50x4, 640 d, entrada = imagen |
| `ocr` | Hailo-8L del Pi5 `.80` | mismo servicio `:8089` | imagen en `content[].image_url` -> texto |

1. **La NPU no admite shapes dinamicos.** Cada longitud nueva implica recompilar
   (~30 s); por eso el servicio compila una forma fija y paga un pool de 512 siempre
   (~510 ms por texto suelto, ~310 ms/texto en lote). Si un vector de la NPU debe
   compararse con uno de la iGPU, **comprobar el pooling antes de mezclar indices**:
   el servicio de la NPU usa last-token y el grafo de OVMS CLS, y el coseno entre
   ambos espacios es ~0,36. Nada de fallback cruzado entre `embed` y `embed-npu`.
2. **Un dispositivo Hailo es de un solo proceso.** La app de OCR abre el `VDevice` al
   arrancar y un segundo proceso recibe `HAILO_OUT_OF_PHYSICAL_DEVICES` (error 74),
   tambien con `group_id="SHARED"` o el servicio multi-proceso. Para anadir una red
   nueva (CLIP) al Hailo, configurarla como red adicional del **mismo** `VDevice`
   (`ROUND_ROBIN` + `group_id="SHARED"`) dentro de la app existente, no como servicio
   aparte. Configurar det+rec+clip a la vez tarda 0,3 s.
3. **El Hailo-8L solo tiene vision**: no hay tower de texto, asi que sus embeddings no
   sirven para buscar con palabras. `embed-vision` acepta data URI base64, URL http o
   base64 suelto; si le pasas texto responde 400.

HEF de CLIP: `ModelZoo/Compiled/v2.17.0/hailo8l/clip_resnet_50x4.hef` (126 MB);
v2.18 y posteriores dan **403** en el S3 del zoo. Medido: ~150 ms en el Pi5,
~195 ms en caliente por HTTP, ~340 ms cruzando el mesh.

## NeuralSplice: el door solo descubre al arrancar (model=auto -> 404)

`splice-engine-door` (`:18093`) sondea los endpoints una sola vez al arrancar y cachea
`state/topology.json` / `state/route/route.json`. Tras un reboot gana docker: el door arranca
antes de que ninfer cargue el 35B en `:8090` y guarda `"model": ""`, `healthy:false`
(`Connection refused`); igual con `:18082` si aun da 503. Consecuencia: `POST :18092` con
`model=auto` enruta a `v100 (qwen4-35b-a3b)` y el door responde 404 `unknown model
qwen4-35b-a3b; use a served model id`, que en Hermes se ve como `Model 'auto' isn't available
on custom`. Diagnostico: `curl :18093/v1/models` (debe listar qwen4-35b-a3b, qwen3-4b-rx480,
lfm2.5, embedding) y `sudo python3 -c` sobre `state/topology.json` (mirar `error` por endpoint).
Remedio: `docker restart neuralsplice` con los motores ya arriba (re-sonda y mide, ~25 s).
No hay endpoint de re-sonda. Prevencion instalada: timer systemd `neuralsplice-reprobe.timer`
(cada 2 min, `/usr/local/bin/neuralsplice-reprobe.sh`) que reinicia el door si falta en
`:18093` un modelo que su motor ya sirve. Comprobar con trafico real:
`hermes -m auto -z "responde exactamente: OK"` y `curl :18092/v1/chat/completions` con
`model: qwen4-35b-a3b`.

## Reglas que evitan fallos reales

1. **No concluyas falta de RAM de un solo snapshot y no propongas pausar producción por ello.**
   Un `free`/`MemAvailable` bajo en un instante refleja la cache de paginas reclamable del momento
   (y el uso de RAM de ninfer cambia al cargar/descargar modelos: puede pasar de «1 G disponible» a
   «>70 G libre» solo) — releer antes de actuar, y un build de motores NO compite con ninfer
   porque la compilacion no usa la GPU. Pausar ninfer solo para liberar RAM de un build es casi
   siempre innecesario.
2. **Timeout corto en carriles de nodos poco fiables.** El proxy de `.80` reintenta
   hasta 300 s; si LiteLLM espera ese tiempo, el cliente y la cola se cuelgan. Usar
   `timeout: 20` + `num_retries: 0` en esos deployments y `allowed_fails: 1` con
   `cooldown_time: 60` para que un fallo los saque de rotacion. **Al reves en el carril
   principal**: `ninfer` con `allowed_fails: 5` y `cooldown_time: 30`, porque un 400
   puntual (prompt gigante) lo sacaba de rotacion 60 s y TODOS los alias daban 429
   "No deployments available".
2. **Sonda de salud en el orquestador** (`LANE_HEALTH`/`LANE_FALLBACK`/`LANE_DOWN_TTL`):
   un `GET` de 3 s a `/v1/models` del nodo; si falla, el carril va al respaldo durante
   60 s. Sin esto, cada tarea de un nodo caido cuesta un timeout completo.
3. **Razonamiento desactivado por defecto en los Qwen3 de la V100**:
   `extra_body: {chat_template_kwargs: {enable_thinking: false}}` en `litellm_params`.
   Si no, el 35B gasta el presupuesto de `max_tokens` pensando en ingles y devuelve
   `content` vacio (clasico: 200 tokens, respuesta vacia).
4. **Verificar con trafico real**, no con `/v1/models`: una llamada con `max_tokens`
   pequeno y comprobar `usage` + `model` devuelto.

## Historico: cuando habia malla (LiteLLM)

Lo que sigue (clientes de la malla, subagentes del orquestador, enrutado por alias,
Open WebUI y su compactacion) describe la etapa retirada. Sirve como referencia de
por que cada regla nacio; no lo apliques a un stack ya sin gateway.

## Clientes: Hermes apunta a la malla

La malla se da de alta en Hermes como **proveedor**, no como una lista de alias sueltos:
asi cualquier carril que anada LiteLLM queda seleccionable sin tocar `config.yaml` otra vez.

```yaml
providers:
  mesh:
    api: http://127.0.0.1:4000/v1
    key_env: LITELLM_MASTER_KEY     # la clave vive en ~/.hermes/.env, nunca en config.yaml
    models: [chat, deep, fast, arc, vision, worker, worker-big]
    discover_models: true
model:
  aliases:
    mesh: {provider: mesh, model: chat, context_length: 65536}
```

- El nombre del carril es el del alias de LiteLLM, tal cual: `mesh` -> `chat`, no `mesh/chat`.
- `context_length` del alias es solo para el menu; el limite real lo pone llama-swap y
  LiteLLM lo relee al reiniciar (ver KV q8 arriba).
- Con `discover_models: true` el menu anuncia **todos** los ids del endpoint, incluidos
  carriles cuyo nombre coincide con un backend concreto. Si un nombre debe desaparecer del
  menu, pon `discover_models: false` y deja solo `models:`.
- Verificar con trafico real, nunca con `hermes config get`:
  `hermes -m mesh -z "Responde solo: OK" -t ""`.
- Un endpoint OpenAI-compatible suelto se da de alta con `hermes [ -p <perfil> ] config set`:
  `providers.<name>.api <url>/v1`, `providers.<name>.api_key <dummy>` (Hermes lo reescribe a
  `${HERMES_PROVIDER_<NAME>_<hash>_API_KEY}` en el `.env` del perfil), `providers.<name>.models
  '["auto"]'`, `providers.<name>.discover_models false`, y el alias
  `model.aliases.<alias>.{provider,base_url,model,context_length,api_key}`. Prueba real:
  `hermes -p <perfil> -m <alias> -z "Responde solo: OK"`. Hecho para `neuralsplice` + alias `auto`
  en `default` y `localai`; el prompt de agente (~7k tokens con tools) lo enruta a V100.

## Comprobaciones

Cada proveedor se comprueba por separado y con una generacion real, no solo `/v1/models`:

```bash
curl -s :8006/v1/models | jq -r '.data[].id'                     # OVMS (Arc iGPU)
curl -s :8090/v1/models | jq -r '.data[].id'                     # ninfer (V100)
curl -s :8085/search?q=prueba\&format=json | jq '.results|length' # motor de busqueda
curl -s :8092/sse -o /dev/null -w '%{http_code}\n'               # adaptador MCP (SSE)
curl -s :8787/health -o /dev/null -w '%{http_code}\n'            # Hermes WebUI
nvidia-smi --query-gpu=memory.used,temperature.gpu,clocks.sm --format=csv
```

## Subagentes (mesh-orchestrator)

- `POST /v1/jobs` `{model, tasks:[{id,prompt,system?}], max_concurrency, planner}` -> 202 + `job_id`.
- `POST /v1/fanout` `{task, items:[...], worker, planner, max_concurrency}` -> N subagentes + sintesis.
- `GET /v1/jobs/{id}` -> `results[]` y `payload.final` (lo que escribio el planner).
- El esquema es estricto (pydantic): un campo de mas devuelve **422**. Leer
  `FanoutIn`/`JobIn` en `mesh-orchestrator/app.py` antes de inventar el payload.
- `ALLOW_SHELL=0` deja `run_command` desactivado; el contenedor no ve el host.

## Enrutado: medir antes de creer (bench 2026-11-08)

Sintoma tipico: "mesh-chat es tremendamente lento". Casi nunca es LiteLLM (overhead ~50 ms):
es el backend asignado. Cifras reales de este laboratorio, prompt unico de 2k tokens, temp 0:

| backend | prefill | decode | TTFT con 3k ctx |
|---|---|---|---|
| V100 35B-A3B Q4 (ninfer :8090) | 660 t/s frio / 400+ con cache | 92-135 t/s | 1-4 s |
| V100 27B denso | ~250 t/s | 32 t/s | ~12 s |
| Arc Qwen3-30B int4 (OVMS) | 182-213 t/s | 22-24 t/s | 16 s |

Reglas que se derivan:
- **`chat` va a la mejor GPU de decode/prefill, no a la "siempre encendida"**. Enrutar el chat
  a la iGPU por disponibilidad cuesta 4x en decode y 3,4x en prefill.
- Compartir backend evita swaps: `chat`, `deep`, `vision` y `worker-big` apuntan al mismo
  motor ninfer (mismo modelo) para que alternar aliases no recargue 22,8 GB.
- **Vision es el mismo motor**: relanzar con `--vision` (el artefacto ya trae la torre de vision) y
  el alias `vision` apunta tambien a ninfer. Cuesta ~330 MiB de VRAM y una peticion con imagen se
  limita a `min(--max-context, 32768)` tokens. No hace falta un VLM aparte: no cabria (3,6 GiB libres),
  y sin `--vision` las peticiones con media dan `400 vision_disabled`.
- Dejar un alias de la iGPU (`arc`) para las **tareas de fondo de Open WebUI**
  (`task.model.default = "arc"` en la tabla `config`): titulo, tags y follow-up corrian
  contra el modelo por defecto y competian con la respuesta del usuario.
- `ttl` alto (3600) en el modelo de chat: el arranque en frio cuesta ~12 s y se nota mucho
  mas que cualquier tuning de decodificacion.
- Medir con **prompt unico por run** (salt aleatorio) o el cache de prefijo falsea el TTFT
  a 0,1 s; y con `stream` para separar TTFT de decode.

## Dividir tarea compleja: cuanto se gana de verdad (medido 2026-11-08)

El fan-out se vende como "4 subtareas en paralelo = 4x". En una sola GPU **no lo es**:

| ramas en vuelo (35B MTP, 400 tok cada una) | agregado | TTFT |
|---|---|---|
| 1 | 116 tok/s | 0,15 s |
| 2 | 152 tok/s | 0,32 s |
| 4 | 172 tok/s | 0,72 s |
| 6 | 171 tok/s (2 en cola, +9 s) | 8,97 s en las que esperan |

Reglas:
- **Techo ~172 tok/s con 4 secuencias.** A partir de ahi el batching solo reparte, no acelera.
  Dividir en 6 ramas duplica la latencia de las dos ultimas sin ganar throughput.
- **El prefill NO se divide**: 6,4k tokens = 9,1 s y 28,9k = 45,1 s (~650-700 tok/s, plano
  con la concurrencia). Partir un documento largo en trozos lee los mismos tokens y cuesta
  lo mismo; para ganar hay que **compartir un resumen** o RAG, no repartir el original.
- Alinear los dos niveles de cola: `--parallel N` en llama-swap **y** `max_parallel_requests: N`
  en LiteLLM. Con 4 slots y 2 en la puerta, la mitad del fan-out espera en LiteLLM.
- Ganancia realista en generacion: **1,3-1,4x** (respuesta de 1600 tok: 14 s monolitica vs
  9,7 s en 4 ramas + el turno de sintesis). Merece la pena con ramas independientes;
  no con cadenas dependientes (cada turno vuelve a pagar prefill del contexto acumulado).

## Open WebUI: compactacion de contexto

- Vive en `webui.db` (claves `chat.context_compaction.*`); con `ENABLE_PERSISTENT_CONFIG=true`
  no hay variable de entorno que la active. El defecto trae `token_threshold: 80000`, que
  **nunca se dispara** con ctx de 32k. Con ninfer a 262k esta en **180000**; no bajarlo
  "por prudencia": resume conversaciones que caben de sobra y cuesta minutos de prefill.
- El resumen debe usar el modelo ya residente (`mesh.chat`); apuntarlo a un alias de otro
  tamano fuerza swap de modelo en llama-swap y anade ~12 s.
- **Los ids de la UI llevan prefijo `mesh.`**. `task.model.default = "arc"` es invalido y
  hace que titulos/tags/follow-up caigan al modelo del chat; el valor correcto es `"mesh.arc"`.
  Comprobar los ids reales con `GET /api/models` (JWT admin).
- Verificar que la app cargo la config, no solo la BD: `GET /api/v1/configs/export`
  devuelve las claves planas con puntos (`chat.context_compaction.enable`).
- **La compactacion NO rescata un chat que ya excede el ctx.** `_generate_summary` mete
  `{{COMPACTED_MESSAGES}}` entero en el prompt, asi que un chat de 48k contra ctx 32k da
  400 tambien en el resumen y la peticion muere (`exceed_context_size_error`). Orden
  correcto: subir el ctx primero, y despues
  `POST /api/v1/chats/<id>/compact {"model":"mesh.chat"}` con JWT del dueno del chat;
  devuelve `context_usage` y guarda `contextSummary` en `chat_message.context_summary`.
- Open WebUI **no trunca el historial** por si mismo: sin `context_length` en el modelo ni
  `prompt_token_limit` en su backend, manda el chat entero y el 400 lo pone llama-server.
- **KV en q8 duplica el contexto casi gratis**: pasar de 32k fp16 a 64k q8 costo +244 MiB
  de VRAM medidos (`--ctx-size 65536 --cache-type-k q8_0 --cache-type-v q8_0 -fa on`).
  LiteLLM deriva `max_input_tokens` del `context_length` que anuncia llama-swap, asi que
  hay que **reiniciar litellm** para que lo relea (si no, sigue diciendo 32768).
- El 500 `Open WebUI: Server Connection Error` / `Connect call failed ('172.18.0.5', 4000)`
  es LiteLLM reiniciandose en ese instante, no la GPU; se cura solo en ~10 s.

## Open WebUI: la config de la BD gana al entorno

`ENABLE_PERSISTENT_CONFIG=true` hace que `webui.db` (tabla `config`, claves
`openai.api_base_urls` / `openai.api_keys` / `openai.api_configs`) **pise** las variables
del compose. Si la UI «no conecta» con LiteLLM, mirar ahí antes que en el `.env`:

```bash
docker exec open-webui python3 -c "import sqlite3;c=sqlite3.connect('/app/backend/data/webui.db');print(*c.execute(\"select key,value from config where key like 'openai.%'\").fetchall(),sep='\n')"
```

Síntomas vistos: URLs directas al backend (`ia-gpu-intel-openvino:8000`) que saltan la
puerta, un `lms-amd-rx480:1234` muerto generando *Temporary failure in name resolution*
cada 10 s, y una clave guardada enmascarada (`sk-c67...1870`, 13 caracteres) que ni
falla porque OVMS ignora la auth. Arreglo: escribir las tres claves en la BD (backup de
`webui.db` antes) y reiniciar; los alias salen como `mesh.<alias>`.

Los modelos de Workspace con `base_model_id` apuntando a nombres crudos de OVMS
(`gemma-4-26b-a4b-it-int4-ov`, …) dan 400 si ese repo ya no está servido: repuntar a un
alias o `is_active=0`.

## Nodo .80 caido

Sintoma: `curl :1237/v1/models` -> 502 y `lspci | grep -i 1002` **vacio** (la GPU se cayo
del bus). `echo 1 > /sys/bus/pci/rescan` no la devuelve -> hace falta corte de
alimentacion real en el Pi5. Mientras tanto la malla sigue sirviendo: `worker` y `tiny`
caen a Arc por la sonda de salud.

## Generaciones huérfanas en OVMS

Síntoma: el contenedor `ia-gpu-intel-openvino` clava 70-85% de un core y la iGPU sube de
1000 a 1400 MHz sin que nadie pida nada; la malla responde lenta o da timeouts. Casi
siempre es una **generación huérfana**: el cliente (LiteLLM, Open WebUI) cortó la conexión
y OVMS siguió generando; LiteLLM reintenta y apila más (`All requests: 5` con 1 en vuelo).

- La prueba está en el log, no en `docker stats`: líneas
  `All requests: N; Scheduled requests: N; Cache type: ..., cache usage: X% of 8.0 G`
  que suben de porcentaje cada 20-60 s = petición viva. Si el % crece y no hay cliente
  conectado, es huérfana.
- **OVMS registra en UTC.** En CET las líneas parecen una hora viejas y `docker logs
  --since` puede devolver vacío mientras el fichero crece (54 MB y 200k líneas en una
  sesión). No concluyas "el log está parado": lee el json log directo,
  `sudo tail -c 3000 /var/lib/docker/containers/<id>/<id>-json.log`, y convierte la hora.
- Confirmar que no hay cliente: `docker exec ia-gpu-intel-openvino sh -c 'cat /proc/net/tcp'`
  (la imagen no trae `ss` ni `netstat`). Solo entradas `0A`/LISTEN = nadie conectado.
- OVMS **no tiene API de cancelación**: `docker restart ia-gpu-intel-openvino` corta las
  huérfanas; los servables vuelven bajo demanda en la primera petición. Verificar después:
  CPU del contenedor bajando y cero líneas `All requests` nuevas.
- Prevención: los carriles de fondo (títulos/tags de Open WebUI) apuntados a `arc` con
  `timeout` largo son la fuente típica de huérfanas — timeout corto + `allowed_fails` con
  cooldown, como en los carriles de nodos poco fiables.

## Parada total de aceleradores (V100 + iGPU)

El orden importa: el cron `v100-autoreload-modelos` (cada 5 min, script
`mesh-autoreload.sh`) vuelve a subir el 35B y el VLM; si no lo pausas primero,
`lms unload --all` queda deshecho en menos de cinco minutos.

1. `cronjob list` y `pause` del autoreload (anotar el `job_id` para revertir).
2. `lms ps` **antes** de descargar: la columna STATUS muestra `PROCESSINGPROMPT` /
   `PROCESSING` si hay trabajo real en vuelo; `lms unload --all` lo mata (el cliente recibe
   error), así que dilo al usuario.
3. `docker restart ia-gpu-intel-openvino` para las huérfanas de la iGPU.
4. Verificar: `nvidia-smi --query-gpu=memory.used --format=csv,noheader` (~4 MiB), `lms ps`
   -> "No models are currently loaded", CPU del contenedor en reposo.
5. Revertir: `cronjob resume <job_id>` y `lms load` de los modelos.

The iGPU does **not** stay down from a bare `docker stop`: `ovms-healthcheck.timer`
(systemd, every 10 min) runs `docker start ia-gpu-intel-openvino` when the container is
stopped, so it is `Up` again within 10 minutes. To leave the Arc lane down:

```bash
sudo systemctl stop ovms-healthcheck.timer && sudo systemctl disable ovms-healthcheck.timer
docker stop ia-gpu-intel-openvino
systemctl is-active ovms-healthcheck.timer                      # inactive
docker ps -a --filter name=ia-gpu-intel-openvino --format '{{.Status}}'  # Exited (0)
```

Bring it back with `sudo systemctl enable --now ovms-healthcheck.timer` +
`docker start ia-gpu-intel-openvino`. If a container you stopped shows `Up N minutes`,
check `docker events --filter container=<name>` / `docker inspect --format '{{.State.StartedAt}}'`
before blaming a crash: a timer or watchdog started it. Note the container's `Memory`
limit is mostly page cache — stopping it frees only ~3 GB of `free` output, not the whole
limit.

Antes de diagnosticar "el modelo se ha quedado colgado", lista los clientes y mata los
restos de tus propias pruebas interrumpidas: `ss -tnp | grep -E ':4000|:1234'`. Un script
`python3 -` colgado del turno anterior mantiene una petición abierta y hace que la GPU
parezca ocupada por el modelo.

## Motor unico: ninfer en la V100 (`:8090`)

```bash
docker exec -d ninfer-serve sh -c 'setsid /src/build-v100/apps/ninfer-serve \
  /models/qwen3_6_35b_a3b_v2.ninfer --host 0.0.0.0 --port 8090 \
  --max-context 262144 --max-concurrency 2 --default-max-tokens 8192 \
  --spec mtp --draft-tokens 2 > /tmp/serve.log 2>&1 < /dev/null'
docker exec ninfer-serve tail -5 /tmp/serve.log     # engine ready | max_model_len 262144
```

- `--host 0.0.0.0` es obligatorio; por defecto bindea 127.0.0.1 y LiteLLM (otro contenedor)
  no lo alcanza: los chats cuelgan hasta el timeout.
- **Nunca** `docker exec ... pkill -f ninfer-serve`: el patron coincide con el propio
  `bash -c` del exec y se mata a si mismo (exit -9). Usar
  `pgrep -f '^/src/build-v100/apps/ninfer-serve'` y `kill <pid>`.
- El contenedor tiene CMD `sleep infinity`: `docker restart ninfer-serve` deja el puerto
  cerrado. Relanzar a mano SIEMPRE que se reinicie el contenedor.
- ninfer sirve con `--models-max 1`: pedir otro id del preset (p. ej. `mistral5-nano`) descarga
  el qwen4 y la recarga desde NVMe cuesta ~85 s; no usar otros ids para pruebas rápidas ni
  exponerlos en un router compartido. Para liberar VRAM sin parar el proceso:
  `python3 ~/produccion/ia/ia-services-stack/ninfer/ninfer-mgr.py unload` (`POST /models/unload`).
- Si el motor arranca con `--max-context` menor que el prompt, la peticion muere a mitad de
  stream (`TransferEncodingError: Not enough data to satisfy transfer length header`) o con
  `prepared prompt exceeds Engine max_context`. No es LiteLLM: es el motor. Subir el flag (o
  bajar el historial), no tocar el cliente.
- Tras cambiar `--max-context` hay que actualizar `model_info` en `litellm/config.yaml`
  (`context_length`, `max_input_tokens`, `max_output_tokens`) y **reiniciar litellm**:
  Open WebUI lee de ahi el contexto que muestra y con el que compacta.
- Coste medido: 70k de prompt = 3m35s de TTFT (325 t/s de prefill); 200k ≈ 10 min. El turno
  siguiente reutiliza prefijo (`cache 99%`) y baja a <1 s. Por eso **una prueba de contexto
  largo no se espera en primer plano**: lanzarla y reportar el resultado al terminar; el
  usuario se impacienta con esperas de minutos ("termina ya").

## Delegacion por capacidad en Open WebUI (tool `mesh_delegate`)

Patron: ninfer es la **unica** entrada y delega por capacidad en el hardware secundario con
una tool de Open WebUI. Fuente versionada: `ia-services-stack/openwebui/tools/mesh_delegate.py`.

| capability | carril | nota |
|---|---|---|
| `openvino` | `worker` (Arc Qwen3-30B) | texto barato, subagente de un paso (~2 s) |
| `ocr` | `ocr` (Hailo-8L .80:8089) | imagen por URL http o data URI |
| `embed_text` | `embed-npu` (NPU, 1024 d) | devuelve cosenos ordenados |
| `embed_image` | `embed-vision` (Hailo, 640 d) | 0,99 imagen casi igual / 0,71 distinta |
| `fanout` | orchestrator `/v1/fanout` | `results[]` + `payload.final` |
| `status` | `/v1/queue` | carriles ocupados/caidos |

- **Los valves pisan `__init__`.** Open WebUI aplica los valves guardados en la BD *despues*
  de instanciar la tool: un valve `api_key` vacio deja `Bearer ` y todo falla con
  `LocalProtocolError: Illegal header value b'Bearer '` (o `400 No connected db`). Leer la
  clave **en cada llamada** del entorno del contenedor (`OPENAI_API_KEYS`) y usar el valve
  solo si trae valor.
- **`POST /api/chat/completions` no ejecuta las tools**: devuelve `tool_calls` y corta
  (`finish_reason: "tool_calls"`). El bucle (ejecuta + segunda pasada) vive en la UI y
  necesita `chat_id`/`session_id`. Para verificar de verdad, navegador.
- Registrar/actualizar por API en vez de pegar en la UI:
  `POST /api/v1/tools/create {id,name,content,meta}` y `/api/v1/tools/id/<id>/update`
  (JWT admin firmado con `WEBUI_SECRET_KEY`).
- Modelo por defecto: preset `ninfer-malla` (`base_model_id: mesh.ninfer`,
  `meta.toolIds: ["mesh_delegate"]`) y `ui.default_models = ["ninfer-malla"]` en `webui.db`
  (clave `config`), luego `docker restart open-webui`.
- OWUI manda ~41 tools por turno (~8,1k tokens fijos): con 262k es irrelevante, pero el
  primer prefill de cada chat lo paga.
- **Verificar en `chat_message`, no en la UI**: el historial real vive en la tabla
  `chat_message` de `webui.db` (no en el JSON de `chat.chat`), y el render puede mostrar el
  mensaje cortado aunque el contenido completo este guardado. Antes de decir "la tool no
  devuelve nada", leer la fila.
- Receta completa (contrato de la tool, alta por API, arnes de prueba con importlib,
  lineas base por carril): `references/openwebui-tool-delegation.md`.

## Reorganizar el stack (compose): podar, fusionar y anadir servicios

Orden que no deja cabos sueltos al retirar un servicio:

1. `docker compose --profile '*' config -q` antes y despues de cada edicion: valida el YAML y
   renderiza todos los perfiles de una vez.
2. Borrar **codigo + bloque del compose + volumen + docs + tests + config del cliente**. Un
   servicio retirado que sigue nombrado en `README.md`, en un proxy MCP o en un script
   reaparece como falso positivo semanas despues.
3. Ampliar el set del test que afirma que los servicios retirados no estan en ningun perfil
   (en este repo `tests/test_retired_services.py`): es la red de seguridad contra resurrecciones.
4. En los clientes, dar de baja el MCP **con su CLI** (`hermes mcp remove <name>`, verificar con
   `hermes mcp list`), no editando `config.yaml`: ahi el tool de patch se niega a escribir.
5. `docker rm -f <contenedor>` de los restos y `docker compose up -d --remove-orphans`.

Trampas que cuestan tiempo:

- **Un MCP con dos transportes es UN binario.** Antes de hablar de "fusionar N contenedores",
  leer el `command:` de cada servicio: `--transport sse` vs `--transport streamable-http` sobre
  la misma imagen es el mismo servidor, y el gemelo sin consumidores se borra sin tocar el motor.
  SearXNG real: 3 -> 2 (motor + un MCP), no 3 -> 1; fusionar motor y adaptador exige supervisord
  en una imagen y acopla la version del buscador a la del adaptador.
- **Un `devices: [nvidia.com/gpu=all]` sin perfil rompe el `up -d` de todo el stack** cuando la
  eGPU no esta enumerada (CDI: `failed to stat CDI host device "/dev/nvidia-uvm"`). Los
  servicios con GPU van en su propio `profiles:`.
- **El guard del terminal rechaza `docker compose up -d`** (lo clasifica como servidor de larga
  vida): lanzarlo con `background=true, notify=true` y esperar con `process_manage wait`; un
  `timeout 240` en primer plano se queda corto al recrear.
- **Nombres con prefijo hash** (`32a84b586cd5_searxng-mcp`) = compose recreo mientras el nombre
  estaba tomado; el servicio funciona, se arregla con `docker rename <hash>_<nombre> <nombre>`.
- Verificar con hechos, no con "levanto bien": `docker compose ps` (nombres y status), HTTP 200
  en el endpoint real de cada servicio (incluido `/health` de la WebUI) y una busqueda o
  generacion de verdad.

## Referencia

- NeuralSplice (compositor de inferencia sobre motores locales, `:18092`) dockerizado desde
  fuente: `references/neuralsplice-docker.md`.
- Ejecutar stacks CUDA 13 sobre sm_70 (wheels `cu130`, vLLM/SGLang, NVFP4 por llama.cpp), con tabla de
  rendimiento y límites: `references/volta-forever-cuda13-sm70.md`.

`~/produccion/ia-services-stack/MESH.md` documenta alias, fallbacks y arranque.
