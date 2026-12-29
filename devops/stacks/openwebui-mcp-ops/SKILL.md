---
name: openwebui-mcp-ops
description: Audit and fix MCP + Open Terminal servers in Open WebUI.
---

# Open WebUI: MCP / tool servers (auditar, reparar, verificar)

## Estado del despliegue y retirada

El stack `~/produccion/ia-services-stack` ya no define OpenWebUI ni LiteLLM. Antes de aplicar recetas de reparación, comprobar si el servicio existe: no recrearlo desde documentación histórica. La retirada y los datos conservados se documentan en `docs/retirada-openwebui-litellm.md` del repositorio; el volumen antiguo permanece para recuperación opcional. Open Terminal y el SDK Python `litellm` son componentes compartidos distintos de los servidores retirados: conservarlos si otros consumidores los necesitan.

Para retirar un proxy NPM sin destruir datos, respaldar su fila/configuración, desactivar `proxy_host.enabled` y retirar el `.conf` activo; hacer ambas cosas evita que vuelva tras reinicio. Validar `nginx -t`, recargar y comprobar `nginx -T`; conservar certificados y DNS wildcard compartidos. No restaurar toda la BD para revertir un solo host.

## Donde vive la configuracion

No esta en `docker-compose.yml` ni en env: vive en la tabla `config` de `webui.db`
(volumen `open-webui-data`, `/app/backend/data/webui.db`), tabla clave-valor (`key`,`value`).
Claves relevantes: `tool_server.connections` (MCP y OpenAPI externos) y
`terminal_server.connections` (integracion nativa Open Terminal por OpenAPI).

```bash
docker exec open-webui python -c "import sqlite3,json;db=sqlite3.connect('/app/backend/data/webui.db');print(json.dumps(json.loads(db.execute(\"select value from config where key='tool_server.connections'\").fetchone()[0]),indent=1))"
```

Cada entrada: `url`, `path`, `type` (`mcp`/`openapi`), `auth_type`, `key`,
`config.enable`, `info.{id,name,description}`. Tras escribir en la BD, `docker restart open-webui`
(la config se cachea al arrancar).

## Regla de oro del transporte (error tipico)

Open WebUI 0.13 importa **solo** `mcp.client.streamable_http.streamable_http_client`:
**no habla SSE**. Un servidor que solo expone `/sse` (FastMCP `--transport sse`,
`zotero-mcp serve --transport sse`) devuelve 404 en `POST /mcp` y la entrada parece
"rota" sin serlo. Solucion: levantar el mismo servidor en streamable-http
(`--transport streamable-http` o `python app.py --port X --transport streamable-http`)
y apuntar la entrada a `http://host:puerto/mcp`, dejando el SSE antiguo intacto para
los demas consumidores (LM Studio, pi, mcp-bridge).

## Verificar de verdad (por el propio codigo de Open WebUI)

`POST /api/v1/configs/tool_servers/verify` y `/terminal_servers/verify` son los que usa la UI.
Necesitan admin: no hay API keys por defecto, pero se puede firmar un JWT con el secreto del contenedor:

```python
import os, time, jwt          # dentro del contenedor
tok = jwt.encode({'id': <uuid admin>, 'exp': int(time.time())+600}, os.environ['WEBUI_SECRET_KEY'], algorithm='HS256')
```

Cuerpo: la propia entrada de conexion. Respuesta `{'status': True, 'specs': [...]}`;
`len(specs)` es el numero real de herramientas expuestas.

Comprobacion previa sin OWUI: handshake MCP a pelo contra `/mcp`
(POST `initialize` con `Accept: application/json, text/event-stream`, guardar
`mcp-session-id`, luego `notifications/initialized` y `tools/list`).

## Open Terminal (contenedor :8003): el slim no trae pip a proposito

`ghcr.io/open-webui/open-terminal:slim` es Debian trixie con un Python 3.12 compilado en
`/usr/local` **sin pip**: el propio `entrypoint-slim.sh` declara "no runtime apt/pip
installation" y `python3 -m pip` responde `No module named pip`. Eso es el estado normal
de la imagen, no una instalacion rota. `apt-get` y `ensurepip` si estan disponibles.

Dos "openterminal" distintos: el contenedor `open-terminal:8000` (host :8003) que usa la
integracion nativa, y el MCP `openterminal` (:8004, `mcp-servers/openterminal-mcp/app.py`)
que ejecuta en el host y ahi si tiene pip. Si el aviso sale de Open WebUI, el que falla es
el contenedor. En `ps` del host el proceso del contenedor aparece como
`/usr/local/bin/python3.12 /usr/local/bin/open-terminal run`: esas rutas no existen en el
host, no buscarlas ahi (mirar `/proc/<pid>/environ` → `HOSTNAME` distinto).

No instalar a mano dentro del contenedor: se pierde al recrearlo. Construir imagen propia
y cambiar el servicio a `build: context ./open-terminal` + `image: open-terminal:tools`.
Dockerfile, `requirements.txt` y `smoke-test.sh` canonicos en
`~/produccion/ia-services-stack/open-terminal/` (repo `ia-services-gpu-stack`). Reglas de la receta:

- Congelar lo que ya trae la imagen antes de instalar nada:
  `python3 -m pip freeze --exclude pip --exclude setuptools --exclude wheel > /opt/base-constraints.txt`
  e instalar con `-c /opt/base-constraints.txt`. El slim fija fastapi/starlette/pydantic y
  `open-terminal`; un upgrade por resolucion de dependencias rompe la app sin avisar.
- `ENV NPM_CONFIG_PREFIX=/opt/npm-global` (fuera de `/home/user`) y `chown user:user`: el
  prefijo por defecto es `/usr/local` (root) y el uid 1000 necesita instalar CLIs sin sudo.
- Dejar `/usr/local/lib/python3.12/site-packages` root-owned: pip en runtime cae solo a
  `~/.local` y persiste, porque `/home/user` es el volumen `open-terminal-data`.
- `/home/user` es volumen: cualquier dotfile o binario que se escriba ahi en build queda
  tapado por el mount; el entrypoint solo resiembra `.bashrc`/`.profile`.
- Egress: con `OPEN_TERMINAL_ALLOWED_DOMAINS` puesto, el entrypoint levanta dnsmasq+iptables
  y corta pypi/npm (`pip install` en runtime falla sin decir por que). Sin la variable hay
  internet completo.
- Verificar por HTTP con la API real, no solo `docker exec` (que corre como root y no prueba
  al usuario `user`): `POST http://127.0.0.1:8003/execute?wait=30` con header
  `Authorization: Bearer $OPEN_TERMINAL_API_KEY` y body `{"command": "..."}`. Script listo:
  `scripts/open-terminal-smoke-test.sh`.
- Orden de capas: `COPY requirements.txt` justo antes del `RUN pip install` grande y cualquier
  extra posterior (GitPython, un SDK nuevo) en su propio `RUN python3 -m pip install
  --no-cache-dir X && python3 -m pip check`. Tocar `requirements.txt` invalida la capa de pip
  entera (~15 min de rebuild) por un solo paquete.
- Probar los CLIs con shell **no-login**: `sh -l`/`bash -lc` recarga PATH desde `/etc/profile`
  y `/opt/npm-global/bin` desaparece del PATH, asi que `tsc`/`codex`/`claude` salen
  "command not found" en una imagen correcta. En la verificacion imprimir siempre `echo $PATH`
  junto al `command -v`, o probar por `/execute`.
- Build largo en background con la salida a fichero: `docker build --progress=plain -t ... . >
  /tmp/build.log 2>&1`. Nada de `| tail -60`: no muestra progreso y el comando parece colgado.
  Si el proceso CLI sigue vivo sin avanzar, mirar antes `docker images` / `docker history`:
  la imagen puede estar ya commiteada y el CLI atascado en el healthcheck del builder ("only
  one connection allowed"); en ese caso matarlo es seguro y la imagen sirve.

## 502 del proxy inverso: casi siempre es el arranque tras reboot

Un 502 en `openwebui.serviciosylaboratoriodomestico.site` (NPM en .101 -> .100:3000) con
`connect() failed (111: Connection refused)` en `proxy-host-78_error.log` no es un fallo de
Open WebUI: uvicorn tarda ~100 s en escuchar despues de arrancar el contenedor. Comprobar
`uptime` de .100 y `journalctl --list-boots`; si hubo reboot, el 502 es la ventana de arranque.
Verificar por el proxy real, no solo en local:
`curl -sk -o /dev/null -w '%{http_code}' --resolve openwebui.serviciosylaboratoriodomestico.site:443:192.168.0.101 https://openwebui.serviciosylaboratoriodomestico.site/`
y mirar los ultimos 502 por hora en `/data/logs/proxy-host-78_access.log` (dentro del contenedor NPM).

## Pitfalls

- Los `url` se resuelven **desde dentro del contenedor**: un hostname del compose que no
existe (`openterminal-mcp` cuando el servicio se llama `open-terminal`) falla con
"Temporary failure in name resolution"; y un servicio de systemd en `127.0.0.1` no es
 alcanzable: usar `172.18.0.1` (gateway del bridge) y bindear el MCP a `0.0.0.0`.
- Servicios duplicados: si existe la integracion nativa Open Terminal
(`terminal_server.connections`, `open-terminal:8000` + `/openapi.json`), la entrada MCP
"openterminal" es redundante; comprobar `info.id` antes de borrar y conservar la nativa.
- Un puerto mal puesto no da error visible en la UI: 8765 vs 8766 paso semanas.
Comprobar siempre `ss -ltnp | grep <puerto>` y `systemctl --user cat <unidad>`
(el `Description` puede mentir; manda el `ExecStart`).
- No reiniciar el contenedor con `docker compose up` desde el agente (se detecta como
servidor de larga duracion): usar `docker restart open-webui` o lanzarlo en background.
