# Cliente MCP directo contra moodle-ia-mcp (:8097, streamable HTTP)

Empleable cuando el studio `:8098` no corre pero el contenedor `moodle-ia-mcp`
sí. El puente `/api/call` y este cliente son intercambiables en la práctica:
gulo que hace uno también el otro, salvo que este no depende de que el studio
esté arriba.

## Handshake mínimo

```bash
# 1. initialize -> el session id sale en el HEADER de respuesta, guardarlo
curl -s -m 90 -D /tmp/hdr.txt -X POST http://localhost:8097/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize",
       "params":{"protocolVersion":"2024-11-05","capabilities":{},
                  "clientInfo":{"name":"probe","version":"1"}}}' -o /tmp/init_body.txt
SID=$(grep -i 'mcp-session-id' /tmp/hdr.txt | tr -d '\r' | awk '{print $2}')
echo "$SID" > /tmp/mo_sid.txt

# 2. initialized + list tools / call, SIEMPRE con el header de sesión
curl -s -m 90 -X POST http://localhost:8097/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H "Mcp-Session-Id: $SID" \
  -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'
```

El header tipo `Mcp-Session-Id` es una sesión MCP viva: si el contenedor
reinicia, el SID deja de valer y hay que repetir el initialize.

## Wrapper python (tools/list + tools/call)

```python
import json, subprocess, sys
BASE="http://localhost:8097/mcp"
SID=open('/tmp/mo_sid.txt').read().strip()

def call(method, params=None):
    payload={"jsonrpc":"2.0","id":1,"method":"tools/call",
             "params":{"name":method,"arguments":params or {}}}
    r=subprocess.run(["curl","-s","-m","120","-X","POST",BASE,
        "-H","Content-Type: application/json",
        "-H","Accept: application/json, text/event-stream",
        "-H",f"Mcp-Session-Id: {SID}","-d",json.dumps(payload)],
        capture_output=True,text=True)
    # event-stream: cada respuesta va en una linea 'data: {...}'
    for line in r.stdout.splitlines():
        if line.startswith('data: '):
            try: return json.loads(line[6:])
            except Exception: continue
    return {"error": r.stdout[:500]}
```

## Names de parámetros

- `moodle_get_course_structure` -> `course_id` (NO `courseid`) o Pydantic da
  `Missing required argument`.
- `core_course_get_contents` (por el bridge 8098) -> `courseid`.
- Lista completa de tools en los resultados de `tools/list`; no memorizarla
  (la versión del plugin cambia las tools).

## Contenido real de una página

`core_course_get_contents` devuelve `content: ""` para mods `page`; el cuerpo
está en `contents[].fileurl` -> `…/pluginfile.php/<ctx>/mod_page/content/index.html`.
`mod_page_get_pages_by_courses` no está habilitada (devuelve cuerpo vacío). Para
leer el texto, descarga ese `index.html` (requiere token de webservice) y haz
strip de HTML.

## Trampas

- `json.loads()` directo de un bloque `data: {...}` falla si metes la línea
  completa con prefijo: las comillas escapadas de descripciones largas rompen
  el parser. Parsear `line[6:]`.
- No usar `site:` ni proxies para un host local; el error "Blocked: private
  network" de web_extract es esperado, no un fallo del endpoint.
