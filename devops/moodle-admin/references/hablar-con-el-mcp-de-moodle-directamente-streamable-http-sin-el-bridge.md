# Hablar con el MCP de Moodle directamente (streamable HTTP, sin el bridge 8098)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


El studio (`:8098/api/call`) no siempre está arriba, pero el contenedor
`moodle-ia-mcp` en **`:8097/mcp`** habla MCP streamable HTTP nativo y responde
solo (uvicorn). Para usarlo sin el studio, haz el handshake MCP a mano:

1. `POST /mcp` con `{"jsonrpc":"2.0","id":1,"method":"initialize",...}`.
2. El **session id viene en el header de respuesta `mcp-session-id`**, NO en una
   cookie y NO en el body. Sácalo de los headers y guárdalo.
3. `POST` nuevamente con `notifications/initialized` y luego `tools/list` /
   `tools/call`, siempre enviando `-H "Mcp-Session-Id: <id>"`. Sin ese header
   todo responde `Bad Request: Missing session ID`.
4. La respuesta es `text/event-stream` con líneas `data: {json}` — parsea cada
   línea que empiece por `data: `; omitir el prefijo rompe el `json.loads` (las
   comillas escapadas dentro de descripciones largas fallan con "Expecting ','").

Herramientas (`moodle_*`): `moodle_list_courses`, `moodle_get_course_structure`
(parámetro **`course_id`, no `courseid`** — el webservice devuelve
`Missing required argument`), `moodle_create_course`, `moodle_update_section`,
`moodle_add_page_content`, `moodle_generate_syllabus`,
`moodle_generate_and_add_page`, `moodle_generate_and_import_quiz`,
`moodle_update_quiz_settings`, `moodle_direct_llm_assist`.

Para el **contenido** de las páginas, `core_course_get_contents` devuelve
`content` vacío y `mod_page_get_pages_by_courses` no está habilitada; el cuerpo
real de una página es un archivo `index.html` enlazado desde
`mod/page/content/` vía `pluginfile.php` (fields `contents[].fileurl`).

**`moodle_add_page_content` SIEMPRE crea una página nueva (`add_moduleinfo`),
nunca actualiza una existente.** Para reemplazar el contenido de una lección,
borra primero la cmid actual (`local_ia_moodle_editor_delete_module`) y luego
añade; llamar `add_page` sobre una lección existente produce un duplicado. El
quiz de la sección se mantiene intacto: solo se borra la página.

Las funciones del MCP (`moodle_*`) son solo la lista de `tools/list` — el
plugin registra webservices que el MCP NO expone (en este caso
`local_ia_moodle_editor_delete_module`). Cuando el tool que necesitas falta,
llámalo directamente por REST con la token de Moodle:
`?wstoken=<TOKEN>&wsfunction=local_ia_moodle_editor_{...}&moodlewsrestformat=json`.
Antes de asumir la semántica de un tool del plugin (¿crea o actualiza?, ¿borra?),
lee su fuente en el host:
`/var/www/moodle-local-html/public/local/ia_moodle_editor/classes/external.php`
y `db/services.php` (lista las funciones y su `type`).

Ver `references/mcp-http-client.md` para un wrapper python reutilizable
(handshake + tools/list + tools/call por `curl`, con parseo de event-stream).

Delegar el análisis/generación de contenido a la V100 con `delegate_task`: el
provider de delegación ya está configurado en `~/.hermes/config.yaml` bajo
`delegation` (qwen3.8-35b-a3b vía ninfer `:8090`); estructura el trabajo en
subagentes paralelos y pásales el JSON de estructura como contexto para no
llenar tu propio contexto.

Tres trampas al delegar en esta infra:

- **Comprueba que ninfer responde ANTES de despachar.** El backend puede estar
  caído, suspendido (`--model-suspend`) o sirviendo en otro puerto distinto del
  `:8090` de la config (aquí apareció en `:8091`). `curl :8090/v1/models` y, si
  responde, una petición real de chat a secas; cuando está suspendido la
  primera petición tarda 45-70 s en recargar el modelo — dale timeouts
  generosos, no concluyas que está roto por un timeout de 60 s.
- **`delegate_task` rechaza task objects que lleven `output_schema`** con
  «could not be parsed as JSON» aunque el JSON valide en Python. Omite
  `output_schema` y deja que el subagente responda en prosa; el resultado
  reentra igualmente y la validación estructural no compensa cinco reintentos.
- Pasa el `context` como una sola línea (sin saltos de línea reales dentro del
  string): los objetos de la tarea viajan como un string JSON y un `\n`
  literal rompe el parser del tool.

