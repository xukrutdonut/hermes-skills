# Tool de delegacion por capacidad en Open WebUI

Receta completa para que un modelo de la V100 (o cualquier otro) delegue en el hardware
secundario desde el chat, en vez de anadir un modelo por carril al selector.

## Por que una tool y no N modelos

- El selector de OWUI se llena de ruido y el usuario tiene que elegir hardware a mano; el
  modelo debe decidir por funcion.
- Una tool viaja en `meta.toolIds` del preset: el chat por defecto ya la lleva sin que el
  usuario active nada.
- El bucle (modelo pide -> OWUI ejecuta -> modelo redacta) lo hace el backend de OWUI, asi
  que funciona con cualquier cliente que soporte tool-calling, no solo con la UI.

## Contrato de la tool

```python
CAPABILITIES = {...}          # nombre -> descripcion; se inyecta en el docstring

class Tools:
    class Valves(BaseModel):
        base_url: str = "http://litellm:4000/v1"
        orchestrator_url: str = "http://mesh-orchestrator:4010"
        api_key: str = ""       # vacio => leer del entorno en cada llamada

    async def delegate(self, capability: str, task: str = "",
                       attachments: list[str] | None = None,
                       __event_emitter__=None) -> str:
        ...  # devuelve texto real del carril, o "ERROR ..." (nunca inventar)
```

Reglas del contrato:

1. **Un solo metodo publico.** Cada capacidad extra que se expone multiplica el coste de
   esquema en cada turno (~200 tokens) y el modelo elige peor.
2. **Devolver siempre texto plano con el prefijo del carril** (`[openvino/worker] ...`): el
   modelo puede citar de donde viene y el usuario lo ve en el chip de la tool.
3. **Devolver `ERROR ...` en vez de lanzar.** Una excepcion corta el turno entero; un string
   de error deja que el modelo lo explique o pruebe otra capacidad.
4. `__event_emitter__` se usa solo para el estado (`in_progress` -> mensaje del chip); si es
   `None` (pruebas fuera de la UI) hay que ignorarlo sin romper.

## Alta y actualizacion sin tocar la UI

JWT admin firmado con `WEBUI_SECRET_KEY` (HS256, `sub` = id del usuario admin, `exp` corto),
inyectado en `localStorage.token` para el navegador y usado como `Bearer` para la API:

```bash
POST /api/v1/tools/create   {id,name,content,meta:{description}}
POST /api/v1/tools/id/<id>/update   {content,...}   # tras editar el .py
POST /api/v1/models/create  {id,base_model_id,meta:{toolIds:[...]}}   # preset
```

El preset y el default viven en `webui.db` (tabla `config`):
`ui.default_models = ["<preset-id>"]`; reiniciar el contenedor despues.

## Probarlo sin abrir el navegador

Primero generar fixtures en el host (ImageMagick) y copiarlas al contenedor:

```bash
convert -size 640x200 xc:white -pointsize 28 -fill black \
  -annotate +30+60 'FACTURA 2026-0042' -annotate +30+110 'total 199 EUR' ocr_test.png
convert -size 224x224 xc:white -fill red -draw 'circle 112,112 112,60' img_red.png
cp img_red.png img_red2.png
docker cp ocr_test.png open-webui:/tmp/ocr_test.png
```

Y cargar la tool igual que lo hace OWUI (importlib) dentro del contenedor:

```bash
docker exec -i open-webui python3 - <<'PY'
import asyncio, base64, importlib.util, time
spec = importlib.util.spec_from_file_location("md", "/tmp/mesh_delegate.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
t = m.Tools()
b = lambda p: base64.b64encode(open(p, 'rb').read()).decode()

async def run():
    for cap, task, att in [("status", "", []), ("ocr", "", [b('/tmp/ocr_test.png')])]:
        t0 = time.time(); out = await t.delegate(cap, task, att)
        print(f"=== {cap} ({time.time()-t0:.1f}s)\n{out}")
asyncio.run(run())
PY
```

- **`docker exec` sin `-i` se come el heredoc**: python no recibe stdin, no imprime nada y
  el comando sale 0. Si la salida esta vacia pero el `echo` previo aparece, falta `-i`.
- Copiar el `.py` con `docker cp` **antes** de probar: el fichero del host y el del
  contenedor se desincronizan en cuanto se edita uno.

## Verificacion end-to-end: la BD es la verdad

El render de la UI puede cortar el mensaje (el tooltip/chip se queda a medias) mientras el
contenido completo si esta guardado. Antes de declarar que la delegacion "no devuelve nada":

```bash
docker exec open-webui python3 -c "import sqlite3,json;c=sqlite3.connect('/app/backend/data/webui.db');\
print([r[1] for r in c.execute('pragma table_info(chat_message)')])"
```

- El historial del chat **no** esta en `chat.chat` (JSON con mensajes): los turnos viven en la
  tabla `chat_message` (content, sources, error).
- Un `content` completo en `chat_message` con un `error` nulo = exito, aunque la UI se vea
  truncada; recargar la pagina y volver a mirar.

## Linea base medida (V100 + iGPU + Hailo + NPU)

| capability | tiempo | resultado esperado |
|---|---|---|
| `status` | <0,1 s | 7 carriles, `running=0 queued=0` |
| `openvino` | 0,8-2 s | clasificacion en una linea |
| `ocr` | 0,3 s | el texto exacto del PNG |
| `embed_text` | ~1,3 s | dim=1024, cosenos ordenados y coherentes |
| `embed_image` | ~0,5 s | dim=640, imagen casi identica ~1,00 vs distinta ~0,71 |
| `fanout` | 6-10 s | job `done`, un resultado por item + sintesis |

Si un carril tarda 20 s o devuelve `ERROR`, es el nodo (`.80` caido, OVMS sin servir), no la
tool: mirar `/v1/queue` y luego el backend.

## Sintesis del fanout

`/v1/fanout` cierra con el `planner` (por defecto `arc`, la iGPU): rapido y barato, pero
repite los datos en vez de integrarlos. Cuando el resumen final importa mas que la latencia,
pasar `planner`/`model` a `ninfer` y aceptar un turno de V100.
