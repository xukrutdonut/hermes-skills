# Reanudar una generación de course-studio interrumpida por un reinicio

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Síntoma: el contenedor muere a mitad de generación y al volver a arrancar no
continúa. Causa: los jobs quedan en `status="running"` en el JSON de `data/`
pero el hilo que los ejecutaba ya no existe — el estado en disco miente. Un
`grep` del plan contra `steps[].status == "ok"` es la única verdad de dónde se
quedó.

El motor (`server.py`) resuelve esto con:

- `LIVE` (set en memoria) + `is_live(jid)`: distingue jobs vivos de huérfanos;
nunca decidas por `job["status"]`.
- `recover_jobs()` llamado desde `main()` **antes** de `serve_forever()`: marca
los pasos colgados como `interrupted` y reanuda los `running`/`queued` que no
estén en `LIVE`. `AUTO_RESUME=0` lo desactiva y deja el job listo para
reanudar a mano.
- `pending_keys(job)` / `retry_job(job, keys=None)`: sin `keys` reanuda *todos*
los pendientes (`plan` − `ok`), no solo los que acabaron en `error`.
- guardas de idempotencia en las ramas `page` y `quiz`: si
`results[key]["published"]` ya es true, el paso se marca `ok` sin republicar
ni duplicar el quiz en Moodle.
- `run_plan()` envuelto con `LIVE` para que el mismo job no corra dos veces.

Despliegue (no hay compose: `docker run` con estos flags, o se pierde la red):

```bash
docker build -q -t moodle-course-studio:latest .
docker rm -f moodle-course-studio
docker run -d --name moodle-course-studio --restart unless-stopped \
  --network ia-services-stack_ia-routing-stack -p 8098:8098 \
  -e MCP_URL=http://moodle-ia-mcp:8097/mcp -e MOODLE_PUBLIC_URL=https://moodle.neuropedialab.org \
  -e CALL_TIMEOUT=1800 -e PORT=8098 -e DATA_DIR=/data/jobs -e AUTO_RESUME=1 \
  -v $PWD/data:/data/jobs moodle-course-studio:latest
```

Verificación: el arranque debe imprimir `[studio] reanudados N job(s)` y el log
del job `Reinicio del servicio detectado` + `Reanudando desde el último paso
completado · pendientes: ...`. Confirma después que el paso que estaba a medias
pasa a `ok` con contenido nuevo (ej. `publicada · 7315 chars`).

Trampa asociada: `/api/health` sondaba el MCP con timeout largo y **se quedaba
bloqueado 30 s** durante una generación (el lock del cliente MCP está tomado)
→ `BrokenPipeError` en los logs y healthcheck en falso negativo. Ahora la sonda
rápida intenta el lock con 0.25 s y, si está ocupado, responde `mcp: true` +
`live_jobs`; `?deep=1` fuerza la comprobación completa. Respuesta <0.3 s incluso
generando.

