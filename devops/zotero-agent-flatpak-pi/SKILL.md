---
name: zotero-agent-flatpak-pi
description: Fix Zotero flatpak when pi/node are missing in the sandbox.
---

# Zotero Agent + Pi inside the Zotero flatpak

Zotero desktop here is the flatpak `org.zotero.Zotero`. Two independent failures look like "Zotero is hung" or "the agent can't start":

## 0. Doble Zotero: el tarball nativo se queda el perfil y el flatpak sale en 243 ms

Sintoma: al abrir el icono no pasa nada o aparece un error, y en `journalctl --user` se ve
`app-flatpak-org.zotero.Zotero.scope: Consumed 154ms CPU time` — el flatpak arranca y muere
enseguida. No es el sandbox: **ya hay otra instancia con el perfil bloqueado**.

Aqui convive `zotero-native.service` (`~/.config/systemd/user/`, tarball en
`~/zotero-app`, API :23119) con el flatpak `org.zotero.Zotero`. Ambos usan el MISMO perfil
(`~/.zotero/zotero/<id>.default`), asi que el segundo en arrancar detecta el lock, hace
handoff por D-Bus y se cierra. El nativo puede quedar **vivo 2 dias, sin ventana visible y
con el lock tomado** — desde fuera parece "Zotero roto".

Diagnostico: `cat ~/.zotero/zotero/<perfil>/lock` (symlink `127.0.1.1:+<pid>`), comparar ese
pid con `pgrep -af zotero-bin` y mirar el `etime`. Si el pid del lock no tiene ventana,
es fantasma.

Arreglo: `systemctl --user disable --now zotero-native.service` (o matar el pid del lock),
borrar `lock` y `.parentlock`, y lanzar el flatpak como proceso rastreado. El flatpak sirve
la misma API local :23119 (`/api/users/0/items` -> 200) y usa `~/Zotero` como dataDir, asi
que no se pierde nada. Verificar sin ventana: el proceso `zotero-bin -app` con un fd de
wayland abierto, `~/Zotero/zotero.sqlite-wal` cambiando de mtime y la API a 200.

## 1. The app never starts (bwrap error)

Symptom: `journalctl --user | grep zotero` shows
`bwrap: Can't bind mount /mnt on /mnt: Unable to apply mount flags: remount "/newroot/mnt/pi-gpu/ssd": No such device`, then nothing. A dead autofs/sshfs under `/mnt` poisons the sandbox's `/mnt` remount, so **every** flatpak launch fails, not just Zotero.

Fix (mounts are `noauto,nofail` in fstab, so dropping them until the NAS host is back is safe):

```
sudo systemctl stop /mnt/pi-gpu/ssd
sudo systemctl reset-failed /mnt/pi-gpu/ssd
sudo umount -l /mnt/pi-gpu/ssd
findmnt -l | grep -i pi-gpu   # must print nothing
```

Also clear the stale profile lock before relaunching, or Zotero exits with "already running":
`rm -f ~/.zotero/zotero/<profile>/lock ~/.zotero/zotero/<profile>/.parentlock`
(a `lock` symlink pointing at `127.0.1.1:+5` with no `zotero-bin` process = stale).

Launch it as a tracked background process (never `setsid`/`nohup`):
`env WAYLAND_DISPLAY=wayland-0 DISPLAY=:0 XDG_RUNTIME_DIR=/run/user/1000 flatpak run org.zotero.Zotero` with `background=true`, then verify `pgrep -f 'zotero-bin -app'` and that `~/Zotero/zotero.sqlite-wal` mtime moves.

## 2. "Could not start pi: executable not found" / "couldn't read pi config"

The plugin is an XPI (`~/.zotero/zotero/<profile>/extensions/chat@zotero-mcp.xpi`) that installs `pi-acp` into `<profile>/zotero-chat/bridges/node_modules` and then spawns, per chat, `node .../pi-acp/dist/index.js`, which in turn spawns `pi --mode rpc --no-themes`. The Zotero runtime contains **no node and no npm**, and host `/usr/bin/pi` is not visible inside the sandbox (`/usr` is the runtime's). So both the bridge and pi are unreachable even though everything works from a host shell.

Do NOT fix this with `flatpak-spawn --host` wrappers: `flatpak-spawn` is only present in the top-level sandbox process and disappears for children spawned by node (`sh: flatpak-spawn: not found`), so the bridge dies with EPIPE.

Install node + pi *inside the home directory*, which the sandbox already shares (`filesystems=home`):

```
mkdir -p ~/.local/node/bin && cp /usr/bin/node ~/.local/node/bin/node   # host glibc is new enough for the runtime
/usr/bin/npm install -g --prefix ~/.local --allow-scripts=@google/genai,protobufjs,koffi @earendil-works/pi-coding-agent@1.4.0
mkdir -p ~/.local/lib/node_modules && cp -r /usr/lib/node_modules/npm ~/.local/lib/node_modules/npm
ln -sf ~/.local/node/bin/node ~/.local/bin/node
ln -sf ~/.local/lib/node_modules/npm/bin/npm-cli.js ~/.local/bin/npm
flatpak override --user --env=PATH=$HOME/.local/node/bin:$HOME/.local/bin:/app/bin:/usr/bin org.zotero.Zotero
```

Keep `/app/bin` and `/usr/bin` in the PATH value verbatim — the override replaces the whole PATH. `pi` then resolves in the sandbox with no bus permission (`org.freedesktop.Flatpak=none` stays). Env overrides only apply to new processes: `flatpak kill org.zotero.Zotero` and relaunch.

Verify inside the sandbox, not on the host:

```
flatpak run --command=sh org.zotero.Zotero -c 'node --version; pi --version; pi -p "Responde solo: OK" --model lm-studio/qwen3-4b-instruct-2507'
```

Then exercise the real code path with `scripts/acp_probe.mjs` (initialize + session/new on the installed bridge); it must print the model list (`ollama-cloud/...`, `lm-studio/...`, `openvino-arc/...`). Models come from `~/.pi/agent/models.json`, so any provider added there shows up in the plugin's selector after reopening the panel.

## 3b. LFM2 models: tool calling in the agent panel

LFM2 MoE models **do** emit native `tool_calls` through OVMS + pi. Both verified end to end in `PI_CODING_AGENT_DIR=/home/arkantu/.pi/zotero-agent` with `--no-session --mode json` (`rawStopReason: tool_calls`, bash ran, answer came back from real `zotero-cli` output):

- `LFM2-24B-A2B-int4-ov` — ~25 tok/s decode, best tool discipline, current default.
- `LFM2.5-8B-A1B-int4-ov` — ~30 tok/s, works too; keep as the fast option.

Prerequisites, all three required:
1. `graph.pbtxt` of each model carries `tool_parser: "lfm2"` + `reasoning_parser: "lfm2"` (OVMS 2026.4 auto-detects, but pin it). The graph is only parsed at container start: `POST /v1/config/reload` does not re-read it.
2. The model must exist in the `ovms-model` master `~/.modelos/.openvino-ir/config.all-models.json`; otherwise `ovms-model only <model>` fails with `no existe en el máster`.
3. Only one LLM at a time in `config.json` (a third model ⇒ i915 GPU HANG). Embeddings alongside are fine.

Diagnostic order that works — do not touch OVMS before step 3:
1. Minimal client straight at `:8006/v3/chat/completions` with `tools` and a long agent-style system prompt. `finish_reason=tool_calls` ⇒ model + parser are fine.
2. `pi -p --provider … --model … --no-session --mode json "<task>"` in the agent dir; parse `message_end` lines for `rawStopReason`.
3. Only if 1 passes and 2 fails, capture the wire traffic. A throwaway pass-through is enough (`http.server` on a free port forwarding to `:8006`, logging request bodies) plus a cloned agent dir with a provider pointing at it. Gotchas: the handler needs explicit `do_POST`/`do_GET` or everything returns `501`; and ports 8096/8097 on this host are already taken (something answers 404), so pick e.g. 18400.

Symptom-to-cause map seen here:
- `501`/HTML `<title>Error response</title>` from the proxy ⇒ missing `do_POST`.
- `Not Found` plain text ⇒ you are talking to whatever already owns that port, not to OVMS.
- Model answers with `analysis/plan/commands` JSON as text ⇒ thinking leaking into `content`; the LFM2.5-8B thinks verbosely (visible as `reasoning_content`). It still recovers with a real task prompt.
- Panel still lists the old models after editing `models.json` ⇒ the `pi-acp` bridge caches them at spawn; it is **not** respawned until Zotero restarts (`flatpak kill org.zotero.Zotero`, relaunch).

## 3c. Prompt length, not the model, decides whether LFM2 calls tools (verified 2026-10-29)

Same container, same graph, `temperature: 0`, raw `:8006/v1/chat/completions`: the *only* variable that flips LFM2-24B-A2B from a clean `tool_calls` to plain text is the system prompt.

| system prompt | tools offered | result |
|---|---|---|
| short explicit agent prompt (~250 chars, "trabajas con UNA unica herramienta: zotero-cli…") | zotero-cli | `tool_calls`, args exactos (4.1 s) |
| same | zotero-cli + bash | `tool_calls` correctos (1.8 s) |
| same | zotero-cli + read + bash + web_search | elige `zotero-cli` (2.5 s) |
| neutral ("eres un agente util") | 4 tools | elige `zotero-cli` (2.5 s) |
| pi's coding-agent prompt (~"You are a coding agent with shell access…") | zotero-cli + read + bash | `finish_reason=stop`, 0 calls, **responde que no tiene acceso a Zotero** (11.3 s) |

So: tool competition is *not* the problem; framing is. The default pi prompt both (a) exceeds the ~8–12k-char working window (memory: 8k acierta, 12k args vacíos) and (b) tells the model it is a shell/file agent, so it answers with words instead of calling. Fix = short domain prompt + trimmed context, which is what the wrapper below does.

Multi-turn is fine too, contrary to the older note: feed the assistant's `tool_calls` message plus a `role: tool` result and it synthesizes (`finish_reason=stop`, correct titles) instead of re-calling — both with a new user turn (5.3 s) and with the bare tool result (3.2 s). Repeats happen with long prompts / higher temperature.

### Wrapper `~/.local/bin/pi-zotero`

OJO: desde 2026-12 el wrapper vivo `pi-zotero` es el del perfil zotero v9 (mismo contenido que `pi-zotero-panel`: `export PI_CODING_AGENT_DIR="$HOME/.pi/zotero"; exec pi "$@"`) — el wrapper LFM2 con flags que se describe abajo es el LEGADO. Si alguien ejecuta `pi-zotero` y ve LFM2/OVMS/ollama-cloud, es que el wrapper viejo volvió (reemplazado por un apply o una restauracion); regenerarlo identico a `pi-zotero-panel`. El perfil v9 no necesita flags: el modelo y provider del selector vienen del settings del perfil.

El antiguo envolvia la invocacion LFM2 (`pi -p --system-prompt "$SP" -ne -e …/zotero-cli/index.ts -ns -nc -nbt -t zotero-cli --provider ia-gpu-intel-openvino --model LFM2-24B-A2B-int4-ov --no-session`). Cada flag tenia su razón: `-ne` drop npm, `-e` añade solo zotero-cli, `-ns`/`-nc` drop skills y contexto, `-nbt` quita `read`/`bash` para que no outbiden a `zotero-cli`, `-t` allowlists la tool. End-to-end: `pi-zotero "Busca …"` → títulos reales de la biblioteca. Si responde de memoria, la extension no cargo o un prompt largo volvio.

### Healthcheck that does not lie

`/usr/local/bin/ovms-healthcheck.sh` (root, 0755) must be **HTTP-only**: probe `/v1/models`, log `OK - modelos servidos: …`, never run a completion (an inference probe on a dead iGPU is what froze the box) and never restart more than once per 1800 s. Two traps:
- A host freeze can truncate the installed script to **0 bytes** and the systemd timer keeps firing it: every run looks green because nothing runs. Check size first (`ls -la`), not just `systemctl status`.
- No usable sudo: install/replace it with `docker run --rm --user 0:0 -v <new>:/src:ro -v /usr/local/bin:/dst alpine cp /src /dst/ovms-healthcheck.sh`. Validate the logic as your own user by copying to /tmp with `/run/ovms-healthcheck` → `/tmp/…` and overriding `HEALTH_LOG`/`HEALTH_STATE`.
- `/var/log/ovms-healthcheck.log` fills with NUL padding after a crash, which breaks `tail`; strip it with `tr -d '\000'` under the same docker trick.

## 3l. "El agente terminó sin responder": el aviso del panel oculta el error real

El panel solo muestra un aviso genérico ("El agente terminó sin responder", con hint sobre
modelo/effort de razonamiento); ese hint suele ser mentira. El error real NO está en los
sessions del panel (`<perfil-zotero>/zotero-chat/sessions/*.jsonl` guardan turnos de usuario
y avisos, pero no el error del proveedor). La traza completa está en el perfil pi:
`~/.pi/zotero/sessions/<cwd-slug>/*.jsonl`, donde `<cwd-slug>` es el directorio de trabajo
del chat con `/` convertida en `-` (cwd `/home/arkantu/Zotero-Agent` →
`--home-arkantu-Zotero-Agent--`). Abrir el fichero más reciente y buscar los mensajes
assistant con `stopReason: "error"`: el campo `errorMessage` trae el error HTTP real del
proveedor (p. ej. `401: invalid_api_key`).

Aislar cliente vs servidor antes de tocar el perfil: hacer curl directo al proveedor
(`/v1/models` y `/v1/chat/completions`) con y sin la clave que declara el perfil
(`providers.<id>.apiKey` en `~/.pi/zotero/models.json`). Si el curl pelado también falla,
el problema es del motor de inferencia, no de pi ni del panel.

Ojo con ninfer (:8090, unidad `ninfer-v100.service`): arranca con `--api-key`, así que
cualquier cliente que no mande clave recibe `401 invalid_api_key`. Si el perfil declara la
clave y aun así el servidor la rechaza, comparar la clave REAL del proceso vivo
(`ps` / `/proc/<pid>/cmdline`) con la unidad systemd y con `models.json`: los sospechosos
habituales son una unidad editada sin reiniciar el servicio o una clave distinta de la
documentada. No dar el diagnóstico por cerrado sin ese cotejo.

## 3k. Cambiar el motor a RustingStrata (perfil zotero v9) + trampas del apply

Flujo completo verificado 2026-12-03 (motor `rustingstrata` :8080, Distill+MTP default, Flash-Next 32k alternativa):
1. `~/workspace/ai/pi-profiles/profiles/zotero.json` (ATENCION: la ruta es `workspace/ai/pi-profiles`, no `workspace/pi-profiles`): quitar del bloque `provider`/`providers[]` los motores muertos (ninfer :8090, r480) y no deseados (ollama-cloud), dejar `rustingstrata` como `provider` (default) y `openrouter`/`ia-gpu-intel-openvino` en `providers[]`. `settings.defaultProvider/defaultModel` -> rustingstrata/modelo. Credentials: quitar tambien el id del provider eliminado de `credentials[]`.
2. `pi-profile apply zotero` — PERO el apply hace MERGE: `desired_models()` conserva cualquier provider que este solo en el models.json actual y no en el spec (ninfer/r480 sobreviven, y el selector los sigue listando). Limpiar a mano tras aplicar: `python3 -c "import json;d=json.load(open(os.path.expanduser('~/.pi/zotero/models.json')));[d['providers'].pop(k,None) for k in ('ninfer','r480-rpi5','ollama-cloud')];json.dump(d,...)"`. Igual el auth.json sobrante.
3. Flatpak: `flatpak override --user --env=PI_CODING_AGENT_DIR=/home/arkantu/.pi/zotero org.zotero.Zotero` (el PATH con node/pi del sandbox ya estaba puesto; el env nuevo se suma). Verificar en el proceso vivo: `tr '\0' '\n' < /proc/<pid>/environ | grep PI_CODING`.
4. prefs: `extensions.zotero-chat.settings` campo `model.pi` = `rustingstrata/Qwen3.8-35B-A3B-Q4_K_M` (reemplazo de cadena literal en el JSON escapado; Zotero muerto antes de editar).
5. Verificacion sin GUI: `acp_probe.mjs` dentro del sandbox -> `session/new ok - current: rustingstrata/...` y `rustingstrata/...` (los dos modelos) al final de `options:`.
6. `zotero-native.service` (tarball) suelo estar roto (203/EXEC) y peleando el lock del perfil: `systemctl --user stop zotero-native` SIEMPRE antes de tocar el flatpak.
Sintoma "no hay agente" en el widget = `model.pi: ""` en la prefs (ademas del env faltante). Sintoma "siguen apareciendo ninfer/r480" = merge residual del models.json, no del spec.
Sintoma "sigo viendo los modelos antiguos" al ejecutar `pi-zotero`: el comando `pi-zotero` (SIN sufijo) es el wrapper LEGADO — apuntaba a `~/.pi/zotero-agent` (LFM2/OVMS) y sobrevive a cualquier apply porque `pi-profile` solo regenera `pi-zotero-panel`. El usuario lo ejecuta por costumbre y ve el catalogo del dir viejo pese a que el perfil vivo (y el widget del panel) esten limpios. Regenerarlo identico al panel: `export PI_CODING_AGENT_DIR="$HOME/.pi/zotero"; exec pi "$@"` (verificar `chmod +x`), o borrarlo y dejar que el usuario use el panel.
El widget del panel cachea ademas su lista en `<perfil>/zotero-chat/catalogs.json` (independiente del models.json del agente): si la lista del PANEL sigue vieja tras limpiar models.json y el env, es cache de sesion del widget — cerrar el panel (o `flatpak kill` + relanzar), no volver a tocar archivos. El TUI de pi (pty probe con Ctrl+L) y el catalogs.json se resuelven solos al abrir; el models-store.json (~/.pi/pi-acp/session-map.json) solo guarda sesiones, no modelos.

## 3i. Cambiar el motor del panel a un modelo local de LM Studio (perfil `zotero` v6)

ANTES de tocar nada: el panel solo usa `~/.pi/zotero` si el proceso de Zotero lleva
`PI_CODING_AGENT_DIR` en el entorno. `pi-acp` hace `resolve(PI_CODING_AGENT_DIR) ?? ~/.pi/agent`
(`getPiAgentDir()`/`getAgentDir()`), asi que arrancado desde systemd sin esa variable el panel
corre con el perfil de trabajo (10 paquetes npm, `bash`/`read`/`edit`, y otro `models.json`) y el
selector NO ofrece ningun modelo declarado solo en el perfil zotero. Sintoma exacto: "el menu del
panel no ve el modelo de LM Studio" mientras `pi-profile verify` y el wrapper `pi-zotero-panel`
funcionan perfectamente; la lista de `options` que devuelve `session/new` coincide con
`~/.pi/agent/models.json`, no con `~/.pi/zotero/models.json`. Fix: `Environment=PI_CODING_AGENT_DIR=
/home/arkantu/.pi/zotero` en `~/.config/systemd/user/zotero-native.service`, `daemon-reload`,
`restart`, y comprobar con `tr '\\0' '\\n' < /proc/<pid>/environ | grep PI_CODING` sobre el
proceso `pi-acp/dist/index.js` vivo (muere y respawnea: repetirlo hasta pillar uno).

El motor por defecto del panel es `lm-studio/qwen3.6-35b-a3b-mtp` (LM Studio del escritorio en
`127.0.0.1:1234`, GGUF Q4_K_XL, 35B-A3B MoE, tool_use nativo). El flatpak comparte el namespace
de red, asi que `127.0.0.1:1234` del sandbox es el LM Studio del host: no hace falta override.

Contexto a declarar: LM Studio reporta `loaded_context_length: 262144` con `parallel=4`
(`lms ps`), o sea 65536 por slot. Declarar 262144 en `models.json` no rompe el arranque pero el
modelo empieza a devolver contexto truncado cuando hay chats en paralelo; 65536 es el valor
honesto. Con ctx 65536 y `maxTokens: 4096`, `compaction.reserveTokens` tiene que ser >= 8192
(`reserve < 4096 + maxTokens` = sesion muda en el umbral; `pi-profile verify` lo detecta como
FAIL y es el unico ajuste que hizo falta respecto al perfil v5).

La seleccion de motor vive en DOS sitios y hay que tocar los dos:
1. `~/workspace/pi-profiles/profiles/zotero.json` -> `providers[]` + `settings.defaultProvider`
   / `defaultModel`; luego `pi-profile apply zotero`.
2. `extensions.zotero-chat.settings` en `~/.zotero/zotero/<perfil>/prefs.js`, campo
   `model.pi` = `"<provider>/<modelId>"`. **Zotero reescribe prefs.js al salir**, asi que editar
   con Zotero abierto no sirve: `flatpak kill org.zotero.Zotero`, esperar a que muera
   `zotero-bin`, editar, relanzar. Es reemplazo de cadena literal (`r480-rpi5/qwen3-4b-instruct-2507`
   -> `lm-studio/qwen3.6-35b-a3b-mtp`), el valor va escapado dentro del JSON de la prefs.

Verificacion sin GUI (las tres cosas, en este orden):
1. HTTP directo con `tools` -> `finish_reason: tool_calls` (descarta el modelo).
2. `PI_CODING_AGENT_DIR=~/.pi/zotero pi -p --no-session --mode json "..."` -> en `message_end`
   `"provider":"lm-studio","rawStopReason":"tool_calls"` y datos reales de la biblioteca.
   Medido: 4 turnos (search -> metadata -> bibtex -> respuesta) en 34 s, 3,9-4,8 s por turno
   tras el arranque en frio (13,6 s en el primer turno).
3. `acp_probe.mjs` dentro del sandbox -> `session/new ok - current: lm-studio/qwen3.6-35b-a3b-mtp`
   y esa entrada al final de `options:` (prueba que el bridge y el selector la ven).

El modelo razona antes de llamar (~120-290 tokens de `reasoning_content` por turno); con
`hideThinkingBlock: true` y `maxTokens: 4096` no llega a quedarse sin presupuesto.

## 3j. Qwen3-30B-A3B en el panel: llama a la ACCION como si fuera el nombre de la tool

Sintoma: con `ia-gpu-intel-openvino/Qwen3-30B-A3B-Instruct-2507-int4-ov` el panel responde
"No se encontraron resultados" para busquedas que si existen. En `--mode json` se ve el
fallo real: `tool_execution_end toolName:"search" -> "Tool search not found"` (y luego
`semantic`, tambien `isError`). El modelo emite el *valor* de `action` como nombre de
funcion, porque la descripcion de la tool era una lista de acciones ("search | semantic |
read | ...") sin decir cual es el nombre de la funcion.

Regla: la descripcion de `zotero` debe abrir fijando el nombre de funcion y dar una llamada
ejemplo. Es lo que hace v7 (`profiles/zotero/extensions/zotero/index.ts`):
`"El nombre de la funcion es SIEMPRE `zotero`: `search`, `semantic`... son VALORES del
parametro `action`, NUNCA nombres de funcion. Llamada correcta: zotero({action:\"search\",
query:\"SHANK3\"})"`. Verificado: mismo prompt pasa de 3 fallos a `toolName:"zotero"` con 3
resultados reales en 20 s.

Numeros reales del 30B en OVMS (`:8006`, graph sin `max_model_len`, cache KV estatico 8 GB,
`max_num_seqs: 8`, `enable_prefix_caching`): tool call nativo en 3,3 s con prompt de 249
tokens; prefill medido 4149 tokens en 20,5 s y 12399 en 56 s (~210 tok/s, muy por debajo del
bench de 2026-10-25). Consecuencia practica: ctx 24576 con compactacion a 16384 y un primer
turno de ~10 s; un `fulltext` de 10k tokens cuesta ~50 s una vez y luego sale de cache. Un
prompt de 24k tokens se cancelo al cliente a los 180 s: no es viable pedir ctx 65536 aqui.

El default del panel es cosa de dos ficheros (`zotero.json` + `pref model.pi`) y de reiniciar
Zotero; ver 3i.

## 3h. lfm2.5-8b-a1b en el panel: es RAZONADOR, no es un fallo de tool calling

Sintoma tipico: el panel contesta mal o no llama a la tool con `lfm2.5-8b-a1b`, mientras
`granite-4.0-h-tiny` y `qwen3-4b-instruct-2507` van bien.

Causas reales, en orden de frecuencia:

1. **Gasta ~450-500 tokens de `reasoning_content` ANTES de emitir la tool call.** Con
   `maxTokens=2048` y un prompt de agente (2,2k de entrada) se queda sin presupuesto a
   mitad de razonamiento -> `stopReason=length`, sin tool call, y el panel parece roto.
   Por eso el perfil `zotero` declara `maxTokens: 4096` para este modelo (ctx 16384 y
   reserveTokens 6144 siguen cuadrando). Verificado: con 700 tokens emite
   `tool_calls` correcta (`{"query":"Phelan-McDermid"}`) tras 489 de razonamiento; con
   presupuesto suficiente el turno completo funciona (tool_calls -> resultado -> 2 titulos).
2. **Instancia cargada en mal estado.** Si el modelo escupe el mismo caracter en bucle
   (`>>>>>>>>` o `66666666`) durante 2048 tokens con `finish=length`, no es el prompt:
   el prompt renderizado es correcto (comprobarlo con `POST /apply-template`). Recargar
   el modelo (`systemctl restart llama-r480`) lo arregla; es sintoma de un load hecho
   mientras la GPU venia de un reset/cuelgue, no de un swap normal (un ciclo
   granite -> lfm a 608 MHz no lo reproduce).

Diagnostico rapido, sin GUI, contra el router :1235:

```
curl -s -X POST http://192.168.0.80:1235/apply-template -H 'Content-Type: application/json' \
  -d '{"model":"lfm2.5-8b-a1b","messages":[{"role":"user","content":"hola"}]}'   # prompt real
```

Si ahi sale `<|im_start|>user\nhola<|im_end|>\n<|im_start|>assistant\n`, la plantilla esta
bien y el problema es de presupuesto o de estado del modelo, no de formato.

Para agentes con presupuesto justo, `granite-4.0-h-tiny` (32-41 tok/s, 65k de ventana, sin
razonamiento verboso) o `qwen3-4b-instruct-2507` son mejores opciones que lfm.

## 3g. Selector de modelos: los 5 presets de la RX480 (perfil `zotero` v4)

El proveedor `r480-rpi5` del perfil declara los cinco presets del router de .80:1237 con su
ventana REAL (lfm2.5-8b-a1b 16384, granite-4.0-h-tiny 65536, qwen3-4b-instruct-2507 16384,
lfm2.5-1.2b-instruct 8192, qwen3-0.6b 4096). En un router solo hay UN modelo cargado y el
resto sale `unloaded` en `/v1/models` hasta que se pide: `pi-profile verify` los daba por
buenos solo si estaban cargados (FAIL falso). Ahora valida que **existan** y que el
`contextWindow` declarado no pase del `n_ctx` de su propio preset; el estado `loaded` se
informa pero no falla.

El selector del panel NO se refresca solo: `pi-acp` cachea la lista de modelos al spawnear.
Hay que cerrar y relanzar Zotero. Verificacion honesta sin tocar la GUI:

```
flatpak run --command=sh org.zotero.Zotero -c \
  'node ~/.hermes/skills/devops/zotero-agent-flatpak-pi/scripts/acp_probe.mjs \
     ~/.zotero/zotero/<perfil>/zotero-chat/bridges/node_modules/pi-acp/dist/index.js $HOME'
```

Debe imprimir `session/new ok - current: ...` y una linea `options:` con
`r480-rpi5/<los 5>`. El probe necesita los dos argumentos (bridge y cwd); sin ellos muere
con MODULE_NOT_FOUND y un `unsettled top-level await` que despista.

Trampa al probar un preset: `llama-watchdog` con `WATCH_MODEL` fijo recarga el modelo
caliente y canibaliza el swap a mitad (se ve como `loading` eterno y luego el preset
anterior de vuelta). Pararlo durante la prueba y relanzarlo despues.

## 3f. "no puedo editar la colección" = the `zotero` tool is read-only by design

The pi profile `zotero` (`~/workspace/pi-profiles`, live copy `~/.pi/zotero`) shipped with three stacked read-only guards: SYSTEM.md said *"Nunca crees, edites, muevas ni borres items, notas o colecciones: solo lectura"*, the tool's ACTIONS list had no write action, and the `cli` passthrough allowlist only admitted read verbs. So the model was **correct** when it refused — no amount of model swapping fixes that; check `~/.pi/zotero/actions.log` + `SYSTEM.md` before blaming the LLM.

Write actions now exist: `collection_create`, `collection_rename`, `collection_move`, `collection_delete`, `collection_add`, `collection_remove`, `note_create`, plus `filter:"pdf"|"sin-pdf"|"todos"` on add/remove. `confirm:"si"` is required for `collection_delete` and for removing >50 items; the panel brief (`SHORT_BRIEF` in the extension) repeats the JSON shapes because the small models will not read SYSTEM.md alone.

`filter:"pdf"` needs the attachment list, and the live `~/Zotero/zotero.sqlite` is WAL-locked by the running Zotero (`database is locked`; `?immutable=1` opens but silently ignores the WAL — it undercounted the collection by 12 items). `extensions/zotero/pdf-index.py` copies `.sqlite`+`-wal`+`-shm` to a temp dir and queries the copy: SQLite replays the WAL, ~0.08 s for 900 items. Use the same trick for any ad-hoc query against the library.

Trap when testing: `pickKeys` ignores invalid tokens, so `items:"NONE"` falls through to `filter` and a **bulk removal really executes**. Never pass a fake `items` value to "test the preview" — omit `confirm` instead; the >50 guard returns the preview without touching anything.

After editing the extension, restart the Zotero panel (the `pi-acp` bridge spawns one `pi` per chat and caches the toolset), or validate headlessly: `PI_CODING_AGENT_DIR=~/.pi/zotero pi -p --provider r480-rpi5 --model qwen3-4b-instruct-2507 --no-session "..."` (qwen3-4b on .80:1237 does the two write calls in ~2 s). Copy every edited file back into `~/workspace/pi-profiles/profiles/zotero/` (SYSTEM.md, extensions/zotero/index.ts, plus a `files` entry for pdf-index.py) or the next `pi-profile apply zotero` reverts it.

## 3e. "Tool zotero-cli not found"

The panel brief tells the model to *use `zotero-cli`* from the working directory, meaning through the shell. Strong models run it with `bash`; small/local ones (Qwen3-30B-A3B int4 on OVMS) emit a tool call literally named `zotero-cli`, and pi answers `Tool zotero-cli not found`. Do not treat that as a broken plugin or a missing binary — `~/.local/bin/zotero-cli` (uv tool) is fine.

Fix: register the name as a real pi tool, so both behaviours work and the cheap CLI path stays (MCP schemas cost ~13k tokens/request). `~/.pi/agent/extensions/zotero-cli/index.ts` (loaded by every pi process, host and sandbox alike, because the home directory is shared):

```typescript
pi.registerTool({
  name: "zotero-cli", label: "Zotero CLI",
  description: "Grammar: `zotero-cli [--json] <command> [args]` — flag BEFORE the subcommand. search/get/read/annotations/notes/open/export ...",
  parameters: Type.Object({ command: Type.String({ description: "arguments only" }) }),
  executionMode: "sequential",
  async execute(_id, params, signal, _u, ctx) { /* spawn bash -lc `zotero-cli ${params.command}`, cwd: ctx.cwd, cap output */ },
});
```

Put the subcommand grammar in the description: without it the model loops on `get KEY --json` (invalid; it is `get metadata KEY`) and burns turns. `import { Type } from "typebox"` resolves because typebox ships in pi's own node_modules.

`--mode semantic` needs extras: `uv pip install --python ~/.local/share/uv/tools/zotero-mcp-server/bin/python chromadb sentence-transformers` (use `uv pip`, not `uv tool install --upgrade`, to avoid bumping zotero-mcp-server). Without them the CLI's JSON envelope reports `count: 0` with no warning, which looks like an empty library.
