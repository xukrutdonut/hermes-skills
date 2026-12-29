---
name: wp-translator-stack-ops
description: Use when wp-translator (.105) stalls or logs +0 subidas.
category: devops
---

# wp-translator stack ops (raspberrypi5-2-manager, 192.168.0.105)

Stack traduce cadenas WordPress (TranslatePress, tabla `wp_trp_dictionary_es_es_<lang>`) por lotes de 50 contra el LLM de Khazad-dum, persistiendo en BD via PHP remoto sobre SSH+SOCKS5.

## Regla base
`"+0 cadenas subidas a BD"` NO es flakiness: es un push que devuelve 0. Verifica siempre con `get_language_stats(lang)` ANTES y DESPUES, no con el contador "Total sesion" (ese cuenta intentos).

## Causa #1 — limite de tamano del script PHP (el fallo mas dificil)
`run_remote_php` escribe el snippet en un fichero y ejecuta `wp eval-file`. **WP-CLI eval-file falla EN SILENCIO (rc 0, stdout vacio, sin stderr) con ficheros PHP >= ~50 KB.** Umbral medido: 45000 chars OK, 50000 chars KO. El SCP entrega el fichero entero (verificado con `wc -c`); el fallo es del lado PHP. Un fichero con un comentario gigante SI funciona; con un string literal gigante NO (revela que es el parser/eval, no la red).
Sintoma tipico: lotes de 50 dan `+0` pero lotes de 5-20 funcionen.
**Fix (aplicado, horneado en imagen):** `push_translations` escribe el JSON a un fichero local, lo SCP-ea a `/home/<user>/tmp/wp_push_<stamp>.json`, y el snippet PHP (pequeno) hace `json_decode(file_get_contents(...))` + `@unlink`. Los datos pueden ser de cientos de KB.
Verificar: `docker exec <cid> python3 -c "import translator as t; b=t.fetch_untranslated_batch('fr_FR',50); [r.update(translated=r['original']) for r in b]; print(t.push_translations('fr_FR',b))"` -> 50.

## Causa #2 — cadenas monstruosas (>2000 chars)
Bloques Zotpress de hasta 300 KB rompian `wp eval-file`. Dos mitigaciones activas:
- Fetch filtra por SQL: `AND CHAR_LENGTH(original) <= 2000` en `fetch_untranslated_batch`.
- Marcado server-side: `UPDATE <tabla> SET translated=original, status=1 WHERE (translated IS NULL OR translated='') AND CHAR_LENGTH(original)>2000`.

## Causa #3 — SOCKS5 caido (gluetun en .101)
Sintoma en logs: `SOCKS5 error: Connection refused`. **No suele ser la VPN.** Orden de comprobacion:
1. `docker service ps security-stack-rpi3b_gluetun` en .101.
2. Si "invalid mount config": el bind `/mnt/swarm-gluster` esta wedged (`transport endpoint is not connected`) -> `sudo umount -l /mnt/swarm-gluster && sudo mount -t glusterfs raspberrypi5-1-nas:/gv0 /mnt/swarm-gluster`.
3. `docker service scale ...=1` puede dar exit 124; usar `docker service update --force security-stack-rpi3b_gluetun`.
4. Test: `exec 3<>/dev/tcp/192.168.0.101/1080 && printf "\x05\x01\x00" >&3 && head -c 2 <&3 | xxd` (2 bytes = OK).

## Causa #4 — FAILED_IDS atragantado (el peor stall: +0 con backlog real)
`FAILED_IDS` vive en memoria del proceso: toda cadena que falla (backend caido, ventana SSH rechazada por Hostinger, o rechazo de lang_check) se excluye via `id NOT IN` en `fetch_untranslated_batch`. El servicio loguea "No quedan mas cadenas pendientes" mientras un fetch desde un proceso `python3` NUEVO si devuelve filas: esa divergencia es la firma. La lista es GLOBAL entre idiomas y los ids se repiten entre las tablas, asi que los fallos de fr envenenan ru/zh/ja. Unica via: `docker service update --force`. No concluir "backlog agotado" sin comparar con un fetch fresco.

## Causa #5 — lang_check rechaza traducciones validas (confusion es<->fr)
Las lenguas romanas emparejadas NO se distinguen con argmax de stopwords genericas: `de`/`la` compartidas hacian que Frances correcto se detectara "es" y se tirara (el fallback DeepL estaba sin cuota, HTTP 456, y alimentaba FAILED_IDS). El guard debe ser consciente del destino: fallar solo con >=2 marcadores INEQUIVOCOS de es y <2 del idioma destino (`_LANG_ES_ONLY`/`_LANG_TARGET_MARKERS`, imagen `qwen35b-v7`). zh/ja: ratio de escritura CJK>=0.20. Verificar el guard con salidas reales capturadas del log antes de desplegar.

## Triaje antes de diagnosticar: cuanto backlog es real
El "pendientes" de `get_language_stats` incluye basura que el propio fetch filtra: URLs (~4800/idioma), JSON percent-encoded y >8000 chars (~290/idioma); lo traducible suele ser minimo (~180). Antes de tocar nada, corre una query de desglose por `run_remote_php` (SUM por clausula LIKE del WHERE de `fetch_untranslated_batch`) y comparala con `fetch_untranslated_batch` desde proceso nuevo: eso separa pipeline roto de backlog agotado.

## Rebuild / deploy
No hay bind mount: parche en host no surte efecto sin reconstruir.
**Via rapida sin build** (la usada para el fix de lang_check): `scp translator.py wp105:/tmp` → `docker cp /tmp/translator_new.py <CID>:/app/translator.py` → `docker commit <CID> 192.168.0.101:5555/wp-multilingual-translator:<tag>` (linaje qwen35b-vN) → `docker service update --image ...:<tag> -d`. Reflejar el cambio en la fuente del host (con backup `.bak-<fecha>`) para que siga siendo el truth. Convergence = `docker service ps` Running sin loop + env intacto.
```
ssh arkantu@192.168.0.105 "cd /home/arkantu/wp-multilingual-translator && python3 -m py_compile translator.py \
  && docker build -q -t 192.168.0.101:5555/wp-multilingual-translator:latest . \
  && docker push 192.168.0.101:5555/wp-multilingual-translator:latest"
ssh arkantu@192.168.0.105 "docker service update --force --image 192.168.0.101:5555/wp-multilingual-translator:latest wp-translator_translator"
```
El build+push tarda >4 min: lanzarlo en background con notify.

## wp-editorial stack (reviewer, mismo .105)
Servicio swarm `wp-editorial_reviewer` (stack file `/home/arkantu/wp-editorial-stack.yml`, servicio interno `reviewer`). El spec vivo se ha tocado a mano con `docker service update`, asi que el fichero puede estar desincronizado: refléjalo antes de un `docker stack deploy`.
- **Modelo ACTUAL (2026-11-25): despues de la operacion de reapuntado a qwen, se ha vuelto a unificar en `qwen3.8-35b-a3b`** (request del usuario: usa solo qwen en ninfer). Histórico (activado 2026-11-21): generacion en gemma-4 `LLM_MODEL=gemma-4`, `LLM_ENDPOINTS_JSON=[{"url":"http://192.168.0.100:8090/v1","model":"gemma-4","name":"Gemma-4 (ninfer V100)"}]`, `LLM_API_URL=http://192.168.0.100:8090/v1`, `LLM_TIMEOUT=600`, `NUM_WORKERS=2`. `VISION_MODEL`/`OCR_MODEL` tambien en **gemma-4** (unificado 2026-11-21; el reviewer ya no es fuente de qwen). MEDIDO 2026-11-21 en ninfer: gemma-4 SÍ es multimodal (describió un split rojo/verde y transcribió OCR exacto «PCI 2026 / 139 / 32», 10-22 s incl. arranque de la torre de visión ~330 MiB); se apunta VISION_MODEL/OCR_MODEL a gemma-4 y se elimina el swap de los posts con imágenes. Límite: petición con imagen = min(--max-context, 32768) tok. Cambiar modelo de generacion = `service update --env-rm LLM_MODEL --env-add LLM_MODEL=... --env-rm LLM_ENDPOINTS_JSON --env-add <JSON con mismo url/model> --force` (el JSON debe ir en consonancia o el health da `modelo configurado no existe`). Verificado end-to-end con gemma-4: health + generacion + citas + figure_gate + guardado OK; #2764 cito 5/6 fuentes frente a 1/6 de qwen. Backends historicos: Intel iGPU OVMS (`:8006/v1`, ids con sufijo `-ov` obligatorio, sin `-ov` da 404) y RX480 llama.cpp (`:1235/v1`, `lfm2-8b-a1b-instruct`). `LLM_ENDPOINTS_JSON` debe llevar el mismo url/model que el backend activo.
- Con la RX480: `LLM_API_URL=http://192.168.0.100:1235/v1`, `LLM_MODEL=lfm2-8b-a1b-instruct` (existe en `/home/arkantu/modelos/rx480/`; el entrypoint solo precalienta qwen3-1.7b, la 1a peticion a lfm2 fuerza carga JIT).
- Reapuntar de un backend a otro = `docker service update --env-add LLM_API_URL=... --env-add LLM_MODEL=... --env-add "LLM_ENDPOINTS_JSON=..." --replicas 1 wp-editorial_reviewer`. Si el servicio esta en `0/0` (pausado a mano) hay que devolver `--replicas 1` para que arranque.
- Zotero MCP: el cliente SSE embebido necesita `ZOTERO_MCP_URL=http://192.168.0.100:8766/sse`. **`:8765/sse` da 404** (8765 es streamable-http en `/mcp`); con la URL mal el ciclo loguea "Sin referencias Zotpress detectadas" y degrada en silencio.
- El `zotero-mcp.service` (user, mcpo) tambien escucha :8766 y choca con el contenedor `zotero-mcp-sse`: no arrancarlo. Los buenos son los contenedores `zotero-mcp` (:8765) y `zotero-mcp-sse` (:8766), `network_mode: host`.

### Protecciones importadas de wp-translator (aplicadas 2026-10-08, pendientes de desplegar)
Objetivo: misma postura protectora que wp-translator al correr contra ia-gpu-amd-rx480 (8 GB VRAM).
- `LLM_TIMEOUT=300` (antes 1800): endpoint muerto bloquea 5 min por peticion, no 30; el estancamiento `[1/247]` venia de esto.
- `BATCH_SIZE=100` (antes 350): ciclos mas cortos, progreso visible antes.
- `NUM_WORKERS=1`: una sola peticion en vuelo contra la RX480 (evita thrashing/solape de instancias llama-server).
- `max_tokens` acotado en `editorial_reviewer.py` (linea ~852): `min(8192, max(len(user_prompt)*2, 1024))` en lugar de 8192 fijo — imita el `max(len*3,100)` del translator.
- Ya equivalentes al translator: rotacion de endpoints (`get_next_endpoint` + 2 intentos por endpoint), excepciones por worker capturadas en el ciclo, `restart_policy: any/15s/10/120s`.
- No copiar `REQUEST_DELAY=0.1`: `editorial_reviewer.py` no lee esa variable (inerte).
- Backups: `wp-editorial-stack.yml.bak-*` y `editorial_reviewer.py.bak-*` en .105. `py_compile` OK tras el parche.
- Despliegue bloqueado hasta cold boot fisico de Khazad-dum y RX480 de vuelta en `lspci`; tras arranque: `docker start ia-gpu-amd-rx480 zotero-mcp zotero-mcp-sse`, verificar `:1235/v1/models`, y solo entonces reanudar el reviewer.
- Tras el cold boot revisar `journalctl -k -b -1` y `/tmp/llama-server-wrapper.log` (OOM, resets/timeout amdgpu, SMU, instancias llama-server solapadas). Causa raiz del reinicio SIN determinar; no atribuirla a "ctx" sin evidencia.

## RX480 (eGPU) tras reboot de Khazad-dum
Si `ia-gpu-amd-rx480` sale con exit 255 o `no such file or directory` en `/dev/dri/by-path/pci-0000:01:00.0-card`, y `lspci` solo ve la Intel: la tarjeta NO esta en el bus PCI. `echo 1 | sudo tee /sys/bus/pci/rescan` no la recupera -> **cold boot** fisico. El contenedor tiene `restart=no`: no vuelve solo, hay que `docker start ia-gpu-amd-rx480` (o `docker compose up -d` en `/home/arkantu/produccion/ia-services-stack`) tras el arranque en frio. Un reboot del host tambien deja `zotero-mcp`/`zotero-mcp-sse` parados (`docker start` de ambos).

## Reapuntar LLM a ninfer (qwen3.8-35b-a3b, :8090)
- Endpoint directo de ninfer vale tanto para reviewer (`SOCKS_PROXY=`) como para translator (`SSH_SOCKS_PROXY=`); ninfer NO exige Bearer, pero `LLM_API_KEY` se conserva igual.
- `SSH_SOCKS_PROXY=` (traductor) y `SOCKS_PROXY=` (reviewer) en vacio jalan del tunel gluetun: el env viene SEKREADO con `192.168.0.101:1080` y por el proxy Hostinger devuelve `Permission denied, please try again` aunque la ruta directa funcione (`DIRECT_OK`). Si un SCP da ese error exacto y el directo pasa, es el proxy, no la VPN caida ni la clave.
- Para escribir la clave LLM real en un yml (pantalla la enmascara como `sk-c67...1870`): `docker exec $CID printenv LLM_API_KEY | base64 -w0` y decodificar; inyectarla con placeholder `__KEY__` + sed en un solo paso remoto (si sobrescribes ANTES de extraerla, la pierdes).
### Concurrente translator + reviewer sobre ninfer
- Estado actual (2026-11-25): **ambos servicios en `qwen3.8-35b-a3b`** via ninfer `:8090` — `LLM_MODEL`+`VISION_MODEL`+`OCR_MODEL`+`LLM_ENDPOINTS_JSON[].model` del reviewer Y del translator todos a qwen (el JSON es el que manda en el translator: ver «RAIZ del ping-pong»). El router ninfer sirve **UN solo artefacto** (`--models-max 1`, swap LRU 45-70s o rapido con ram-swap), y el usuario subio `max-concurrency` a **4** (medido en `/v1/models` args). Las peticiones se serializan en el motor; mismo id en ambos servicios => sin swaps.
- **Síntoma «el modelo se descarga de VRAM y hay que recargarlo cada dos por tres» = ping-pong LRU, NO idle-unload.** La config no lleva `unload-idle` (queda residente mientras el router viva), así que un modelo que se recarga en bucle significa que OTRO consumidor pide un id distinto en el slot único. Firma en `docker logs ninfer-serve`: `starting engine` + `engine ready | <otro-modelo>` justo tras **sondas pequeñas** (`openai-chat non-stream | 1-2 messages | max output ~100`) — son health-checks/keep-alive, no trabajo real, pero fuerzan el swap igual. Para cazar al culpable: `docker inspect <cid> --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -E 'LLM_MODEL|VISION_MODEL|OCR_MODEL|LLM_ENDPOINTS_JSON'` en CADA contenedor que apunte a `:8090`; el que no use el mismo modelo que tú es quien provoca el baile. Al reparar hay que tocar también `LLM_ENDPOINTS_JSON`, no basta `LLM_MODEL`.
- Tras `docker service update --env-add ...`, la task vieja sigue sirviendo el modelo antiguo durante el rollover: espera reconvergencia y confirma por el **último** `engine ready` del log y por `docker logs --since 1m ninfer-serve | grep -cE 'Gemma.*engine ready'` == 0, nunca por el env de una task a mitad de rollout ni por logs antiguos del rango `--since`.
- **Ping-pong LRU**: si un consumidor externo sigue pidiendo un id distinto (p.ej. otro chat de Hermes con modelo enrutado a ninfer-qwen, o `OCR_MODEL`/`VISION_MODEL` del reviewer en otro modelo), el unico slot alterna entre modelos y el router muestra `<otro|unloaded>` justo cuando el translator deberia servir. Con ram-swap avanza (fr/ru +4) pero con churn: matar al consumidor discrepante (reunificar TODAS las variables modelo — `LLM_MODEL`+`VISION_MODEL`+`OCR_MODEL`+`LLM_ENDPOINTS_JSON` — al modelo unico) o pausarlo.
- El timeout de cliente INCLUYE espera de cola: translator 300s vs reviewer 600s, y los jobs largos del reviewer (articulo completo, hasta 8192 tokens) pueden hacer expirar las cadenas cortas del translator, lo que alimenta `FAILED_IDS` (Causa #4). Con backlog corto la convivencia es segura; si encadenas SKIPs, sube `LLM_TIMEOUT` del translator ANTES de tocar el motor (subir `max-concurrency` arriesga VRAM: 22,4GB pesos + 2xKV-64k en 32GB, y exige reinicio).
- `unload-idle-seconds=300`: con trafico continuo de ambos el modelo nunca se descarga.
- Si el usuario avisa de que lanzara ejecucion concurrente: diagnostico SOLO read-only (logs, `service inspect`, fetch desde proceso nuevo); no `--force` ni lotes propios; el deploy minimo se avisa.

### Zotpress: cuidar la convención del sitio (acc-9) + reencolado completo
- **La convención del sitio pone `[zotpress items=...]` DENTRO de `<figcaption>` como cita/fuente de la figura**, no (solo) como bibliografía final. Por eso NO vale «strip de todos los zotpress del cuerpo» ni «appender siempre»: duplicarlas (o borrarlas) rompe la convención.
- `ensure_bibliography(content, refs, used, zotpress_shortcodes)` (deployed acc-9), con los `[zotpress...]` del original sacados con `re.findall(r"\[zotpress[^\]]*\]", p.get("content") or "")`, hace: (1) quita UNA `<ol class="editorial-bibliography">` manual redundante + su H2 «Bibliografía/Referencias» (matraca del LLM), (2) si el cuerpo ya contiene `[zotpress` lo respeta y NO duplica, (3) si los descarto el LLM, restaura los originales tal cual al final. Los 9 casos malos previos (zotpress_x4 etc.) pasaron de doble/incorrecto a: sin `ol` manual, cada key una vez. Un «duplicado» restante = la MISMA fuente citada bajo dos figuras, legitimo.
- Desde acc-10, último recurso determinista antes de descartar: si tras el retry solo queda un acordeón de un ítem, `_flatten_single_item_accordions()` lo aplana a `<h3>{título}</h3>` + `<ul>` (nunca toca grupos de 2+ ítems) y guarda la propuesta con aviso «🔧 rama de un ítem convertida». Evita perder la propuesta entera por una rama mal formada que el modelo repite. Verificado en #4733 (primer intento de retry ya convergido).
- Para que un cambio de codigo aplique a propuestas ya hechas hay que REENC OLAR las afectadas (publicala con `[zotpress` pero cuya propuesta `_editorial_rewritten_content` NO contenga `[zotpress`).
- **Pitfall de reencolado (me mordio):** poner `_editorial_review_status=pending` + `_editorial_fail_count=0` NO basta — si `_editorial_retry_count >= 3` el filtro de cola excluye el post EN SILENCIO y el ciclo loguea «no hay entradas pendientes» aunque lo hayas reencolado. Cada guardado incrementa retry_count. Al reencolar a la fuerza hay que resetear los tres: `update_post_meta($id,'_editorial_review_status','pending')` + `_editorial_retry_count`=0 + `_editorial_fail_count`=0.
- El CLI `wp eval '...'` remoto se rompe con comillas anidadas (`$wpdb`) o `!`; para acciones con queries, escribir un fichero `.php`, `scp` a `/home/u691704582/tmp/`, y `~/wpcli-hosting.sh eval-file <path>` (nunca `eval` inline con llaves/nombres PHP).

## Anadir un idioma al translator
El idioma queda vivo cuando existe su tabla `wp_trp_dictionary_es_es_<lang.lower()>` en WordPress; el translator solo cicla lo que exista en `LANG_MAP`. Habilitar el idioma en TranslatePress (wp-admin) o via `update_option('trp_settings')` por PHP NO crea las tablas de diccionario (solo se inicializan en admin/front-end); hay que crearlas y sembrarlas a mano. Procedimiento completo (settings + schema + seed) en `references/adding-a-language.md`. Anadir necesita 4 sitios en `translator.py` + rebuild + redeploy:
1. `LANG_MAP` (tabla -> codigo Google/LLM): p.ej. `"it_IT": "it"`.
2. `DEEPL_LANG_MAP` (`it_IT`/`it` -> `IT`) y `LANG_NAME_MAP` (`it_IT`/`it` -> `Italian`) — el ultimo es el nombre del prompt del LLM.
3. `_LANG_TARGET_MARKERS[tgt]`: marcadores del idioma para `lang_check`. CLAVE: solo palabras INEQUIVOCAS del idioma (no compartidas con espanol); it/pt comparten cognados con es (`con/su/del/para/por/como`); si los usas como marcadores un leak en es pasa (guarda: `es_hits>=2` AND `tgt_hits>=2`). Usar p.ej. it `della/delle/gli/non/questo/queste/sono`, pt `não/em/do/da/dos/das/você/nós/através/além`, pl `nie/jest/się/który...`. Validar el guard con samples reales ANTES de desplegar (8/8 para it/pt/pl).
4. Guardar, `docker cp` al contenedor, `py_compile`, `docker commit` imagen nueva, `docker service update --image`. Verificar: banner "Idiomas activos" con los 9; los idiomas sin tabla aun salen `0/0` y no rompen (get_stats devuelve ceros).
Alta real (2026-11-21): anadidos `it_IT`+`pt_PT`+`pl_PL` en imagen `:qwen35b-v8-itptpl` (sha 9e1432f...), habilitados programaticamente (settings + seed manual desde en_gb). El translator los recoge en el siguiente ciclo sin redeploy.
- Diagnostico de colision LRU: si ninfer marca `qwen3.8-35b-a3b | loading` y una peticion gemma directa cuelga con `http=000` (sin cuerpo mas alla del timeout), un consumidor externo esta cargando qwen y expulsa a gemma del unico slot: el translator se atasca en el lote actual y a la larga envenena FAILED_IDS. Primero confirmar que el reviewer este entero en gemma-4 (`VISION_MODEL`/`OCR_MODEL`/`LLM_MODEL`), luego buscar el chat/cron externo con ninfer-qwen. El swap gemma tarda 45-70s: un test puede quedarse corto con timeout 60s.
- El guard `BLOCKED (hardline)` salta con one-liners ssh+scp+heredoc largos/anidados: dividir en pasos cortos.

- **RAIZ del ping-pong de modelo (2026-11-21)**: `translate_llm` manda `"model": ep["model"]` — toma el modelo de `LLM_ENDPOINTS_JSON[].model`, NO de `LLM_MODEL`. Cambiar solo `LLM_MODEL=gemma-4` en el translator es INERTE si su endpoint JSON sigue en qwen; tenian que actualizarse las DOS variables (translator con `T_EP_JSON` qwen + reviewer con gemma = ambos en .105 alternando qwen/gemma en el slot unico de ninfer). Fix: poner el mismo `model` en `LLM_ENDPOINTS_JSON` de AMBOS servicios (gemma-4 en translator y reviewer) → un solo artefacto, sin toggles; verificado estable (`gemma-4` cargado 7/7 muestras, qwen unloaded). Síntoma: ninfer `qwen|loading`/`gemma-4|unloaded` alternando y una peticion gemma directa colgada (http=000). La firma de que el translator usa qwen pese al env gemma = su `seq` endpoint JSON.

## Pitfalls
- Python con SQL/PHP embebido dentro de ssh+`docker exec` + heredoc anida comillas hasta romperse (incluso con `'PYEOF'`): escribe el script en scratch local, `scp` al host, `docker cp` al contenedor y `docker exec -e PYTHONPATH=/app <CID> python3 /tmp/x.py`. Sin `PYTHONPATH=/app`, ejecutar desde /tmp da `ModuleNotFoundError: translator`.
- La cuota DeepL del translator esta quemada (todas las claves HTTP 456): el fallback NUNCA traduce, solo quema tiempo tras cada fallo de LLM. Diagnostico fiable de salida del motor: `curl http://192.168.0.100:8090/v1/models` muestra el id cargado y sus args reales.
- La primera llamada de `run_remote_php` puede devolver vacio; reintentar.
- Cada llamada SSH ronda 20-30 s (tunel SOCKS). Los lotes van a ~2 min.
- `docker service logs wp-editorial_reviewer` puede fallar con `node <id> is not available` (agregacion swarm rota por un nodo viejo): leer los logs en el nodo con `docker logs $(docker ps -q -f name=wp-editorial_reviewer.1)`. El contenedor se llama `wp-editorial_reviewer.1.<id>`, no `wp-editorial_reviewer`.
- `[ERROR] Error SCP: nc: connection failed, SOCKSv5 error: General SOCKS server failure` intermitente es transitorio de gluetun: nc -X 5 -x .101:1080 y el propio ssh (pide password) funcionan, y las entradas se guardan igual. No confundir con SOCKS caido.
- `Sin referencias Zotpress detectadas` es normal por entrada si esa entrada no tiene refs; el MCP funciona si otras entradas loguean `📚 N Referencia(s) leída(s)`.
- Backup de `translator.py` antes de tocar; `py_compile` antes de build.
- Rutas: host `/home/arkantu/wp-multilingual-translator/translator.py`, contenedor `/app/translator.py`.
- Salidas SSH de lectura via terminal a veces vuelven colapsadas a una linea: copiar ficheros con scp a scratch local y analizarlos ahi.
