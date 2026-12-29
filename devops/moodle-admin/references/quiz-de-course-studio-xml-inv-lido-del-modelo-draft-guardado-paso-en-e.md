# Quiz de course-studio: "XML inválido del modelo" (draft guardado, paso en error)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Síntoma: el paso `sN_quiz` falla con `XML inválido del modelo; borrador guardado
para corrección manual` y el job se detiene justo después de publicar la lección
del módulo anterior. El `syllabus`/`page` funcionan: solo rompe el XML del quiz.

Diagnóstico (no adivinar): el payload real está en el artefacto del job,
`data/<job>.json` → `results["<paso_quiz>"]["xml"]` (la clave es la del plan,
`sn_quiz`). Cárgalo con Python e intenta `ET.fromstring()` sin red: el error del
parser (`mismatched tag`, `no element found`) es la causa raíz y sustituye a
cualquier hipótesis sobre Moodle. Los dos defectos que produce el LLM en la
práctica:

- cierre mal nombrado: `</feedback>` cerrando `<generalfeedback>` (y variantes
  `</answer>` por `<answers>`);
- bloque abierto sin cerrar (p. ej. `<feedback>` sin `</feedback>` antes de
  `</answer>`), también al truncarse la respuesta por `max_tokens`.

Solución en `mcp-servers/moodle-ia-mcp/app.py`: `_balance_tags()` (escáner de
etiquetas con pila; cierra los hijos pendientes antes de un cierre de ancestro,
empareja por sufijo `feedback`↔`generalfeedback` y descarta cierres huérfanos)
integrada en `_salvage_quiz_xml()`, que prueba en orden: original → equilibrado →
recorte `<question>..</question>` envuelto en `<quiz>` → equilibrado del recorte →
escape de `&` → reconstrucción pregunta a pregunta. Solo si todo falla se lanza
el error y se pide regeneración al LLM.

Reglas al tocar esto:

- `_balance_tags()` debe ser **idempotente**: aplicar a un XML ya válido tiene que
  devolverlo byte a byte (probar con el XML de un job que importó bien).
- Trata `<!\[CDATA\[.*?\]\]>`, comentarios y `<?...?>` como opacos en el escáner,
  y detecta autocierre por `raw.endswith("/>")`, no por grupo de regex: hay `/>`
  dentro de atributos (`href="http://..."`).
- Verifica el arreglo contra el payload real del job antes de reconstruir la
  imagen; después `docker cp` + `docker exec -w /app -e PYTHONPATH=/app` para
  probar dentro del contenedor.

Despliegue del MCP (`docker compose build moodle-ia-mcp && docker compose up -d`
se corta como "long-lived process"): recrear a mano y comprobar que el código
nuevo está dentro:

```bash
cd ~/produccion/ia-services-stack
docker compose build moodle-ia-mcp
docker stop moodle-ia-mcp && docker rm moodle-ia-mcp
docker compose create moodle-ia-mcp && docker start moodle-ia-mcp
docker exec moodle-ia-mcp python -c "import app; print(hasattr(app,'_balance_tags'))"
```

Cierre: `POST /api/jobs/<id>/retry` con `{}` reanuda los `pending_keys` (no
republica lo ya `ok`). Éxito = en el log `Quiz generado (5 preguntas)` +
`Quiz importado · instancia=<id>` sin errores, y `Plan completado`.

