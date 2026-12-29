# Tool calling con modelos pequenos + MCP Zotero en LM Studio 0.4.x (medido 2026-10-27)

## Sintoma
Qwen3-1.7B hace tool calling pero tarda ~130 s por llamada; Qwen3-0.6B "no da respuestas validas";
Llama-3.2-1B lanza error.

## Causa raiz de la lentitud: el contexto (29440), no el numero de slots
El motor arrancaba con `--ctx-size 29282` y `--parallel 4` (defaults del preset de la app).
Aislando variables sobre la **misma instancia** (mismas 3 tools, mismo prompt de 1278 tok), con ctx 8192
y parallel 4 el prefill sube a ~230 tok/s y la tool call baja a 6,3 s: el factor dominante es el **contexto**,
no el parallel. Bajar parallel 4 -> 1 aporta otro ~1,6x. Medido en iGPU Arc (Core Ultra 9 285H):

| config | prompt | 1 tool call | prefill |
|---|---|---|---|
| ctx 29440 + parallel 4 + thinking ON (9 tools) | 2889 | 130 s | 49 tok/s |
| ctx 8192 + parallel 4 + /no_think (3 tools) | 1278 | 6,3 s | ~230 tok/s |
| ctx 8192 + parallel 1 + /no_think (3 tools) | 1278 | **3,9 s** | ~330-470 tok/s |
| ctx 8192 + parallel 4, sin /no_think (3 tools) | 1278 | 19,2 s | — (235 tok de salida) |

Decode con ctx 8192 y parallel 1: 32-36 tok/s. Repeticion del mismo turno (prefijo cacheado): 3,9 -> 2,3 s.
Fix: `lms load <modelo> --gpu max --context-length 8192 --parallel 1 --identifier zotero-fast -y`
(script ~/bin/lms-zotero-fast). En la GUI: ctx 8192, GPU offload max, parallel 1.
Ojo: si la GUI recarga el modelo (chat abierto), se lleva por delante la instancia del CLI y vuelve a su
propia config (se ve en `lms ps`: la columna PARALLEL vuelve a 4). El ctx si se queda.

## Causa raiz de "no da respuestas validas": el thinking ON
Qwen3 es hibrido: sin flag, la plantilla emite ` thinking` y el modelo gasta 300-1500 chars de CoT.
Con `max_tokens` bajo eso consume el presupuesto **antes** de emitir el tool call -> respuesta vacia/rota
(observado en 1.7B: 250 tokens de razonamiento, 0 tool_calls).
Fix: `/no_think` al final del system prompt. **`chat_template_kwargs: {enable_thinking:false}` NO funciona**
en LM Studio 0.4.26 (verificado: sigue razonando). El soft switch `/no_think` si.

## Por que falla Llama-3.2-1B
Plantilla nativa `<|python_tag|>` + JSON; a 1B alucina argumentos: `"use_pdf_extraction": "false"` (string,
no bool) y `item_key` inventado ("TDAH en ninos ejecutivo" en vez de una clave de 8 chars) -> el MCP devuelve
error. Con 9 tools ademas mete texto como contenido y ningun tool_call. No merece la pena arreglarlo.

## Qwen3-0.6B: si funciona, pero solo recupera
Con `/no_think` + 3 tools emite tool call valido en 2,1 s, pero en el turno 2 copia el output del MCP
en vez de sintetizar. Util para retrieval puro; para redactar usar 1.7B.

## Dimensionar el prompt de tools
9 tools Zotero = 2889 tok de prompt; 3 tools (search_items, get_item_metadata, get_collection_items)
= 1278 tok. A 469 tok/s eso son 6,2 s vs 2,7 s en frio; despues el prefijo estable se cachea
(repeticion: 3,9 s -> 2,3 s). Desactivar en LM Studio las tools que no se usen.

## Pitfall de parsing MCP
El servidor MCP responde por SSE con **varios eventos** (primero `notifications/message`, luego el resultado).
Quedarse con la primera linea `data:` devuelve la notificacion y se pierde `result`.
Hay que recorrer todos los eventos y filtrar por `id`.

## Bucle infinito de tool calls (2026-10-27, chat real en la GUI)
Sintoma: la respuesta no llega nunca y el servidor registra `E srv send_error: task id = N, error:
request (24078 tokens) exceeds the available context size (8192 tokens)` (31 veces en un chat).

Diagnostico real: **no es la conexion MCP** (el proxy :8767 respondia al instante). Es el modelo.
Con el titulo "If Not Angelman, What Is It?" el 1.7B anadia por su cuenta `tag: ["angelman-like"]`
a cada busqueda. En la biblioteca hay articulos con el titulo (key FB2TX94T, tags `por leer`/`_tablet`)
pero **ninguno** con ese tag -> `No items found ... with tags: 'angelman-like'` -> reintenta la misma
llamada subiendo `limit` (50 -> 40000 -> 163840000) e inventando `item_key: "123456789"`.
Cada reintento mete ~250 tok (CoT + resultado) al historial: 19883 -> 24584 tok -> ctx 8192 lo rechaza.

Regla: un bucle de 1.7B casi siempre es **un argumento inventado que devuelve 0 resultados**.
Antes de tocar el MCP, reproducir la llamada a mano contra el servidor y mirar los argumentos.

### Fix verificado: system prompt con plan cerrado
Enumerar el plan y prohibir la repeticion corta el bucle en seco (2 llamadas + respuesta final):

```
PLAN OBLIGATORIO (maximo 2 llamadas en total):
1) una sola llamada a zotero_search_items con el termino del usuario;
2) como mucho una llamada a zotero_get_item_metadata del articulo mas relevante;
y ENTONCES escribe la revision. Nunca repitas una llamada ya hecha.
Si ya has visto dos articulos con resumen, escribe la respuesta AHORA sin llamar ninguna herramienta.
/no_think
```

Medido con ese prompt (ctx 16384, parallel 1, 3 tools): 2 tool calls y respuesta final en 19,6-35,5 s
(la mayor parte es el decode de la revision, ~30 tok/s). Sin el plan: bucle indefinido.
Tambien conviene `max_tokens` 800: las revisiones se truncaban con 300.

Corolario de dimensionado: ctx 8192 sirve para una tool call suelta, **no** para un chat de agente
(cada par llamada+resultado ronda 250-1500 tok). Usar 16384 como minimo y empezar chat nuevo si el
historial ya supera el ctx: el chat queda envenenado y LM Studio no lo recorta solo.

# Diagnostico "el modelo no ejecuta / entra en bucle" (medido 2026-11-07, Qwen3.6-35B-A3B-MTP + V100)

## 1. nano-fs-tools NO tiene shell
`mcp/nano-fs-tools` (:8096, contenedor, monta ~/workspace -> /workspace) expone solo plan_*,
audit_plan, subagent_task, read_file, write_file, edit_file, list_dir, create_dir, delete_file,
delete_dir, move_file, file_info. El `import subprocess` de su app.py esta sin usar. Pedirle bash
devuelve texto o scripts, nunca ejecucion.
El shell es `mcp/openterminal` (:8004, systemd de usuario, corre en el HOST): `execute_command`.
Verificar siempre con `tools/list` por SSE antes de culpar al modelo; el razonamiento del modelo
delata la causa ("I do not have a direct 'run bash command' tool... I have: search_web, plan_*...").

## 2. Sin ejecutor, el modelo entra en "fabrica de scripts"
Con file tools pero sin shell, el bucle no es de repeticion: escribe 10-20 scripts que envuelven al
anterior (baseline -> optimize -> run_all -> setup_and_run -> safe_run -> execute_workflow). Cada
write_file "tiene exito", asi que nada lo corta. Sintoma en disco: ficheros root:root nuevos en el
workspace cada 5-10 s. Parar = descargar el modelo (unload+load).

## 3. Bucle de reintentos por contexto (log del servidor)
`E srv send_error: task id = N, error: request (16556 tokens) exceeds the available context size (8192)`
repetido 50 veces, subiendo ~299 tok cada 1,7 s: cada reintento reenvia el turno fallido. Mira
`~/.lmstudio/server-logs/<año-mes>/<fecha>.N.log` antes de tocar el modelo.
Arreglo: `lms load <modelo> --context-length 32768 --parallel 1 --gpu max -y` (parallel 4 multiplica el bucle).

## 4. La seleccion de MCP es POR CHAT, no global
Vive en el JSON de la conversacion (`~/.lmstudio/conversations/<id>.conversation.json`, campo `plugins`).
Un chat nuevo hereda lo que elijas en el selector; para que no vuelva a caer en un servidor sin shell:
`chat.pinnedPlugins: ["mcp/openterminal", "mcp/searxng"]` en `~/.lmstudio/settings.json`, o quitar el
servidor de `~/.lmstudio/mcp.json`.

## 5. Ojo con skipToolConfirmationPatterns
Un `mcp/<srv>:*` ahi (o un "Allow always" en la GUI) quita el freno humano: medido 46 execute_command
seguidos sin una sola confirmacion. Dejar solo las tools de lectura.

## 6. Editar la config de LM Studio: hay que cerrar la app antes
lm-studio **ignora SIGTERM** (sigue vivo tras 20 s). Cerrar con `kill -INT <pid del proceso
/opt/LM-Studio/lm-studio --disable-gpu-compositing>` y, si no cae, `kill -KILL`. Relanzar:
`DISPLAY=:0 WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR=/run/user/1000 setsid /opt/LM-Studio/lm-studio --disable-gpu-compositing`.
Si editas settings.json/mcp.json con la app viva, los reescribe al salir. Verificar que releyo mcp.json
con `~/.lmstudio/.internal/last-synced-mcp-state.json`. Los clientes MCP se conectan al abrir un chat,
asi que tras reiniciar no aparecen en el log hasta que uses uno.

## 7. max_tokens: 1200 como minimo (reasoning_tokens)
Qwen3.6-35B-A3B gasta 550-800 `reasoning_tokens` antes del tool call. Con `max_tokens: 600` la respuesta
llega con `finish_reason=length`, `content` vacio y **cero tool_calls** (parece que el modelo no sabe
llamar tools). `/no_think` y `chat_template_kwargs:{enable_thinking:false}` NO lo desactivan via API.
El razonamiento viene en `message.reasoning_content`, no en `content`.

## 8. Prueba e2e sin GUI (esto si valida el conjunto)
Enviar a `http://127.0.0.1:1234/v1/chat/completions` un tools=[execute_command] + system prompt con
"PLAN OBLIGATORIO (maximo N llamadas)", ejecutar las tool_calls devueltas contra el MCP por SSE y
devolver los resultados como role=tool. Verificado 2026-11-07: 4 llamadas y respuesta final, sin bucle.
