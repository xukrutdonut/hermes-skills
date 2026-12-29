# Bulk forzado de TODAS las entradas (cola vacía pese a haber posts)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


- `fetch_posts_to_review` solo trae posts cuyo `_editorial_review_status` es
  `NOT EXISTS` o igual a `pending` (y `_editorial_retry_count < RETRY_MAX`, y
  no `_editorial_skip=1`). Si TODAS las publicadas ya están `reviewed`, la
  cola devuelve 0 aunque haya 334 posts: NO es un fallo de red.
- Auditar antes: un `wp eval-file` que cuente por valor de `meta_value` del
  meta `_editorial_review_status` (ej. `REV reviewed 334 / PUBLISH 334`)
  confirma que todas están hechas; 0 `NOFLAG`/`SKIPPED`.
- **Antes de reencolar, respalda las propuestas que ya existen**: el reproceso
  pisa `_editorial_rewritten_content` y no queda rastro del pase anterior. Un PHP
  que recorra las publicadas y emita JSON con `id, title, score, summary,
  pstatus, applied, acc_items, citas, content` deja además el censo de calidad
  del pase viejo, que es lo que el usuario te va a pedir comparar (medido sobre
  las 334: 43 ítems de acordeón, 33 de un solo ítem, 66 entradas sin ninguna
  cita). Escribe el volcado **fuera del docroot** (ver trampa `public_html`).
- Para reprocesarlo todo en bloque, resetea el meta de las publicadas: PHP con
  `update_post_meta(ID,'_editorial_review_status','pending')` +
  `update_post_meta(ID,'_editorial_retry_count',0)` por cada `post_type='post'
  AND post_status='publish'` y `wp eval-file`, respetando las que tengan
  `_editorial_skip='1'`. Sin resetear `_retry_count`, las entradas que llegaron a
  `RETRY_MAX` quedan excluidas aunque pongas `pending`.
- Lee el **env real del servicio** antes de calcular cuota o ETA: los defaults del
  módulo (`DAILY_LIMIT=10`, `WORK_WINDOW=23:00-07:00`, `CYCLE_INTERVAL_HOURS=24`,
  `BATCH_SIZE=350`) no son los del despliegue, que suele llevar
  `DAILY_LIMIT=1000000`, `WORK_WINDOW=00:00-24:00`, `CYCLE_INTERVAL_HOURS=0.25`,
  `BATCH_SIZE=400`, `NUM_WORKERS=2` y `GPU_IDLE_REQUIRED=false`. Con eso el lote
  corre 24/7 y **no cede la GPU** cuando el usuario usa ninfer: dilo y ofrece
  `GPU_IDLE_REQUIRED=true` o `NUM_WORKERS=1` en vez de descubrirlo él a las dos
  horas.
  `docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' $CID | grep -E 'DAILY_LIMIT|WORK_WINDOW|CYCLE_INTERVAL|NUM_WORKERS|GPU_IDLE|BATCH_SIZE|TEST_MODE'`
- `TEST_MODE=true` **solo** obvia franja horaria y probe de GPU: no desactiva el
  guardado, así que no lo leas como «el ciclo está en seco».
- Para no esperar al siguiente ciclo después de reencolar, fuerza el servicio con
  la MISMA imagen: `docker service update --force --image <tag> --with-registry-auth
  wp-editorial_reviewer` (`main()` corre un ciclo al arrancar).
- Ejecutar PHP remoto: scalearlo desde la ruta directa (sin proxy) al hosting
  `/home/u691704582/tmp/`. Validar la clave LLM real con
  `docker exec $CID printenv LLM_API_KEY | base64 -w0` (la pantalla la
  enmascara como `sk-c67...1870`) antes de sobrescribir el yml.

