---
name: neuropediatoolkit-suite-apps
description: "Mantener y desplegar apps de neuropediatoolkit-suite."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [neuropediatoolkit, haizea-llevant, hostinger, ftp, deploy, static-app]
    related_skills: [hostinger-shared-hosting-deploy]
---

# Apps de neuropediatoolkit-suite

## When to Use

- El usuario pide cambiar, arreglar o verificar una app de
  `neuropediatoolkit-suite/apps/` (típicamente **haizea-llevant**).
- Hay que **desplegarla** en `neuropediatoolkit.org/app/<app>/` (FTP
  Hostinger) o comprobar qué versión está viva.
- Aparece una duda de caché ("hice el cambio pero sigo viendo lo viejo"),
  del bump `?v=` de los assets, o de `gate.js`.
- Hay que tocar, construir o desplegar **neurobloom** (`apps/neurobloom/`,
  4 juegos Next.js): ver su sección más abajo.
- NO para el caso WordPress/media de Hostinger → usa
  `hostinger-shared-hosting-deploy`.

Úsala al modificar, verificar o desplegar cualquier app de
`/home/arkantu/workspace/neuropediatoolkit-suite/apps/<app>` (estáticas,
sin backend) y en particular **haizea-llevant**. Para el FTP en general,
la conectividad y el caso WordPress, la skill canónica es
`hostinger-shared-hosting-deploy`; esta añade las convenciones del suite.

## Estructura y convenciones del suite

- La raíz del suite es **monorepo público**: `git` en la raíz con
  `origin = https://github.com/NeuropediaLAB/neuropediatoolkit-suite.git`,
  rama **`main`**, y las apps de `apps/` versionadas como ficheros planos
  (no submódulos). `git add -A && git commit && git push origin main`
  desde la raíz publica todo el suite (el usuario prefiere auto-push).
- Las apps **ya no tienen repo propio**: los `.git` anidados
  (`apps/haizea-llevant`, `apps/denver-ii`) se retiraron el 2026-10-05 y
  todo su contenido vive en el monorepo; quedan respaldados en
  `neuropediatoolkit-suite/backups/apps-nested-git-20261005/` (ignorado).
  Los repos sueltos de GitHub (`xukrutdonut/haizea-llevant`,
  `xukrutdonut/denver-ii`) son legado: no trabajes contra ellos.
- Pitfall si algún día aparece un `.git` anidado: `git add` en la raíz lo
  registra como **submódulo/gitlink** (modo `160000`) en vez de subir los
  ficheros; hay que apartar el `.git` (`mv apps/<app>/.git <scratch>` →
  `git add` → devolverlo).
- Rutas de trabajo: las apps viven en
  `/home/arkantu/workspace/proyectos/neuropediatoolkit-suite/apps/`
  (la ruta antigua `workspace/neuropediatoolkit-suite` ya no existe; los
  scripts derivan la ruta de su propia ubicación).
- Archivos compartidos en `apps/`: `gate.js` (control de acceso del
  portal) e `index.html` (landing). Las apps lo cargan con
  `<script src="../gate.js"></script>`. **No** lo despliegues salvo que
  lo hayas tocado a propósito.
- Convención de caché: cada app referencia sus assets con query de
  versión — `style.css?v=12`, `script.js?v=12`, `cdc-links.js?v=12`…
  **Súbela (+1) en cada despliegue** de `index.html`; es lo que fuerza la
  recarga en el CDN de LiteSpeed (ver pitfalls).
- Repo de despliegue: `domains/neuropediatoolkit.org/public_html/app/<app>`
  (**con punto**, `neuropediatoolkit.org`). Ojo: `deploy_hostinger.py` del
  raíz usa por error `neuropediatoolkit-org` (con guion); ese directorio no
  existe y el `mkd` silencioso crea basura. Comprueba con `LIST` antes de
  fiarte de una ruta.
- Verifica la ubicación real antes de subir:
  `f.cwd('/domains/neuropediatoolkit.org/public_html/app/haizea-llevant')`
  debe funcionar y listar los archivos de la app.

## Washington U. Neuromuscular (WU)
Espejo completo de neuromuscular.wustl.edu en `apps/knowledgebase/data/wu/` (560 págs). Pipeline en dos capas, ambas idempotentes:
1. **Enlaces**: `scripts/integrate_wu.py` (`--dry-run`) re-extrae gen→páginas y reconstruye el grupo `wu_neuromuscular` + campo `wu` en fichas.
2. **Contenido estructurado**: `scripts/extract_wu.py` parte cada página por encabezados `<h1>–<h4>` y produce `data/wu_content.json` (secciones de enfermedad con sus genes del panel + extracto, anticuerpos anti-X, pruebas de `lab/`); `integrate_wu.py` lo embebe en `api_data.json` bajo `wu_content` y añade el contexto de enfermedad (`h`/`hs`) a cada entrada de `wu`. Se sirve por `GET /api/wu` (endpoint añadido a `api.php`).
Frontend: grupo en HIERARCHY_CLINICA sección 'nm', icono 🏛️, bloque `wuBlock` en renderGeneCard enlazando a `${API}/data/wu/<ruta>` con contexto de enfermedad, y navegador 🏛️ Washington U. en el sidebar (`loadWuView('sections'|'antibodies'|'tests')`, caché `wuCache`).
Despliegue: index.html + api.php + data/*.json + data/wu/ completo vía ftplib (deploy_app.py solo sube primer nivel). El `.gitignore` de data/wu NO debe llevar `*` (excluye subdirectorios y las negaciones no los recuperan). El shim local (`kbserver.py`) debe cubrir `/api/wu` además de `/api/genes` y `/api/groups/`.

## Despliegue (FTP Hostinger)

`scripts/deploy_app.py` del skill sube todos los archivos visibles de la
app y reutiliza las credenciales del `deploy_hostinger.py` del suite (no
las duplica):

```bash
python3 ~/.hermes/skills/devops/neuropediatoolkit-suite-apps/scripts/deploy_app.py haizea-llevant --dry-run
python3 ~/.hermes/skills/devops/neuropediatoolkit-suite-apps/scripts/deploy_app.py haizea-llevant
```

A mano con `ftplib` (patrón validado): `ftp.cwd('/'); cwd` a cada segmento
de `domains/neuropediatoolkit.org/public_html/app/<app>`, luego
`ftp.storbinary('STOR <file>', open(local,'rb'))` y volver a `'/'`.
Pitfall: el constructor `ftplib.FTP(host, user, pass)` ya hace login; un
`ftp.login()` posterior falla con `501 Reauthentication not supported`.
Usa `FTP(host)` + `login(user, pass)` una sola vez (o el constructor y
nunca llames a `login()` después). Credenciales (puerto 21): resueltas por
`_load_creds()` en `deploy_hostinger.py` y `legacy-scripts/upload_ftp.py` —
primero variables de entorno `FTP_HOST`/`FTP_USER`/`FTP_PASS`, si no el
fichero `~/.hostinger_ftp_creds` (`KEY=VALOR`, chmod 600). También
resolvibles con `bwget item 'Hostinger FTP (neuropediatoolkit.org)'` (JSON
con `username`/`password`). **Nunca** devuelvas las credenciales al código:
el repo es público. SSH (p65002) puede no ser alcanzable desde la LAN.

## Verificación (obligatoria tras cada deploy)

1. **md5 local vs remoto con cache-buster** — nunca confíes en el tamaño
   ni en el 200 de una URL sin `?`:
   ```bash
   cd <app> && md5sum index.html script.js style.css
   for f in index.html script.js style.css; do
     curl -s "https://neuropediatoolkit.org/app/haizea-llevant/$f?cb=$$" | md5sum
   done
   ```
   Los md5 deben coincidir. Si `curl` sin query devuelve una versión
   vieja, es **caché del CDN** (el archivo sí subió): no re-subas.
2. **Navegador con URL cache-busted** (`?cb=1`) y comprobaciones por JS
   de la funcionalidad real (no solo "la página carga").
3. `git add -A && git commit && git push` desde el directorio de la app
   (el usuario prefiere auto-push).

## haizea-llevant: mapa de la app

Tabla interactiva de la escala Haizea-Llevant (hitos del desarrollo
0–48 meses) con vídeos CDC "Milestones in Action".

- `index.html` — layout; ids clave: `chartViewport` (viewport con scroll
  del que cuelga `chartArea`), `chart-toolbar` (`zoomOut`, `zoomIn`,
  `zoomFit`, `zoomFocus`, `zoomLabel`), `ageBar`, `ageInput`,
  `videoPanel`/`videoTitle`/`videoNote`/`videoLink`/`videoClose`/
  `videoFrame`. Meta viewport con `maximum-scale=5.0`.
- `script.js` — `HITO_BARS`/`HAIZEA_CDC` globales; `render()`,
  `layoutHitos()`, `placeBar()`, `cdcBarAt()` (resuelve el hito por
  geometría del puntero, así que los enlaces no rompen el arrastre:
  la capa `.hito` va con `pointer-events:none`), `onAgeBar()`,
  `cdcOpen(idx)`, y el módulo **Zoom** (`ZOOM_MIN=1, ZOOM_MAX=5,
  ZOOM_STEP=0.5`, `applyZoom()`, `centerOnAge()`).
- `style.css` — `.hito.has-video::after` (badge ▶), `.chart-toolbar`,
  `.chart-viewport` (`overflow:auto`, `width:calc(var(--zoom,1)*100%)`,
  tope `--img-w` = ancho natural de la imagen para no pixelar), panel de vídeo
  (`sticky` en escritorio, hoja inferior fija <980px).
- `hito-bars.js` — `HITO_BARS` (97 barras: `x0,y0,a0,as,a1`), generado de
  los PDFs oficiales DE-97/DE-98 (`pdftotext -layout`).
- `cdc-links.js` — `window.HAIZEA_CDC`, 97 entradas `{n,v,t,p}` en el
  **mismo orden** que `HITO_BARS` (67 con vídeo). Extraído del árbol
  `cdc.gov/act-early/milestones-in-action/` y emparejado con
  `scipy.optimize.linear_sum_assignment`.
- `TablaHaizeaLlevant-1.webp` — imagen de la tabla, **alta resolución
  4872x2756** (4x sobre la base 1218x689, que es la que usan `HITO_META`
  y las coordenadas de `HITO_BARS`); `README.md` documenta el pipeline.
  Se generó con Real-ESRGAN x4 (`realesrgan-ncnn-vulkan`, GitHub release
  v0.2.5.0) + WebP q90. No cambia la geometría: es un escalado puro del
  mismo contenido, así que el overlay sigue alineado sin tocar coordenadas.
- Sidebar: la leyenda ("Lectura de la tabla") y "¿Cómo se interpreta?" son
  `<details>` desplegables cerrados por defecto (clase `collapse`/`note`,
  chevron en el `summary`); el switch `hlExpected` y `hlCount` quedan
  visibles fuera del desplegable.

Reglas de producto que pidió el usuario y hay que respetar:
vídeos **embebidos** (iframe `youtube-nocookie.com/embed/<id>`) en panel
derecho — nada de `window.open`; la tabla debe **ampliarse y navegarse
siguiendo la línea de edad** (auto-centrado al cambiar la edad; pellizco,
Ctrl+rueda y botones; en táctil, arrastrar la línea solo si el gesto
empieza sobre ella, si no → pan).

## apps/neurobloom — 4 juegos de cribado (Next.js 15)

Origen: `adityaehhhh/Neuro_Bloom` (4 apps full-stack). Vive en
`apps/neurobloom/apps/{ADHD_Hosted,Dsylexia_final,Dyscalculia-Screening-Game,Dysgraphia_Screening_Test}`;
los `.git` anidados quedaron archivados en
`backups/neurobloom-upstream-git-*.tar.gz`.

**Solo los frontends se publican en Hostinger**; las APIs no caben ahí
(LiteSpeed compartido: sin Mongo, sin procesos persistentes, sin selector
Node —`~/nodevenv` vacío—, y discalculia necesita el LLM de la iGPU).
Los frontends son 100 % cliente y se exportan estáticos a
`/app/neurobloom/{tdah,dislexia,discalculia,disgrafia}/`.

- Build: `apps/neurobloom/scripts/build-static.sh` (acepta slugs sueltos y
  `NB_API_BASE`). Deja `apps/neurobloom/dist/<slug>/` (ignorado). Los
  `next.config.mjs` llevan `output:'export'`, `trailingSlash:true` y
  `basePath: process.env.NPT_BASE_PATH`.
- Deploy: `apps/neurobloom/scripts/deploy_neurobloom.py [slugs] [--index]`
  (sube `dist/` + `static-index.html` como `/app/neurobloom/index.html`;
  `--index` además refresca el portal).
- `gate.js` va inyectado como `<script src="/app/gate.js" defer>` en el
  `<head>` de cada `layout.tsx` (ruta absoluta: los juegos están dos
  niveles por debajo de `app/`).
- URL de API compilada en el bundle vía `NEXT_PUBLIC_*`; para cambiar de
  host hay que recompilar. Las respuestas se piden en
  `api.neuropediatoolkit.org/<slug>` (pendiente de existir).
- Backend de **disgrafía**: upstream lo tiene en repo aparte
  (`Avishkar32/DysgraphiaModel`, :5020) pero está **vendorizado** en
  `apps/neurobloom/apps/DysgraphiaModel/` (Flask, `POST /predict` con
  multipart `file`, `GET /health`). El peso `.h5` (178 MB) **no** viaja en
  git ni en la imagen: se monta read-only desde
  `/mnt/docker-ssd/neurobloom/models/` en `raspberrypi5-4-hailo`.
  Ojo con su calidad: clasifica como disgrafía cualquier imagen con texto
  (una página impresa limpia da 0,99999) y solo deja "sin disgrafía" el
  papel casi en blanco; es el comportamiento del modelo subido, no del
  proxy (la lógica `1 - p` es idéntica al upstream).

### APIs en el swarm Pi5 (stack `neurobloom`)

- Los backends viven en el swarm, no en Hostinger: stack `neurobloom` en el manager
`.105` con 5 APIs (tdah, dislexia, dislexia-ml, discalculia, disgrafía) + `mongo:7.0` + gateway nginx publicado en **:8091**.

**Todo servicio del stack lleva `placement.constraints: [node.hostname == raspberrypi5-4-hailo]`.**
No es opcional: sin la constraint el scheduler reparte servicios entre los Pi3 y el nodo
sin el bind `/mnt/docker-ssd/neurobloom` (mongo arranca con disco vacío, disgrafía sin el `.h5`,
subidas perdidas). Al añadir un servicio, copia ese bloque.

**No hay mongo de desarrollo en Khazad-dum.** El único mongo es `neurobloom_mongo` en el Pi5
(bind `/mnt/docker-ssd/neurobloom/mongo`, red overlay `nb`, sin puerto publicado). El antiguo
contenedor local `neurobloom-mongo` (:27017) se retiró el 2026-11-08; para depurar en local
levanta un mongo efímero sin publicar en `0.0.0.0`.

```bash
scripts/build-images.sh [api-tdah|api-dislexia|api-dislexia-ml|api-discalculia|api-disgrafia]
scripts/deploy-stack.sh        # rsync a .105 + docker stack deploy
```

- Build **en `.80`** (`/mnt/docker-ssd`, arm64 nativo, sudo sin password) y push al
  registry `192.168.0.101:5555`; las fuentes se rsyncan a `~/build/neurobloom`
  excluyendo `node_modules/.next/out/dist`.
- Prefijos del gateway, que **elimina** el prefijo antes del proxy:
  `/tdah/predict`, `/dislexia/api/*`, `/dislexia-ml/predict`,
  `/discalculia/askmath`, `/disgrafia/predict` → `api-disgrafia:5020/predict`.
  Todos con la misma receta (`set $up` + `rewrite ^/x/(.*)$ /$1 break`).
- Persistencia: bind `/mnt/docker-ssd/neurobloom/{mongo,uploads}` en
  `raspberrypi5-4-hailo` (`chown 999:999` para mongo).
- Pitfalls que costaron un ciclo: (1) nginx muere con `host not found in upstream`
  si el servicio aún no tiene tareas → `resolver 127.0.0.11` + `set $up` +
  `rewrite ^/x/(.*)$ /$1 break` + `proxy_pass $up`; (2) los `configs` del swarm
  solo admiten cambios de Labels → subir el sufijo (`nb_gateway_conf_v3`) o
  `docker stack rm` antes de redesplegar; el push al registry es el cuello de
  botella, no el build: el registro vive en `.101` (Pi3 con microSD) y la imagen
  de disgrafía (TF, ~2,3 GB) tardó 20-25 min a ~1,3 MB/s — antes de darlo por
  colgado mide `tx_bytes` de eth0 en `.80`; (3) `hybrid_model.pkl` de dislexia exige
  `imbalanced-learn` en la imagen o el contenedor reinicia en bucle con
  `No module named 'imblearn'`; (4) el pickle se serializó con sklearn **1.6.1**:
  no cambies esa versión en las imágenes.
- Los bundles desplegados ya llaman a `https://api.neuropediatoolkit.org/<slug>`:
  cuando exista el subdominio (A en Hostinger + proxy host con TLS en NPM `.105:81`)
  no hace falta recompilar los frontends.

## apps/knowledgebase — panel genético (única app con "backend")

`/app/knowledgebase/` sirve un panel de 4.000+ genes de neurología pediátrica. Su "backend" NO es
un servicio: es `api.php` (estático) que lee `data/api_data.json`
pre-generado, enrutado por `.htaccess` (`/api/.*` → api.php). `api.php` vive versionado en el repo de la app; si alguna vez sólo existe en el remoto, bájalo por FTP (`RETR api.php`) y guárdalo antes de tocarlo. Para editar
contenido se regenera/edita el JSON y se suben los ficheros tocados:
`data/api_data.json`, `data/updates.json` (changelog) y `index.html` si
tocaste la UI. El contrato de ficha del frontend
rompe con `TypeError` si un gen no tiene `inheritance` (array, obligatorio)
ni `mechanism_groups`/`clinical_labels`; `treatable` es objeto no bool, y
`links` debe ser `null` o dict poblado, nunca `{}`. Valida el contrato en
Python sobre el JSON limpio antes de subir. Los genes nuevos entran por el
pipeline HPO `scripts/update_genes.py` (idempotente; reconstruye
`gene_symbols` de todos los grupos tras añadir — api.php sirve los grupos
de ahí) y su changelog vive en `data/updates.json`, que pinta el panel 🕒
Actualizaciones y los badges 🆕. El panel tiene tema claro/oscuro (toggle
en header, `localStorage('kb-theme')`). Receta completa de arquitectura,
contrato, pipeline y cómo añadir una subcategoría/grupo nuevo en
`references/knowledgebase-app.md`. Para sustituir los diagramas de vía por
una fuente didáctica (Reactome vs WikiPathways, endpoints y pitfalls de
mapeo), ver `references/pathway-diagram-sources.md`. Antes de dar por
muerto su backend,
`curl /app/knowledgebase/api/stats`: lo que responde es este PHP estático.

### Depuración de la base (auditoría contra fuentes públicas)

`scripts/audit_genes.py` (repo) cruza los genes contra HGNC (aprobados +
símbolos previos), NCBI gene→disease (`mim2gene_medgen`) y ClinGen
Gene-Disease Validity: renombra obsoletos, elimina basura sin contenido,
rellena `hgnc_id`/`omim_code`, enriquece `clingen` y reporta banderas
(evidencia débil, huérfanos de grupo). Sin args = informe a
`data/audit_report.json`; `--apply` reescribe `api_data.json` + `updates.json`.
 Cachés que consume: `data/cache/{hgnc_prev.txt,genes_to_disease.txt,clingen_validity.json}`.

Pitfalls de la auditoría:
- Renombrar por símbolo previo de HGNC **solo si el símbolo no está en la
  lista aprobada**: un símbolo aprobado vigente puede aparecer además como
  símbolo previo de OTRO gen (GRIK2, TCF4, SRGAP2…), y renombrarlo igual
  lo fusiona con el gen equivocado.
- En la descarga custom de HGNC, la columna `gd_alias_sym` devuelve HTTP
  500; usa `gd_prev_sym` (símbolos previos, basta para obsoletos como
  CLN2→TPP1, GBA→GBA1).
- `deploy_app.py` solo sube ficheros de primer nivel de la app: los
  `data/*.json` de knowledgebase se suben a mano con ftplib al segmento
  `.../app/knowledgebase/data/` (mkdir del directorio si falta).
- El `total_genes` de `/api/stats` es peculiaridad de api.php (no cuenta
  el JSON actual); para verificar el despliegue usa la longitud de
  `/api/genes` y una ficha concreta con cache-buster.

## NeuroGenWiki (wiki estática de genes)

`~/workspace/neurogxwiki/build_wiki.py` genera la wiki estática desde `apps/knowledgebase/data/api_data.json`: 4.413 genes, 65 grupos, ~11.200 enfermedades (OMIM/ORPHA), ~12.000 fenotipos HPO, índices A-Z, búsqueda client-side, resumen LLM por gen (`gen_summaries.py`, ninfer local :8090) y wikilinks automáticos. Despliegue: rsync de `site/` a `.105:~/neurogxwiki-site/` (servicio `neurogxwiki_neurogxwiki`, nginx:alpine, puerto 8110). Automatización: `rebuild.sh` solo regenera si cambió `api_data.json`. Arquitectura completa, proveedor de datos, prompt del resumen LLM y verificación en `references/neurogxwiki.md`.

## moodle-course-studio — UI de generación de cursos (stack `moodle-studio`)

Repo aparte: `/home/arkantu/workspace/proyectos/moodle-course-studio`
(GitHub `xukrutdonut/moodle-course-studio`). No genera nada por sí mismo:
es un proxy JSON-RPC + orquestador de jobs del MCP `moodle-ia-mcp`, que
vive fuera del swarm en `192.168.0.100:8097/mcp` (Flask `server.py`,
`POST /api/call {name,arguments,timeout}`, `GET /api/health`).

```bash
scripts/build-image.sh     # rsync a .80, build arm64, push 192.168.0.101:5555/moodle/studio
scripts/deploy-stack.sh    # mkdir del bind en .80 + docker stack deploy en .105
curl -s http://192.168.0.105:8098/api/health   # debe dar mcp:true
```

- Stack `moodle-studio` (1 servicio) en el nodo `raspberrypi5-4-hailo`,
  puerto **8098** ingress, historial en `/mnt/docker-ssd/moodle-studio/jobs`.
- `/api/health` devuelve `mcp:false` cuando el MCP de `.100:8097` no
  responde: el problema está en `.100`, no en el contenedor.
- Prueba funcional de extremo a extremo (tarda ~1 s):
  `curl -s -X POST -H 'Content-Type: application/json' -d '{"name":"moodle_list_courses","arguments":{}}' http://192.168.0.105:8098/api/call`
  → `{"ok":true,"result":{"count":N,...}}` con los cursos reales.
- **No tiene autenticación**: publicarlo en un subdominio exige access list
  en NPM (o authelia) antes; en LAN es donde debe quedarse por defecto.
- `*.neuropedialab.org` resuelve por CNAME comodín al apex, así que un
  subdominio nuevo (p. ej. `studio.neuropedialab.org`) solo necesita el
  proxy host en NPM; `*.neuropediatoolkit.org` **no** (DNS en Hostinger,
  sin comodín → registro A manual).

## Pitfalls comprobados

1. **Caché del CDN al leer una URL sin `?v=`** — un `curl` a
   `.../script.js` puede devolver la versión antigua (incluso tras subir
   bien). Usa `?cb=$$` y compara `md5sum`; no concluyas "el deploy falló".
2. **`requestAnimationFrame` no se ejecuta en pestañas headless sin
   compositor** (el harness del navegador). Cualquier recolocación dentro
   de un rAF (zoom, `ResizeObserver`) queda sin efecto ahí: llama a
   `layoutHitos()`/`render()` **de forma síncrona**. Lo mismo con
   `scrollTo({behavior:'smooth'})`, que no anima: usa un fallback con
   `setTimeout` que asigne `scrollLeft` directamente.
3. **Comprobar `?v=` en `index.html`** antes de desplegar; sin el bump el
   usuario sigue viendo el CSS/JS viejo y parece que no hiciste nada.
4. **Clics sintéticos**: despacha `mousemove` → `mousedown` → `mouseup` →
   `click` en ese orden. Un `click` aislado no basta: `dragMoved` puede
   quedar a `true` y el handler lo descarta. En móvil, desplaza la tabla
   al viewport (`scrollIntoView`) antes de calcular las coordenadas: el
   punto debe estar visible.
5. **No borres ni reescribas `index.html` de memoria**: el repo de la app
   es la referencia. Tras editar, `git diff HEAD~1 -- index.html` y revisa
   las líneas `-` para confirmar que solo quitaste lo que pretendías
   (gate.js, meta viewport, secciones de la leyenda…).
6. **Servidor de pruebas local**: `python3 -m http.server 8771` dentro del
   directorio de la app, en background, y páralo al terminar. La ruta
   `/gate.js` dará 404 local (vive en `apps/`), es normal. Para apps con
   "backend" PHP estático (knowledgebase) el http.server plano no sirve:
   levanta un shim Python que imite el routing `/api/*` leyendo el JSON
   local, y comprueba el contrato (tipos de campo) en Python antes de
   desplegar. El shim debe cubrir `/api/genes` **sin query devolviendo
   TODOS los genes** (las vistas de estudio/filtros los cargan en cliente)
   y `/api/genes/{symbol}`; validado en `~/.hermes/cache/scratch/kbserver.py`
   (puerto 8899) con `browser_exec` antes de cada deploy de `index.html`.
7. **`.gitignore` de la raíz ignora `*.png`/`*.jpg`** (con negaciones
   solo para `apps/**/public/*`): las imágenes de una app que sí deben
   viajar (p. ej. `apps/denver-ii/TablaDenverII-1.png`) necesitan
   `git add -f`. Igual pasan `backups/`, `*.zip` y
   `apps/devel-tracking/scraping_env/` (venv embebido, sacado del índice
   con `git rm -r --cached`; los symlinks del venv se versionaban como
   cambios de tipo). Mejor que `git add -f` para una app con muchas
   imágenes: un `.gitignore` **anidado** en la app con `!*.png`… anula las
   reglas del raíz (las negaciones de un hijo ganan mientras el directorio
   padre no esté excluido). Así se hizo en `apps/neurobloom/`.
8. **Nunca publiques credenciales** al hacer el commit del monorepo:
   antes de `git push`, revisa los ficheros nuevos de despliegue
   (`deploy_hostinger.py`, `legacy-scripts/*`, `.env`) y confirma que los
   secretos solo viven en `~/.hostinger_ftp_creds` o en variables de
   entorno.
9. **Export estático de Next**: un `page.tsx` de 0 bytes en una carpeta
   literal `app/games/{game-folder}/` (scaffolding de v0) rompe
   `output:'export'` con *"couldn't be rendered statically because it used
   await searchParams"*; borrar la carpeta basta. Y con `basePath`, los
   assets del portal se referencian en absoluto (`/app/gate.js`), no
   relativo.
