# Pitfalls

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


- **Un proceso `rustingstrata chat` lanzado con `docker exec` puede quedar HUÉRFANO si el wrapper se
  mata**: matar el bash/timeout externo NO mata el proceso dentro del contenedor; el chat sigue vivo
durante horas ocupando toda la VRAM (~32 GB) en silencio (`pgrep -fa` lo muestra como hijo del
`docker run` bash, no el serve). Un load posterior falla con `CUDA_ERROR_OUT_OF_MEMORY` que parece
"el modelo no cabe" cuando la VRAM está llena por el huérfano. Señales: `nvidia-smi
--query-compute-apps` muestra un PID que no es el serve; `docker logs rs-serve` sin actividad para
el modelo que crees cargado. Fix: matar DENTRO del contenedor (`docker exec rs-serve pkill -f
"rustingstrata chat"`), no al wrapper. Regla general: `docker exec` no propaga la muerte del shell
padre al hijo.
- **Compilar RS desde master**: clonar primero (no hay fuente en el host, solo los binarios en
  `~/rustingstrata/`): `git clone --depth 40 https://github.com/RustingStudio/RustingStrata &&
  cd RustingStrata && cargo build --release` ≈ 3 min (solo Rust, NVRTC kernels se compilan en runtime,
  no hay paso C++/CUDA build). El binario resultante reporta la misma versión del Cargo.toml (p.ej.
  1.5.1) aunque incluya commits posteriores — verificar que el fix está con `git log`, no con
  `--version`. Sirve para probar PRs mergeados antes del release (ver Qwen4 arriba: los fixes de
  template/split NO arreglan la salida degenerada — el defecto es del GGUF, no del motor).
- **Deploy/autoactualización: usa `~/workspace/ai/ia-local/scripts/rs-update.sh` (cron diario 04:20 lo
ejecuta), no edites el flujo a mano.** Subcomandos `check` (solo comparable, exit 0=al día / 1=update /
2=estado desconocido / 3=sin red), `build` (fetch+`cargo build --release`), `deploy [--built]` (stop→backup→cp→start→verifica),
`update` (check+build+deploy).**Automatiza el flujo heredado: NO `cp` en caliente, `docker stop` → `cp` → `docker start`.**
  El binario va bind-mounted (`-v /home/arkantu/rustingstrata:/rs`), así que `cp` sobre el archivo en
  ejecución falla con `Text file busy`. NO hace falta recrear el contenedor: para un binario nuevo con
  el MISMO CMD (modelos-dir/addr/--think false sin cambios), `docker stop rs-serve && cp -f
  <nuevo>/rustingstrata ~/rustingstrata/rustingstrata && docker start rs-serve` reutiliza los mounts y
  el CMD intactos. Verificar después con `docker ps` (Up), `curl /v1/models` y los binds reales
  (`docker inspect ... --format '{{range .Mounts}}...'`). Con `--restart unless-stopped`, `docker
  start` (no stop a secas) es lo que lo vuelve a levantar.
- **La autoactualización trackea por COMMIT desplegado, no por `--version`**: el binario de master
  reporta siempre la versión del Cargo.toml aunque incluya commits posteriores, así que la única señal
  fiable de "hay update" es comparar el HEAD remoto contra el commit con que se construyó el binario
  vivo, guardado en `~/.cache/rusting_strata/deployed-commit` (estado). Tras correr un deploy a mano,
  registra ese commit en el state-file (o `rs-update.sh deploy` lo hace solo al verificar) o el próximo
  `check` dirá "estado desconocido" (exit 2). El deploy registra el commit SOLO tras verificar que el
  serve responde, y hace backup `rustingstrata.<commit>.bak` antes de sobrescribir.

- **Flash-Next: el MTP head es un GGUF APARTE, no viene dentro del modelo.** `--mtp 2` sin él responde
  `this model has no MTP head: decoding without drafts` y no drafta nada (bench con `mtp:0`). Está en el
  MISMO repo unsloth, carpeta `MTP/`: usa `mtp-Qwen3.8-Flash-Next-shared-Q8_0.gguf` (2,6 GB, el
  recomendado — los `shared-` prestan el embedding del modelo, los self-contained llevan copia propia y
  pesan ~1,3 GB más). Se pasa con `--mtp-model <head>`. Vale ~1.3-1.7× a baja concurrencia (verificación
  exacta, salida idéntica).
- **Corre `rustingstrata calibrate` una vez por modelo** — el bench avisa `not calibrated... prefill
  chunk, MTP drafts and the short-prompt threshold are defaults`; calibrate busca chunk/MTP/short y escribe
  `~/.cache/rusting_strata/strata-<arch>-*.json` que las siguientes runs leen solas. Sin `--mtp-model` su
  knob space fija `mtp=[0]` y no explora drafts — pásale el head y `--kv q8` para calibrar como se sirve.
- **`--kv q8` (o q4) + `--vram-margin` bajo liberan VRAM → más expertos residentes** en un MoE que no
  cabe; es la palanca que mueve el decode antes de culpar al modelo. Mide siempre con `--json-out` y lee
  `expert.resident/total` y `mb_per_token` del JSON para explicar los números.
- **El cache de calibración del contenedor NO es el del host**: el serve corre con `HOME=/root`, así
  que `calibrate` escribe en `/root/.cache/rusting_strata/` y se PIERDE al recrear el contenedor.
  Monta `-v /home/arkantu/.cache/rusting_strata:/root/.cache/rusting_strata` en el `docker run` para
  que el JSON de calibración persista entre recreados (verificar con `docker logs rs-serve | grep
  calibration:` que lo lee al cargar).

- **Un GGUF que carga y corre rápido pero genera BASURA (repetición de un token, letra-sopa multilingüe,
  `finish=length`) no es carga fallida ni quant corrupto**: RS no implementa ese quant/arch y lo desplega
  con logits aleatorios. Causa típica: quant de terceros fuera del layout que RS verifica (motor-específico
  p.ej. `-ninfer`, o "UD"/NVFP4 con arch alterna, `inkling2` vs `inkling2_loop`). Usa el quant que
  `docs/MODELS.md` documenta para la familia (de ggml-org/unsloth oficial), no uno de terceros. **Un bench de
  - **Un bench de velocidad NO valida contenido** — prueba la salida real (una request con tools Y otra en texto
    plano para separar template de decode) antes de declarar que un modelo funciona; el bench del skill daba 36-43 tok/s
    de un Inkling que escupía basura.
  - **Para elegir el modelo de trabajo, benchea EJES cualitativos, no solo tok/s.** Batería que separa bien a un
    workhorse de un "bonito pero inútil": (1) razonamiento paso a paso (problema del caracol en el pozo), (2)
    tool-call encadenado con 2 herramientas (suma+resta), (3) JSON estricto con esquema explícito, (4) extracción de
    datos en español con límite de formato. Lee para cada uno `finish_reason` (stop = cerró; `length` = se comió el
    presupuesto pensando o no emitió) y `message.tool_calls` (nativo vs texto). Un modelo que cierra las 4 con stop y
    tool_calls    nativos es el workhorse; uno que razona bien pero corta en `length` o emite tool-calls como texto
    (formato propietario tipo <｜GCML｜tool_calls>, no `tool_calls` del API) NO sirve para agentes — solo para
    pensamiento/tareas puntuales. En esta V100 el Qwen3.8-35B-Distill cierra las 4 a 157 tok/s; GigaChat razona mejor
    pero emite GCML textual y corta en length; Flash-Next/Inkling/27B cierran 2-3 y cortan; Flint es rápido (111 t/s)
    con tools pero no cierra prosa larga.
  - **Para el usuario, benchea SU flujo real (análisis de biblioteca PDF + edición de repos GitHub), no solo
    tok/s**: el coste dominante es el prefill de decenas de miles de tokens, invisible en un pp512/4096. Casos,
    medidas y la convención del repo de benchmarks (anonimizar, quitar obsoletos, una rama) en
    `references/workflow-bench.md`. RS vs ninfer es trade-off por carga no ganador único: RS gana el prefill
    (1721/2730 vs 284-766), ninfer el decode (~130 vs ~110) — elegir por arranque-de-contexto (RS) vs
    decode-sostenido (ninfer).
  - **El prefill depende del page cache: el "primer turno" y el "documento largo caliente" son dos números distintos.**
    Un bench en frío (proceso nuevo, `hf download`/bench previo saturando el disco) da prefill de catástrofe (Flash-Next
    16 tok/s a pp 64) que NO representa un turno con page cache caliente (188 t/s a pp 2048, 323 t/s a pp 20000 con el
    modelo 84 GB residente en RAM/VRAM). Para decidir si un modelo sirve para análisis de documentos largos (Zotero
    fulltext, papers), mide con `--reps 2` y lee la rep 2, o benchea `--pp 20000` directamente; el prefill masivo
    amortiza el coste del offload. En esta V100: Flash-Next gana el análisis de un paper de 20k (~2× más rápido que el
    Distill por el prefill 323 vs 128 t/s), pero pierde el turno corto interactivo (37 s de prefill frío del SYSTEM.md
    vs instantáneo del Distill residente). El Distill (22 GB en VRAM, todo residente) es el default interactivo;
    Flash-Next el análisis masivo por selección manual.
- **RS no da tool-calls para TODA arch**: una request con `tools` a una arch sin soporte devuelve 400 duro
  (`tools are not supported for <arch>`). Es limitación del motor por arch, no del quant — no perder tiempo
  re-descargando. Consulta `docs/MODELS.md` si la arch soporta tool calls en `serve` antes de prometer
  tool-use: dense `qwen35`/`qwen35moe` sí; `gemma4` NO (solo texto); `gigachat4` greedy-solo y sin tools
  documentadas; DeepSeek/Inkling sí lo declaran.

- **Un "loop de repetición" a contexto largo (prompt >60k, muchas tools, `finish=cut` tras decenas de
  miles de tokens degenerados) es problema de PRECISIÓN del KV cache, no de cuantización de pesos — y en
  una V100 la cuantización de pesos ya está en su techo.** Con `--kv q4/q2` la atención se degrada en
  contexto largo MoE y el modelo colapsa a un token repetido que el cliente corta (`finish=cut` +
  `Connection reset by peer`/`client closed the connection`). NO bajes a un quant de pesos MÁS ALTO para
  "arreglar el loop": Q4_K_M es el techo de 32 GB y Q5/Q6/Q8 no entran sin offload a 1-3 tok/s. La palanca
  real que cabe es subir la PRECISIÓN del KV a `--kv f16` (a 262k el KV pasa de 1440 a 5120 MB; VRAM
  ~24,7→28,7 GB, ~3,7 GB libres) — entra holgado y elimina el colapso. Verifícalo como cualquier cambio:
  probe de enumeración a temp 0, leer `finish_reason` y contar líneas duplicadas (0 duplicadas + `stop` = OK).
  Hornéalo en el CMD del contenedor (recrear) o el `autoload`/recreado lo revierte a q4 y el loop reaparece.
- **`--cache-ram N` (default 4096 MB host RAM) es la palanca para tener "varios flujos grandes alternando" SIN
  `--parallel`, y es compatible con MTP.** `--parallel N` da a cada petición su propio slot de `--ctx` tokens de KV
  en VRAM (hasta 4 slots por forward) pero DESACTIVA el drafting MTP — en esta V100 cada slot f16 a 262k son 5.120 MB,
  así que solo cabe 1 slot f16 y `--parallel` se come además los ~101 tok/s del MTP. `--cache-ram`, en cambio, mantiene
  1 slot activo en VRAM y vuelca a host RAM los estados de conversación que una petición con OTRO historial desalojó;
  una petición que retoma ese historial lo restaura SIN re-prefill (`prompt_tokens_details.cached_tokens` casi = prompt,
  `prefill <200 tok/s`). NO es offload del KV activo: solo retiene historiales reemplazados. Coste por flujo ≈ KV bytes
  del formato (f16 ≈ 20 KB/token → un flujo de 60k ≈ 1,14 GB). Con 53 GB de RAM libre en Khazad-dum, `--cache-ram
  24576` retiene ~21 flujos de 60k sin re-prefill. Decision: si el modo de uso es "pocos agentes grandes alternando", usa
  `--cache-ram`+MTP; solo recurre a `--parallel` si necesitas varias decenas de requests concurrentes cortos y aceptas
  perder el MTP. Ambas van horneadas en el CMD del contenedor.
- **Un modelo thinking (GigaChat, Flash-Next, Distill) devuelve `content` VACÍO + `finish=length` cuando el
  `max_tokens` se lo come el bloque de razonamiento** — el texto está en `reasoning_content`, no en `content`.
  No es fallo: re-prueba con `"think":false` en el body (o `reasoning_effort:none`, o `max_tokens` 600+). Un
  probe con max_tokens pequeño sobre un modelo thinking da falsos "no responde" (pasó con GigaChat y
  Flash-Next hasta subir el presupuesto).

- **Un modelo thinking sirviendo DETRÁS de un orquestador de agentes (pi, Hermes) se enrosca en un bucle
  infinito**: repite literalmente el MISMO bloque `thinking` turno tras turno sin llegar nunca a emitir la
  tool call ni `content` — el orquestador espera respuesta directa/tool-use y el modelo nunca avanza; la
  sesión jsonl muestra decenas de mensajes assistant con el mismo thinking idéntico. El fix es **servir con
  `--think false` en el CMD del serve** (global), no por request: pi/Hermes no pasan `think:false` en su
  llamada. Un modelo con thinking solo para chat directo/bench, nunca para agentes. Síntoma indistinguible
  de "tool no funciona" — mira la frase repetida del thinking en la sesión antes de tocar el orquestador.

- **No hornees `--ctx` alto, `--mtp-model` ni `--ple` en el CMD del contenedor serve: aplican a TODA carga, no
  solo al modelo default.** Con `--ctx 262144` global, Flash-Next/Flint/27B fallan en el load (503/OOM; el log encadena
  `prefill chunk ... leaves too little VRAM` bajando 4096→2048→1024→512 antes de morir); con `--mtp-model
  <head de otro modelo>` cualquier otro load falla con `missing tensor blk.0.attn_qkv.weight` (le aplica un
  head ajeno). El CMD debe ser mínimo (`--models-dir /models` sin --model/--ctx/--mtp-model; los modelos
  cargan perezosamente al primer request); ctx/mtp POR MODELO van en `options` del `/api/load` (los grandes:
  `{"ctx":32768,"mtp":0}`). Y si borras el GGUF que el CMD referencia como `--model`, el contenedor entra en
  bucle `Restarting (1)` con `error: open ... No such file or directory` — recrearlo, no intentar arreglarlo en
  caliente. Con `--ple <tabla de otro quant>` pasa lo mismo: el server aplica esa tabla n-gram a cada modelo
  que carga (o la del UD defectuoso) y un Qwen4 de tabla integrada sale degenerado sin que el log diga nada.
  El `--ple` solo se pasa al CARGAR un GGUF cuya tabla va en fichero aparte. Antes de culpar al modelo, lee el
  CMD vivo: `docker inspect rs-serve --format '{{.Config.Cmd}}'`.
- **Variante traicionera de `--ctx` horneado: cuelgue en sampling, no 503.** Con `--ctx 262144` global y un
  request de un modelo cuyo ctx real es menor (Flash-Next 32k, etc.), el serve puede quedarse COLGADO en
  `sampling:` (última línea del log, proceso al ~57% CPU, sin `done:` nunca) en vez de fallar limpio — el
  cliente ve "se corta" y de hecho es el engine atascado. Señal: el log muestra `sampling:` como última
  línea y, horas después, `request N: client closed the connection` + `finish=cut 0 tok` cuando el cliente
  cancela. Además, un `--ctx` horneado distinto del que un cliente pide por `options` no se sobrescribe
  necesariamente en el arranque: el mínimo es lo único fiable. Si el usuario pide "el máximo
  contexto" en esta V100, servirlo a **768k q8** (29,7 GB, 2,3 GB libres, expertos 100%). NO asumas 262k:
  `n_ctx_train=262144` es el techo entrenado; el servido es 786432. Cargar: `{"model":"<arch>.gguf","options":{"ctx":786432,"kv":"q8"}}`.
  No fuerces `/api/load` a 262k si el usuario lo sirve a 768k — es su elección deliberada.
    512k f16 roza (683 MiB) y 1M q8 expulsa expertos — insistir en 1M q4 (holgado) degrada numerics,
    peor para tool-calling.
- **El contenedor rs-serve se recrea SIEMPRE con la imagen CUDA, no con `bash` ni la imagen por defecto.**
  `docker inspect rs-serve --format '{{.Config.Image}}'` tras un recreado con `bash -c` como entrypoint
  puede reportar la imagen equivocada; si el contenedor nuevo cae en bucle con `./rustingstrata: cannot
  execute: required file not found`, es que se lanzó sin la toolchain CUDA: reconstruir con
  `nvidia/cuda:12.8.1-devel-ubuntu24.04` + `-e LD_LIBRARY_PATH=/usr/local/cuda/lib64` (plantilla del
  deploy arriba).

- **Nunca benchear un `.gguf` que aún se está descargando** — los números son inválidos y hay que repetir el
  bench. Señal de descarga viva: proceso `aria2c` sobre ese archivo o un control `.aria2` en la carpeta (y para
  `hf download`, ficheros `.incomplete`). Espera a que aria2 muera y desaparezca el `.aria2` antes de tocar el
  archivo; aria2 en `--continue` puede quedarse colgado verificando con el archivo ya completo, así que además
  del control comprueba el footer GGUF (`xxd` de los últimos bytes tras el magic `GGUF` inicial).
  **Un `.aria2` presente = descarga INCOMPLETA aunque el tamaño coincida byte a byte con el remoto**: aria2
  preasigna el fichero entero (huecos de ceros), así que `ls -l` (tamaño aparente) y `du` (bloques asignados)
  mienten los dos. Verificación real: leer 1 MB en varios offsets (`dd if=<shard> bs=1M skip=<N> count=1 |
  md5sum` con N en MB) — el MISMO md5 en offsets distintos (`b6d81b36…` = MB de ceros) delata los huecos;
  reanudar con `aria2c -c` sobre los mismos paths y borrar los `.aria2` solo cuando aria2 salga con
  «download completed».

- **Un bench lanzado mientras `rs-serve` ya tiene un modelo cargado da números CONTAMINADOS (decode a la
  mitad) — libera la V100 antes de medir.** El contenedor de `bench` y el serve comparten los mismos
  32 GB: con el Qwen4-Q4 residente (17280 MB de expertos), el bench solo pudo meter 2060/10240 expertos y
  mandó el resto a CPU → decode 26,6 tok/s y prefill 173/957 en vez de los 83,9/1513 reales. El log lo
  delata: `GPU memory: ... 2060 of 10240 experts on the GPU` (no `10240 of 10240`). Para medir de verdad,
  `docker stop rs-serve` primero → bench con 32495 MiB libres (`10240 of 10240`, hit 100%, swaps 0) →
  `docker start rs-serve` después (no recrear; bind y CMD se reutilizan). Escribe `--json-out` en un dir
  HOST-montado (`-v <host-bench>:/bench`) — `/tmp` del contenedor muere con `--rm`.

- **Si un script de descarga se lanza DOS veces, dos `aria2c` escriben el MISMO shard y su `.aria2` (bitfield) →
  carrera**: el archivo puede llegar al tamaño exacto remoto pero el bitfield queda abierto y aria2 tarda mucho
  reconciliando piezas (re-descarga lenta, ~5 MB/s, 30+ min en un shard de 28 GB; el tamaño del archivo no
  crece y parece colgado). Fix: matar TODOS los `aria2c` de ese modelo (PIDs explícitos, no `pkill -f` con el
  patrón del propio comando), relanzar UNA sola copia con `-c` — cierra los bitfields y sigue. Un proceso
  ajeno del MISMO binario (p.ej. otra descarga de otro modelo) no es señal de carrera.

- **`hf download` sin `--local-dir` NO usa el último argumento como destino: un `.` final es un
  patrón de fichero y el comando se queda clavado a 0 bytes sin descargar nada.** El destino
  SIEMPRE va como flag `--local-dir <dir>`, nunca posicional. Con `--local-dir`, el progreso real
  vive en `<dir>/.cache/huggingface/download/*.incomplete` (punto de retoma: relanzar el mismo
  comando reanuda solo, log `resume from N/M`), NO en el cache global de HF — mirar
  `$HF_HOME/hub/.../blobs` para diagnosticar "progreso" engaña (restos de 0 bytes de ejecuciones
  matadas). Antes de matar una descarga que "no avanza", mide throughput con curl al CDN
  (`curl -sL -o /dev/null -w '%{speed_download}'` sobre la URL effective): ~3 MB/s es un CDN
  normal y un GGUF de 33 GB tarda ~3 h, no es un cuelgue. Detalles en
  `references/models-for-v100.md` § Descargar.

- **`rs-serve` puede estar DUPLICADO: contenedor docker + proceso host sirviendo ambos en :8080.** Para
  liberar la V100 para un bench hay que parar los dos (`docker stop rs-serve` + kill del proceso host);
  restaurar con `docker start rs-serve` (con `--restart unless-stopped` no vuelve solo tras stop manual).
  VRAM a ~4 MiB confirma que la gráfica quedó libre.

- Modelo grande a 22 GB residente: no hay segundo modelo simultáneo en la V100 (como ninfer). Para subagentes,
  usar `serve --parallel N` (comparten forward; hasta ~4 slots), NO dos copias con expert-offload — cada token
  mueve ~583 MB de expertos, duplicar copias y volcar a CPU tumba el decode.

- Modelos para probar en esta V100 (qué GGUFs caben en 32 GB, dónde bajarlos, el
gotcha del shard-1 de ~10 MB): `references/models-for-v100.md`.

- **A la hora de probar escalones de `--ctx` en la V100, un contenedor de prueba olvidado ocupa la VRAM y hace
  que un ctx que sí cabe parezca OOM.** La matriz de contexto se mide levantando instancias temporales
  (`docker run -d --name rsp-t ... --addr 0.0.0.0:8081 --ctx N`), y cada una DEBE borrarse con `docker rm -f rsp-t`
  antes del siguiente escalón — si una queda viva (`docker ps` la muestra `Up`), se lleva ~31 GB y el `rs-serve`
  de producción recreado con `--ctx 262144` falla con `CUDA_ERROR_OUT_OF_MEMORY` y bucle `Restarting (1)`.
  Señal real: `nvidia-smi --query-compute-apps` (proceso `./rustingstrata` huérfano con ~31 GB = el contenedor de
  prueba, no la producción). Antes de concluir "el ctx no entra", comprueba que no queda un contenedor de prueba
  vivo y borra el que haya.

- **`cuda device 0: ... sm_70 (Volta)` en el log NO es un error de carga** — es el encabezado normal de la
  compilación de kernels NVRTC (la primera carga de un modelo tarda ~50 s compilando antes del `plan:`). Un
  probe/script que engulle esa línea como fallo (grep `error|cuda` y borra el contenedor) da falsos negativos a
  mitad de carga. Espera al `plan:` y `loaded <model>` (timeout generoso, 4-5 min para un GGUF de 84 GB) antes de
  declarar que no carga.

- **`lsscsi` es la primera pista cuando un disco "murió" pero es USB:** si el usuario lo "rearranca" y el device
  cambia de nombre (sdb→sde), la causa no es silicio sino caída del bus USB; recovery en la referencia de
  homelab-system-troubleshooting. Un contenedor cuyo modelo vive en el disco caído se queda bloqueado en estado
  **D** (uninterruptible I/O) leyendo el GGUF sin avance (`read_bytes` congelado) — no matar el contenedor, remontar
  el disco primero.
- **Un disco USB desenchufado/re-enchufado NO siempre re-monta bien: deja un MOUNT STALE.** (mantener texto abajo)
- **Cargar un GGUF desde un disco USB (ASM246X) mientras `aria2` escribe en el MISMO disco mata el
  loader con SIGKILL 137 en `Loading model...` SIN entrada OOM en dmesg** — es asfixia de I/O del
  disco (se lee el GGUF y se escribe la descarga a la vez), no falta de RAM (61 GiB libres y aún así
  137). Señales: log congelado en el spinner, CPU ~5%, tamaño del log sin crecer. Fix: copiar el
  GGUF al NVMe (rsync, verificar bytes) o esperar a que termine la descarga antes de cargar/probar;
  `-ngl N` parcial en llama-cli no elude el problema si el disco sigue saturado.
- **Un binario de llama.cpp puede tener la arquitectura nueva pero NO el pre-tokenizer → 'unknown
  pre-tokenizer type' al cargar.** Verificar que el build soporta la arch DE VERDAD antes de probar
  un modelo nuevo: `strings libllama.so | grep qwen4` debe contener el pre-tokenizer (p.ej. `qwen4`),
  no solo el nombre del grafo (`llama_model_qwen4exp` existe en builds viejos que luego fallan al
  cargar el GGUF). Un GGUF que carga pero genera ruido también puede ser un build que "ignora" la
  capa nueva — el corte CPU del MODELO no sirve si el build no la soporta; usar llama.cpp master
  recompilado.
- **Tras un reboot, un contenedor con bind a un disco automount puede nacer VACÍO** aunque el disco termine
  montado: el orden real es cron `@reboot` antes que el mount USB se enumere (caja ASM246X tarda; a veces ni
  aparece al primer intento por la fluctuación USB↔TB). `--restart unless-stopped` NO lo arregla—si el bind
  fuente no existe aún, docker arranca igual con /models vacío (server vivo, 0 modelos) o cae exit 255 al
  desenchufar el disco. Solución probada: un script de boot con cron `@reboot` (no necesita sudo, el usuario ya
  está en grupo docker) que (1) hasta 120 s esperando `mountpoint -q /mnt/data` Y `.gguf` bajo
  `/mnt/data/modelos/gguf` — abort limpio con log si no, para NO arrancar un server mudo; (2) espera al daemon
  docker (hasta 60 s); (3) `docker start rs-serve` con ~10 reintentos de 3 s (absorbe la re-negociación USB↔TB).
  Plantilla en ejecución: `~/scripts/rs-serve-boot.sh` (registrado en `crontab -l` como `@reboot`).
- **El modelo carga lazy (~1-2 min el primer request, NVRTC+pesos); para tenerlo en VRAM desde el arranque,
  el boot-script hace WARM-UP tras `docker start rs-serve`**: espera a que :8080 escuche (`curl /v1/models`,
  hasta 120 s) y lanza un request dummy `max_tokens:1` (`content:"ping", model Qwen4-35B-A3B-Q4_K_M-00001-of-00003`)
  que fuerza la carga. Best-effort: si falla, el serve sigue vivo y carga lazy en el primer uso real — nunca
  bloquea el arranque (exit 0 igual). NO hornear `--model` en el CMD para pre-cargar: además de romper el
  listado de varios modelos (ver pitfall CMD mínimo), si el GGUF que referencia se borra el contenedor entra en
  bucle Restarting. El warm-up en el script es la vía que no toca el contenedor.
- Tras un reinicio del host, recrear el contenedor de RS (device mapping del contenedor viejo quedó obsoleto →
  `CUDA_ERROR_INVALID_DEVICE` dentro aunque `nvidia-smi` del host vea la V100). Un `docker run` nuevo con
  `--gpus all` que pase `nvidia-smi` confirma que el driver está bien antes de culpar al contenedor.
     `--gpus all` que pase `nvidia-smi` confirma que el driver está bien antes de culpar al contenedor.
- **Punto de subagente Hermes del perfil default**: `delegation` apunta a rustingstrata con el
  Qwen4-Q4 (`delegation.model` = el id correcto `Qwen4-35B-A3B-Q4_K_M`, SIN sufijo de shard, provider
  rustingstrata :8080, `max_concurrent_children:4`, `compression_threshold_tokens:200000`).
  `delegation.context_length` es un residuo no-reconocido formalmente — Hermes lo ignora y usa el
  ctx del serve; no es clave que doline. Editar con `hermes config set delegation.<key>` (el guard
  del agente bloquea escribir config.yaml a mano por ser security-sensitive).
- Modelo grande a 22 GB residente: no hay segundo modelo simultáneo en la V100 (como ninfer). Para subagentes,
  usar `serve --parallel N` (comparten forward; hasta ~4 slots), NO dos copias con expert-offload — cada token
  mueve ~583 MB de expertos, duplicar copias y volcar a CPU tumba el decode.
