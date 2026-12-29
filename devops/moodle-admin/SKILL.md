---
name: moodle-admin
description: "Moodle admin: theme CSS, plugin pages, deploy+verify."
version: 1.1.0
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [moodle, cms, theme, css, responsive, shared-hosting]
    related_skills: [hostinger-shared-hosting-deploy]
---

# Moodle Administration & Debugging

Moodle 4.x+ on shared hosting or self-hosted: theme responsiveness, CSS overrides, frontpage layout, version ID, plugin pages (block, report). Work on the live install over SSH; deliverable is the change deployed with caches purged, not a patch.

**Know which install is production before editing.** Production = Hostinger, `https://moodle.neuropedialab.org` (server `hcdn`, SSH alias `hostinger`). Docker stack `moodle-rpi-stack` on `.105` (image `moodle:5.2-php83`, ports 8002/8003, DB `moodle_neuropedia`) is a TEST clone, not that domain. A newer production install serves `https://opopuntos.com` (Moodle 5.3, see `references/hostinger-new-site-deploy.md`); never cross-apply DB creds or `config.php` between Hostinger sites. `moodle-ia-mcp` on `:8097` uses `MOODLE_URL=https://moodle.neuropedialab.org`, so every `moodle_*`/REST call with that token edits PRODUCTION (incl. `local_ia_moodle_editor_delete_module`). Before bulk structure work confirm target via `core_webservice_get_site_info` (`sitename`/`siteurl`).

Plugin repo keep-vs-archive: a repo on GitHub doesn't imply installed anywhere; check each install with `find <moodle-root> -maxdepth 3 -iname "*<plugin>*"` over local/mod/block.

**Live-code labs (bash/Jupyter) can't run on Hostinger** (no root/Docker/systemd). Host the env on your own hardware, add it as a **URL resource** (open in new tab + completion tracking). Recipe (verified: container `moodle-jupyterlab` at `192.168.0.100:8098`, access `http://192.168.0.100:8098/lab?token=<TOKEN>`): single `jupyter/base-notebook` container (multiarch), `8098:8888`, fixed `JUPYTER_TOKEN=<TOKEN>`, `JUPYTER_ENABLE_LAB=yes`, course exercises dir mounted as `/home/jovyan/work`, attached to external network (e.g. `ia-services-stack_default`), `restart: unless-stopped`. LAN IP isn't internet-reachable: offer Colab/JupyterLite (`%%bash`) in the same page.

**Relocating the lab to Docker Swarm (rpi5, `raspberrypi5-2-manager`, `.105`):**

- `jupyter/base-notebook` has an **arm64** variant: `docker manifest inspect jupyter/base-notebook | grep arm64` before assuming x86-only fails.
- Bind to gluster (`/mnt/gv1`) needs placement constraint: `gv1` mounted only on `.105` and `.193`, not `.80`. Add `deploy.placement.constraints: [node.hostname==<gv1-node>]`.
- Copy materials into gv1 as `arkantu`: `sudo mkdir` target then `chown arkantu:docker`.
- `.105` `sudo -n` works passwordless (group `sudo`); Khazad `.100` demands a password.
- ARM64 ingress mesh doesn't publish ports reliably (service Running but port absent from `ss -ltn`, HTTP `000`). Publish in **host mode**: `docker service update <svc> --publish-add published=<P>,target=8888,protocol=tcp,mode=host --publish-rm published=<P>,target=8888,protocol=tcp,mode=ingress`, then `--force` recreate. Stale endpoint after daemon restart keeps task `Starting`/`Shutdown` loop; prove via `docker inspect --format '{{json .Endpoint.Ports}}'`/health and Jupyter `/api/status`. Nodes lacked `ipset`: `apt install ipset && systemctl restart docker` before any published port mapped.
- Port `8098` on `.105` is taken by `moodle-course-studio`; use e.g. `8100`. Check `ss -ltn | grep <port>` first.
- Lab IP change (`.100:8098` → `.105:8100`): re-publish the Moodle page — `add_page` can't edit in place; delete and recreate with new URL.

**File-download resources can't be created from this token**: `local_ia_moodle_editor` exposes only page/lesson/quiz/section/delete webservices; `core_file_upload`, `mod_resource_*`, `core_files_get_files` return `accessexception`. Embed CSV/code in a **page** (`add_page`, readonly `textarea`); for a real archive scp to a public docroot on Hostinger and link it (verify `curl -sI`).

## Identifying version and active theme

1. **Version**: grep `version=20YYMMDD` in inline JS or footer `download.moodle.org/mobile?version=` URL. E.g. `version=20260420` → Moodle 4.5.2.
2. **Theme**: grep `theme_<name>/` in pluginfile URLs or `styles.php/<theme>/` in the CSS link; CSS served from `/theme/styles.php/<theme>/<rev1>_<rev2>/all`.
3. **Body classes**: `limitedwidth`, `pagelayout-frontpage`, `uses-drawers`, `format-site`, `notloggedin` decide which CSS applies.

## Fetching page HTML/CSS when DNS is stale or proxied

```bash
dig +short <domain> @8.8.8.8
curl -sL --resolve <domain>:443:<public-ip> https://<domain>/ > page.html
CSS_URL=$(grep -oP 'href="([^"]*styles\.php[^"]*)"' page.html | head -1 | grep -oP 'https://[^"]*')
curl -sL --resolve <domain>:443:<public-ip> "$CSS_URL" > theme.css
```

## Diagnosing CSS responsiveness bugs statically

Symptom: broken on mobile with correct viewport meta → CSS specificity conflict between base rule and media-query override, both `!important`.

```bash
cat theme.css | tr '}' '\n' | grep -P '<selector-fragment>' | head -20
cat theme.css | tr '}' '\n' | grep -P '@media.*max-width.*(767|575|480)' | head -20
```

With both `!important`, higher specificity wins regardless of source order; a media query does NOT increase specificity. Common pattern: base `.pagelayout-frontpage .card.dashboard-card` (0,2,1) beats mobile `.pagelayout-frontpage .dashboard-card` (0,2,0).

## Applying CSS fixes

Custom SCSS/CSS field: Administración del sitio > Apariencia > Temas > <Theme> > Ajustes avanzados > SCSS personalizado. Moove keys: `theme_moove/scss` (after/variables — use for overrides), `theme_moove/scsspre` (before).

Never hand-edit `theme/moove/scss/` (overwritten on upgrade). Write the override into the config key via CLI:

```php
define('CLI_SCRIPT', true);
require('/path/to/moodle/config.php');
require_once($CFG->libdir . '/clilib.php');

$old = (string) get_config('theme_moove', 'scss');
file_put_contents('/home/user/theme_moove_scss_backup_' . date('Ymd_His') . '.txt', $old);

$css = <<<'CSS'
@media (max-width: 767.98px) {
    .pagelayout-frontpage .card.dashboard-card,
    .pagelayout-coursecategory .card.dashboard-card {
        width: 100% !important;
        max-width: 100% !important;
        margin: 1rem 0 !important;
        box-shadow: none !important;
    }
}
CSS;

set_config('scss', $css, 'theme_moove');
purge_all_caches();
```

Run from the **Moodle code root** (where `config.php` lives): `cd $MOODLEROOT && php /home/user/fix.php`. On Hostinger the docroot (`public_html`) may symlink to `<root>/<moodledir>/public`; `admin/cli/cfg.php` resolves only from the real root (symlink fails with "Could not open input file: admin/cli/cfg.php"). Locate root by finding `config.php`.

Verify stored value: `php admin/cli/cfg.php --component=theme_moove --name=scss`.

Fix pattern for specificity bugs: match the base selector exactly, inside the media query:

```scss
@media (max-width: 767.98px) {
    .pagelayout-frontpage .card.dashboard-card,
    .pagelayout-coursecategory .card.dashboard-card {
        width: 100% !important;
        max-width: 100% !important;
        margin: 1rem 0 !important;
    }
}
```

Purge caches after saving: Administración del sitio > Desarrollo > Purgar cachés, or `php admin/cli/purge_caches.php` via SSH.

### Verifying the fix headlessly (Chrome CDP)

```bash
google-chrome --headless=new --remote-debugging-port=9337 --no-sandbox \
  --disable-gpu --disable-dev-shm-usage --ignore-certificate-errors \
  --host-resolver-rules="MAP moodle.example.org <real-ip>" \
  --user-data-dir=/tmp/cdp-prof about:blank
```

Over CDP: `Emulation.setDeviceMetricsOverride` `{width, height, deviceScaleFactor:1, mobile:true}`, evaluate `getComputedStyle(card).width`/`.maxWidth` and `document.documentElement.scrollWidth`. Expect `scrollWidth == vw` and card width ≈ viewport − padding. Pitfall: a reused profile dir serves the cached stylesheet — use a FRESH `--user-data-dir` (or `Page.reload` `ignoreCache:true`) after purging. Don't `pkill -f` broadly (kills your shell); unique port per run or kill the exact PID.

## Plugin pages: visual QA without a Moodle login

**Pass 1 — static harness (layout, JS, styling).** Flatten the page to standalone HTML: replace every `<?php ... ?>` with a literal fixture, drop config/login includes, inline a real JSON payload from the plugin's data function. Serve from the dir holding the plugin's JS assets so relative `src` paths resolve; drive the real browser and assert DOM invariants:

```bash
cd <plugin-dir> && python3 -m http.server 8811 --bind 127.0.0.1 &
# count series rectangles, count KPI nodes, assert scrollHeight == clientHeight
```

Keep flattening in a committed `render_harness.py`, rerun after every edit. Grep output for leftover `<?php` before trusting a render (renders as blank text).

**Pass 2 — live DB probe (data + anonymity).** With `CLI_SCRIPT` + `config.php`, call the plugin's data function against the real DB, print only aggregates:

```php
define('CLI_SCRIPT', true);
require('/path/to/config.php');
require_once($CFG->dirroot . '/blocks/<plugin>/lib.php');
$course = $DB->get_record('course', ['id' => <id>], '*', MUST_EXIST);
$payload = <plugin_data_function>($course, ...);
print_r(array_keys($payload));   // and per-element keys
```

`array_keys()` of payload and one element proves no user names/id lists remain.

## Anonymising plugin output

Strip identifying fields in the **server-side payload builder**, not the template. In `lib.php` remove `userids`/`students` arrays; emit per-bucket counts only (`{key, label, count}` + totals). Verify with `grep -rn "userids\|\['students'\]"` over the plugin's PHP/JS and the `array_keys()` probe. Chart legends never carry student names.

## Fitting a plugin page into its iframe

Size the chart from the container on load and resize (never fixed `width`/`height`); add `@media (max-height:430px)` hiding the note, collapsing KPIs to one row, title to one line — keeps room in 480x300 and 900x220 frames. Clamp long titles with `-webkit-line-clamp:2`. Y axis: ~10-15% headroom above tallest value or the top label clips.

## Old Highcharts builds: plotLine labels don't render

Highstock **5.0.9** silently ignores `yAxis.plotLines[].label` (line draws, label never a DOM node; `chart.yAxis[0].plotLinesAndBands[0].label` undefined). Prove with a throwaway `Highcharts.chart()` in the console. Annotate manually:

```js
var lbl = null;
function drawLabel() {
  if (!chart) { return; }
  if (!lbl) { lbl = chart.renderer.text(text, 0, 0).css({fontSize: '10px'}).add(chart.plotGroup); }
  lbl.attr({x: chart.plotLeft + 4, y: chart.yAxis[0].toPixels(value) - 4});
}
// chart options: events: {load: drawLabel, redraw: drawLabel}
```

`toPixels()` + `plotLeft` keeps it glued across resizes; fixed `y` drifts when the iframe height changes.

## Counting monthly active students from the log store

"Active this month" from `{logstore_standard_log}` alone (`courseid`, `timecreated` window, `userid > 1`), **never** joined to current enrolment. Exclude staff via role archetypes (`manager`, `coursecreator`, `editingteacher`, `teacher`) over the whole context path + site admins, passed as `NOT IN` via `$DB->get_in_or_equal($staff, SQL_PARAMS_NAMED, 'staff', false)`. Dedup per month (`DISTINCT userid`); keep a global `$seen` set when payload reports period totals. Default horizon 6 months, clamp 1-24, lowered to what course start supplies; accept `?months=`/`?days=` for old links. KPI "Sin actividad" = months with value 0, not enrolled−active.

## URL-driven period, verified without browser login

Keep the window mapping in **one** lib.php helper shared by page and probes:

```php
function block_analytics_graphs_resolve_window(int $days, int $months, int $coursestart = 0): int
// days -> ceil(days/30) months, months wins if given, default 6, clamp 1-24,
// then trim to log-store retention AND to months since course start
```

Course-start trim matters: `days=365` on a course created last July would paint seven empty bars.

Prove the real page honours the parameter **without login** — CLI with faked request and admin session:

```php
define('CLI_SCRIPT', true);
require('/path/to/config.php');
\core\session\manager::set_user(get_admin());
$_GET = ['id' => 24, 'days' => 90]; $_REQUEST = $_GET;
chdir(dirname($page));            // the page opens '../../config.php' relatively
ob_start(); include($page); $html = ob_get_clean();
// assert: substr_count($html, '<select') === 0, and read the subtitle <span>s
```

`chdir()` into the plugin dir is mandatory (else `Failed opening required '../../config.php'`). Exercises `require_login()`, capabilities, window helper and payload in one shot.

## Showing a plugin chart to non-logged-in visitors

> Detalle completo en `references/showing-a-plugin-chart-to-visitors-who-are-not-logged-in.md` (movido 2026-12-18, aligerado).
>
> `require_login()` + `require_capability()` is the wrong gate when a report must be

## Editing course structure and content via CLI

Bulk work (section names/summaries, lesson pages, quizzes, moving modules) via PHP CLI against `config.php`, verified by reading the course back through the web service. Two rules: `course_update_section()` and `core_course_update_sections` return success but silently do **not** persist `summary`/`name` on `topics` courses (write with `$DB->set_field()` + `rebuild_course_cache()` + `php admin/cli/purge_caches.php`); exit code 0 is never verification — compare live structure against source JSON and report `correctos: N/M`.

Probe schema first (`array_keys($DB->get_columns('<table>'))`); every diagnostic query in its own try/catch printing `$e->debuginfo`, else one renamed column aborts with content-free "Error al leer de la base de datos".

See `references/course-structure-cli.md` for snippets: section writes, linked-list walk for lesson page order, quiz slot counting via `question_references`, question-category lookup across contexts, duplicate `contenthash` detection, cron step clearing `deletioninprogress`. It also carries verification: real module order from `sequence`, grade-book repair (aggregation + course total over 10), `quiz.attempts`, resource file counts, student-view check. An audit green is worthless until false positives in the auditor are ruled out (§8: sequence-order trap, one finding per section). Redirect long audit output (`ssh ... 'php x.php' > /tmp/aud.out`) and read with `read_file` — a whole-course audit is 150+ lines and ssh output truncates.

## Publishing the course-studio plugin as its own repo

`moodle-course-studio` lives in monorepo `~/produccion/ia-services-stack` (public, `xukrutdonut/ia-services-gpu-stack`). "Upload the plugin" = standalone repo via `git subtree split`:

```bash
cd ~/produccion/ia-services-stack
git subtree split --prefix=moodle-course-studio -b mcs-standalone
git worktree add ~/.hermes/cache/scratch/mcs mcs-standalone
# add standalone extras (docker-compose.yml, README notes), commit there
gh repo create xukrutdonut/moodle-course-studio --public --description "..."
cd ~/.hermes/cache/scratch/mcs
git push https://github.com/xukrutdonut/moodle-course-studio.git mcs-standalone:main
cd ~/produccion/ia-services-stack && git worktree remove ~/.hermes/cache/scratch/mcs --force && git branch -D mcs-standalone
```

Trap: worktree inherits parent remotes — `git remote add origin …` silently does nothing and `push -u origin …` hits the stack repo (non-fast-forward). Push by **explicit URL**, never `push --force` into the stack. Verify by blob SHAs: `git ls-tree -r mcs-standalone` vs `gh api 'repos/<owner>/<repo>/git/trees/main?recursive=1'`. Runtime `data/` and `__pycache__/` already gitignored.

## Monitor de generación activa (jobs lanzados por API incluidos)

La pestaña de planificación no puede depender de `pollJob()`: un job lanzado por `POST /api/jobs` desde curl o cron no existe en el `localStorage` del navegador.

- `GET /api/activity` (`activity_snapshot()` en `server.py`) devuelve jobs con `status` `running`/`queued`/`interrupted` **o** presentes en `LIVE`, con `step`/`step_label` (resueltos desde `plan[key].kind` y `section_num`, porque `steps[]` no lleva esos campos), `steps_ok/steps_total`, `pending`, `step_elapsed`, `age` y `last_msg` (última entrada de log con nivel `ok|warn|error`, no la última a secas).
- La UI sondea `/api/activity` cada 4 s desde `boot()` y pinta `#liveBar` (sticky, todas las pestañas) con chip `generando`/`en pausa`, etiqueta `esta pestaña` vs `externa (API)`, mini barra y acciones Ver, Cancelar, Reanudar. `Ver` adopta el job (`S.jobId` + `pollJob()`), así que el progreso detallado funciona para jobs ajenos.
- Solo se listan jobs activos o reanudables; `done`/`error`/`cancelled` se consultan en Historial.

## Reanudar una generación de course-studio interrumpida por un reinicio

> Detalle completo en `references/reanudar-una-generaci-n-de-course-studio-interrumpida-por-un-reinicio.md` (movido 2026-12-18, aligerado).
>
> Síntoma: el contenedor muere a mitad de generación y al volver a arrancar no

## Quiz de course-studio: "XML inválido del modelo" (draft guardado, paso en error)

> Detalle completo en `references/quiz-de-course-studio-xml-inv-lido-del-modelo-draft-guardado-paso-en-e.md` (movido 2026-12-18, aligerado).
>
> Síntoma: el paso `sN_quiz` falla con `XML inválido del modelo; borrador guardado

## Leer el estado de Moodle desde el host (sin SSH ni PHP)

El MCP expone un puente HTTP en el propio studio:

```bash
curl -s -X POST http://localhost:8098/api/call -H 'Content-Type: application/json' \
  -d '{"name":"moodle_get_course_structure","arguments":{"course_id":27},"timeout":120}'
```

Mismo patrón para `core_course_get_contents` (`{"courseid":N}`), cualquier función del plugin y `local_ia_moodle_editor_delete_module`. Reduce la respuesta en Python (secciones → `cmods`, cuenta `(modname, name)`) en vez de ojearla: el JSON completo son miles de líneas y se trunca.

Fuente según la pregunta: `GET /api/jobs/<id>` y `data/*.json` dicen qué creía el motor que había hecho; `/api/call` contra Moodle dice qué existe. Un `status: done` sin lectura de vuelta no es verificación. Si el paso quedó a medias, `POST /api/jobs/<id>/retry` con `{}` reanuda solo los `pending_keys` — no relances el job entero, porque republica lo que ya estaba `ok`.

## Hablar con el MCP de Moodle directamente (streamable HTTP, sin el bridge 8098)

> Detalle completo en `references/hablar-con-el-mcp-de-moodle-directamente-streamable-http-sin-el-bridge.md` (movido 2026-12-18, aligerado).
>
> El studio (`:8098/api/call`) no siempre está arriba, pero el contenedor

## Módulos duplicados tras una ejecución abortada

Una ejecución muerta a mitad deja los módulos ya creados; el reintento, si no ve `results[key]["published"]`, los recrea y el curso acaba con pares duplicados (lección+quiz). Los duplicados son siempre los de **cmid más bajo** (grupo contiguo de la ejecución muerta); la secuencia buena es la del tramo alto.

`core_course_delete_modules` **no** está expuesta en el servicio externo (`accessexception`): usa `local_ia_moodle_editor_delete_module` con `{"cmid": N}`, una llamada por módulo, vía `/api/call`.

Procedimiento: lista módulos con `moodle_get_course_structure`/`core_course_get_contents`, agrupa por `(modname, name)` con `collections.Counter`, y **confirma con el usuario qué grupo se borra** antes de eliminar. Tras el borrado, vuelve a leer el curso y exige `duplicados: ninguno` más el recuento por tipo esperado; un borrado que devuelve `null` por cmid no prueba nada.

## Instrumento de investigación con `mod_questionnaire`

Reparto instalador/escribir vs extractor/leer: solo el instalador escribe; el exportador lleva `define('CLI_SCRIPT', true)` y ni un `insert_record`. Backup SQL antes de la primera escritura; sello de idempotencia en cada objeto (buscar por nombre antes de crear; reutilizar la instancia `enrol` self del curso).

Verifica con formularios renderizados de verdad (cuenta de `radio`/`textarea`/`checkbox` en `mod/questionnaire/complete.php`) y una exportación end-to-end sobre una respuesta sintética que después borras: estado final 0 respuestas. Seudonimiza con el **mismo salt** que los datos históricos.

Ver `references/questionnaire-research-instrument.md` para el esquema de `questionnaire`, el bloque de auto-matriculación por código y las trampas de `status`/`is_self_enrol_available`.

## Known theme bugs

- `references/moove-css-specificity-bug.md`: bug de responsividad de course-cards en frontpage de Moove (conflicto de especificidad base vs media query móvil).
- `references/moove-theme-rebrand.md`: rebrand corporativo completo de un sitio Moove (paleta via `config_plugins`, logo/favicon regenerados, overrides de navbar/footer, SCSS idempotente, verificación de favicon a nivel de píxel).
- `references/hostinger-new-site-deploy.md`: deploy de un NUEVO sitio Moodle en Hostinger shared hosting (descarga por git desde el mirror GitHub, probe PHP por dominio, DB solo hPanel, moodledata fuera del docroot).

## Key pitfalls

> Detalle completo en `references/key-pitfalls.md` (movido 2026-12-18, aligerado).
>
> 1. **DNS resolution to local proxy** — Moodle sites behind a reverse