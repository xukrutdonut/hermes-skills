# Probar cambios del reviewer sin desplegar (patrón)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


- Antes de reconstruir la imagen, ejecuta el código nuevo contra el entorno
  REAL del servicio en un contenedor desechable:
  1. `docker service inspect wp-editorial_reviewer --format '{{range .Spec.TaskTemplate.ContainerSpec.Env}}{{println .}}{{end}}' > /tmp/env_rev.env`
     y `chmod 600` (bórralo al acabar: lleva credenciales de Hostinger).
  2. `docker run --rm --env-file /tmp/env_rev.env --entrypoint python3
     -v /home/arkantu/wp-editorial-assistant:/app
     -v /tmp/test_x.py:/tmp/test_x.py -w /app -e PYTHONPATH=/app
     <imagen> /tmp/test_x.py`.
- `PYTHONPATH=/app` es obligatorio con el script en `/tmp`: `sys.path[0]`
  pasa a ser `/tmp` y `import editorial_reviewer` muere con
  `ModuleNotFoundError`.
- Arnés ya escrito y probado: `scripts/harness_post.py` (se monta en `/h.py`).
  Captura siempre la propuesta y solo escribe si `HARNESS_SAVE=1`; imprime las
  refs con su `abstract_len`/DOI, el crudo ANTES de `sanitize_citations` (spy) y
  los ítems de acordeón medidos. Para una sola entrada: cambia `HARNESS_PID`.
- La imagen del servicio corre **Python 3.11**: un backslash dentro de la
  expresión de un f-string (`f"{len(re.findall(r'\[zotpress', c))}"`) es
  `SyntaxError` y tira la prueba entera. Calcula ese valor en una variable previa.
- Sin `--env-file` la prueba miente: hereda defaults y falla por rutas y
  puertos equivocados (SSH a Hostinger sin credenciales, `ZOTERO_MCP_URL`
  a un puerto muerto).
- Orden: primero las funciones puras en local (`sanitize_citations`,
  `ensure_bibliography`, `_abs_url`), después lo que toca red y LLM.
- `editorial_reviewer.py` **no tiene CLI** y el `test_one.py` de este host es del
  PASE DE MEDIOS (`TEST_ID=<id>`), no del reviewer: el `test_one.py --post-id
  --dry-run` documentado es del perfil webui y aquí no existe. Para un pase
  individual sin escribir en el sitio: script con `import editorial_reviewer as
  R`, sustituir `R.save_editorial_revision_proposal` por un captor,
  `p = R.fetch_post_by_id(PID)` (ya trae id/title/content/links/has_zotpress/
  char_count) y `R.process_single_post(0, 1, p)`.
- `--env-file` sí, xargs/`$(...)` no: `LLM_ENDPOINTS_JSON` lleva `[{"url":...}]`
  y el shell le come comas y comillas. Sanear con
  `docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' $CID | grep
  -E '^[A-Z_][A-Z0-9_]*=' > /tmp/acc_env.txt` sobre fichero.
- Al sanear, incluir **`SOCKS_PROXY`** más `OCR_*` y `VISION_MODEL`: si se filtra
  solo por prefijos tipo `LLM_|SSH_|WP_` el OCR muere con `Connection refused`,
  salen las figuras sin descripción y la prueba miente.
- La red de compose (`wp-editorial_default`) **no es attachable**:
  `docker run --network wp-editorial_default` da PermissionDenied. Con `--network
  host` el contenedor alcanza hosting y LLM sin problema.
- Montar `/data` en un tmp (`-v /tmp/x:/data`, `EDITORIAL_STATE_DIR=/data`) para
  no mover el contador real de cuota durante la prueba.
- El `build_and_push.sh` del perfil webui **no existe** aquí: build manual
  `cd ~/wp-editorial-assistant && docker build -q -t
  192.168.0.101:5555/wp-editorial-reviewer:<tag> . && docker push ...` (≈6 s con
  cachas; el `COPY . .` bustea solo). Desplegar con `docker service update
  --image ...:<tag> --with-registry-auth --force`; el yml sigue en `:latest`, así
  que solo se puede volver atrás con update, nunca con stack deploy.
- Clave de aplicado = `_editorial_applied_date` (NO `_editorial_applied_at`):
  con la clave errónea el audit da 0 aplicados y la conclusión sale inversa.

