---
name: wp-editorial-stack-ops
description: "Use when mejorar el asistente editorial WP en .105."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [wordpress, hostinger, neuropediatoolkit, editorial, imagen-destacada, wp-cli]
    related_skills: [hostinger-shared-hosting-deploy, neuropediatoolkit-suite-apps]
---

# wp-editorial (.105) — asistente editorial de neuropediatoolkit.org

## When to Use

- Hay que tocar el flujo editorial de `neuropediatoolkit.org`: imagen
  destacada, imágenes/figuras de los artículos, pies de imagen, reescritura
  de contenido.
- Aparecen imágenes que "no se cargan" o diagramas que "no aparecen" en
  una entrada, o falta la destacada en entradas publicadas.
- NO es la app estática `apps/` → eso es `neuropediatoolkit-suite-apps`.

## Stack y accesos

- Host .105 = `arkantu@192.168.0.105` (LAN). Stack: `~/wp-editorial-stack.yml`,
  servicio Docker `wp-editorial_reviewer`, backend
  `editorial_reviewer.py`, UI WP `editorial-review-ui.php`.
- WordPress vive en **Hostinger** (IP directa, puerto SSH 65002). El
  contenedor de .105 llega por SSH con `sshpass`; hay wrapper
  `$HOME/wpcli-hosting.sh` en .105 que ejecuta `wp-cli.phar` en el
  webroot (`$HOME/domains/neuropediatoolkit.org/public_html`).
- `~/.ssh/config` de la máquina local tiene entradas `wp105` y `hostinger`
  con `ControlMaster`/`ControlPersist 30m` (obligatorio: se hacen decenas
  de conexiones).
- **Nunca dejes credenciales en texto plano** en ficheros de trabajo,
  resúmenes ni artefactos compartidos; van solo en `sshpass -p` o en
  `~/.hostinger_ftp_creds`.

## Auditoría de datos (hazla siempre antes de tocar nada)

1. Volcar posts y attachments desde Hostinger a JSON:
   `wp post list --post_type=post --post_status=publish --fields=ID,post_title,post_content --format=json`
   y lo mismo para `attachment` → `/tmp/wpaudit/`, después `scp` a
   `~/.hermes/cache/scratch/wpeditor/audit/` y trabaja en local
   (reproducible, sin martillar el hosting).
2. Volcado de media completo (`media_dump.php`: id, url, fichero, título,
   caption, alt, meta) + `find` de `wp-content/uploads` → detecta
   attachments cuyo fichero NO existe.
3. Integridad real de imágenes: extraer todos los `src` de los posts y
   hacer HEAD concurrente (`urllib` + `ThreadPoolExecutor(16)`, nunca
   `xargs` con 500 URLs: "orden demasiado larga").

## Causas raíz ya confirmadas de imágenes rotas

1. **Reescritura por LLM que filtra el JSON de las figuras**: aparece
   `"figure":{..."url":"..."},` con comillas tipográficas `”` dentro de
   un párrafo → WordPress pinta el markup inventado y el `<img>` que
   cuelga de ahí da 404. Se detecta con: ` ``` ` (code fence),
   `"figure":`, `"},`, `”`, `example.com`, `<figure id=`.
2. **Figuras de `_editorial_rewritten_content` aplicadas pero sin adjunto
   real**: el src apunta a un fichero que nunca se subió → 404.
3. **Adjuntos con fichero ausente** (`_wp_attached_file` existe pero el
   fichero no está en uploads) o con nombre corrupto (basenames con `+`).
4. **Contenido migrado** (`[caption]`/`[gallery]` legacy, restos de otro
   CMS) que perdió las imágenes. La versión buena suele estar en
   `post_type=revision`: `wp post list --post_type=revision
   --post_parent=<ID> --format=json` + leer `post_content` de la revisión.
5. Rutas por redimensionado (`-1024x594`) que existen solo como variante:
   reparar quitando el sufijo o usando el src canónico del adjunto
   (`wp_get_attachment_url`).

## Reglas de producto (las quiere así el usuario)

- **Toda entrada publicada con imagen destacada** (`_thumbnail_id`): si el
  artículo ya tiene una imagen propia, se reutiliza; si no, hay que
  ofrecer **2 alternativas** encontradas en internet (Wikimedia
  Commons/Openverse, licencia libre) para que elija.
- Las imágenes que se mantienen llevan **pie de imagen** descriptivo,
  breve, en español y con **nombres completos** (nada de abreviaturas),
  colocado **en mitad del texto**, donde aclare la explicación — no al
  principio ni al final. Se analiza antes el contenido real de la imagen.
- Los diagramas rotos se **diagnostican** (origen y causa) antes de
  reparar o sustituir.

## Crear entradas nuevas / documentación en serie (patrón)

> Detalle completo en `references/crear-entradas-nuevas-documentaci-n-en-serie-patr-n.md` (movido 2026-12-18, aligerado).
>
> Para publicar posts nuevos en neuropediatoolkit.org (no editar los existentes), el flujo que

## Aplicar cambios en WordPress (patrón validado)

- Nunca edites con SQL directo: sube un PHP al hosting y ejecútalo con
  `$HOME/wpcli-hosting.sh eval-file /ruta/script.php` (la ruta es la del
  **hosting**, no la local).
- El script de aplicación lleva **guardas**: `md5(post_content)` esperado
  por post (si no coincide → SKIP, alguien lo editó), backup previo del
  contenido en `~/imgfix_backup/<ID>.html`, `wp_update_post` y
  `update_post_meta(_thumbnail_id)`, y log por post con longitud
  antes/después + URL del adjunto del nuevo thumbnail.
- WordPress puede reescribir el contenido al guardar (kses/wptexturize):
  la longitud y el md5 cambian → valida por HTTP al final, no por md5.
- Verificación obligatoria: `curl` a la URL pública del post, extraer los
  `<img>` del cuerpo, comprobar **código 200 de cada src** y que los
  `<figcaption>` esperados están presentes; y que la destacada sale en la
  página (además del `_thumbnail_id`).

## Libro de Neurogenética: aplicar propuestas a los capítulos

> Detalle completo en `references/libro-neurogenetica-aplicar-propuestas.md`.
>
> Los capítulos del libro son posts `mpl_chapter`; la aplicación se hace con un
> PHP eval-file que respalda el contenido anterior en meta `_book_prev_content`.
> Valida los IDs con `post get` por ID (el filtro `--include` de `post list` se
> ignora) y recuerda que `shell_exec` está deshabilitado en eval-file.
> Para reestructurar (purgar/fusionar/renumerar) sigue la sección
> «Reestructuración» del mismo reference: mapa de refs cruzadas, sustitución
> con tokens de la más específica a la más genérica, fusiones bajo `wp:heading`
> nivel 3, papelera con respaldo, y verifica que el nº de ficheros subidos al
> hosting iguala al de IDs antes de correr el script (un scp fallido corre el
> PHP con ficheros viejos y el skip idempotente lo oculta).

### Mejora de capítulos con delegación en la RX480 (regla del usuario)

- **Secuencial, uno a uno:** remite UN capítulo a la RX480, espera su
  resultado y solo entonces remite el siguiente. Los lotes paralelos de
  4+ capítulos con el 4B se quedan mudos (lee todo antes de escribir y el
  proveedor deja de responder); el usuario lo corrigió explícitamente.
- En el prompt de cada hijo: «procesa de uno en uno, escribe ya con
  write_file el capítulo leído y pasa al siguiente; si está bien, déjalo».
- Tras cada resultado, comprueba que el fichero cambió de mtime/tamaño
  antes de pasar al siguiente capítulo de la cola.

## Candidatas de imagen desde internet: revisar SIEMPRE a ojo

- El título/los metadatos de Wikimedia/Openverse **mienten a menudo**: se
  han visto `Mirror Self-Recognition` = foto de un robot, `eye examination`
  = una jefa de gobierno saludando en un acto, y una búsqueda de software
  devolviendo un satélite de la NASA. Nunca asignes `_thumbnail_id` solo
  con metadatos: monta una rejilla (`PIL` + `capture_screenshot`) y mira
  cada candidata antes de subirla.
- Descarta fotos de menores identificables o de terceros en actos
  públicos para la destacada de un sitio clínico: mejor ilustración,
  diagrama o foto sin protagonista claro.
- Si la biblioteca del sitio (`WP_Query(post_type=attachment, s=...)`,
  ~1300 items, casi todo PDF) o los resultados web no dan una imagen
  claramente pertinente, **no publiques una aproximación**: propón al
  usuario generar una tarjeta propia (1200x630) o dejar la entrada sin
  destacada hasta curarla.

## Medios fabricados por el asistente anterior (detectar y corregir)

- Un `<iframe>` de YouTube con `src=.../embed/VIDEO_ID` (o `example.com`)
  es un placeholder inventado: la entrada publicada queda sin vídeo.
  Sustitúyelo por un vídeo real verificado con oEmbed antes de tocar el
  contenido: `https://www.youtube.com/oembed?url=<watch-url>&format=json`
  (devuelve `title` y `author_name`; 200 = el vídeo existe).
- Texto con datos clínicos concretos y sin fuente verificable (hospital
  nombrado, "mejora del 65 %", casos "documentados") suele ser inventado
  por el LLM: avísalo al usuario en vez de ampliarlo.

## Reportar el progreso de un ciclo en marcha ("¿cómo va wp-editor?")

> Detalle completo en `references/reportar-el-progreso-de-un-ciclo-en-marcha-c-mo-va-wp-editor.md` (movido 2026-12-18, aligerado).
>
> El usuario quiere cifras, no narrativa: **N/M procesadas**, propuestas ya guardadas, ritmo,

## Bulk forzado de TODAS las entradas (cola vacía pese a haber posts)

> Detalle completo en `references/bulk-forzado-de-todas-las-entradas-cola-vac-a-pese-a-haber-posts.md` (movido 2026-12-18, aligerado).
>
> `fetch_posts_to_review` solo trae posts cuyo `_editorial_review_status` es

## Gráfica de progreso (curva completadas vs tiempo)

- `docker logs -t $CID` emite timestamps ISO UTC por línea; parsea con
  `datetime.fromisoformat` y cuenta acumuladas de `✓ Artículo reelaborado`,
  con `INICIANDO CICLO` como `t=0`. Ritmo y ETA por regresión sobre la serie
  (python, nunca a ojo). Matplotlib da una curva con la línea objetivo en
  334; `matplotlib.use("Agg")` para headless.
- El kernel de `execute_code` usa `/app/venv/bin/python`, NO el `python3` de
  sistema: `pip install -q matplotlib` en el venv (no en el path global) o el
  `import` falla con `ModuleNotFoundError` pese a estar instalado para el otro.
- Reportar cifras + ETA + estado y adjuntar el PNG; el usuario quiere la
gráfica, no solo números.

## Diagnóstico: ciclo "correcto" que no hace NADA (`Error SCP`)

- Síntoma: cada hora loguea `INICIANDO CICLO ...`, `[HEALTH] ✅ OVMS`, luego
  `[ERROR] Error SCP: Connection closed by UNKNOWN port 65535` y
  `[✓] No hay entradas pendientes de reelaboración editorial.` — **falso**: el
  fetch a Hostinger falló y el código lo trata como lista vacía. 0 trabajos,
  0 rastro en el contador diario.
- `Error SCP` siempre es el túnel: `run_remote_php` fuerza SOCKS5
  `192.168.0.101:1080` (gluetun, `SOCKS_PROXY`, default hardcodeado). Si el
  proxy está caído, SCP muere con ese mensaje de puerto 65535.
- Comprobar: `docker service ps security-stack-rpi3b_gluetun` en .101 →
  `Rejected ... /mnt/swarm-gluster ... transport endpoint is not connected`
  = gluster wedged en rpi3b-1. Arreglo: `umount -l /mnt/swarm-gluster` +
  `mount -t glusterfs raspberrypi5-1-nas:/gv0 /mnt/swarm-gluster`, después
  `docker service update --force security-stack-rpi3b_gluetun`.
- Verificación real (no basta con que el proxy escuche): dentro del contenedor,
  `scp` + `ssh` con el mismo `ProxyCommand=nc -w 15 -X 5 -x 192.168.0.101:1080`
  deben devolver OK. Sin proxy también funciona (Hostinger hoy no bloquea la
  IP doméstica), pero no toques `SOCKS_PROXY` sin evidencia de bloqueo.
- Afecta igual a wp-translator (mismo túnel): si el editorial falla por SCP,
  mírale los logs al traductor.

## Diagnóstico: SCP `Permission denied, please try again` (proxy arriba pero Hostinger rechaza la auth)

- Distinto del túnel caído (port 65535): aquí `docker service ps ... gluetun`
  está sano y el puerto 1080 responde, pero el login a Hostinger por el proxy
  da `Permission denied, please try again` aunque **la ruta directa (sin
  proxy) devuelve `DIRECT_OK`**. El motivo es el túnel, no la clave ni la VPN.
- Confirmar: `docker exec <cid> sshpass -p "$SSH_PASS" ssh -o
  ProxyCommand='nc -w 15 -X 5 -x 192.168.0.101:1080 %h %p' -p ...
  u691704582@89.117.169.108 echo PROXY_OK` falla con `Permission denied`;
  el mismo ssh sin `ProxyCommand` hace `DIRECT_OK`.
- Fix declarativo: `docker service update --env-add SOCKS_PROXY= --force
  wp-editorial_reviewer` (y el traductor con `SSH_SOCKS_PROXY=`) para ir por
  ruta directa. El código respeta el `if SOCKS_PROXY:` → valor vacío desactiva
  el proxy; no hay que tocar el código.

## Diagnóstico: "No se pudo generar la versión reelaborada" sin motivo

- Síntoma: entradas que pasan por `Procesando #ID`, leen referencias MCP y
  acaban en `[WARN] No se pudo generar la versión reelaborada` **sin ninguna
  línea de error** (ni `Intento 1/2 error`, ni timeout). 2 de cada 4 fallan.
- Causa real: modelos de razonamiento (Qwen3.6 MTP y similares) gastan TODO
  el presupuesto de `max_tokens` en `reasoning_content` y devuelven
  `finish_reason="length"` con `content` vacío. El parser no encuentra JSON
  ni `<h2>`/`<p>` → cae al `return None` final, que era mudo.
- Confirmarlo sin tocar el código: `~/.lmstudio/server-logs/<mes>/<día>.log`
  registra las respuestas completas; busca un fragmento del título del post y
  comprueba `"finish_reason": "length"` + `reasoning_content` largo +
  `content` de 0-128 chars.
- Fix aplicado: `max_tokens = min(9000, max(len(user_prompt)//2, 5000))`
  (antes 1200-3600) y un `print` explícito con `finish`, longitud del
  razonamiento y `max_tokens` cuando `content` viene vacío. `chat_template_kwargs:{"enable_thinking":false}`
  **no** lo desactiva en este backend (medido: 682 chars de razonamiento
  igualmente), así que no pierdas tiempo con eso.
- El modelo por defecto del reviewer es hoy `qwen3.8-35b-a3b` servido por
  **ninfer en `.100:8090`** (V100; también es el OCR y el vision, es multimodal).
  Cambiar endpoint/modelo: `docker service update --env-add LLM_API_URL=... --env-add
  LLM_MODEL=... --env-add LLM_ENDPOINTS_JSON=... --force wp-editorial_reviewer`
  y deja `~/wp-editorial-stack.yml` sincronizado. Antes pasaba por LiteLLM
  `.100:4000` (alias `chat`) y por LM Studio `.100:1234`; ambas rutas ya no
  son el default.

## Diagnóstico: `[HEALTH] ❌ ... RemoteDisconnected` con LM Studio (.100:1234)

- Síntoma: el ciclo aborta tras 14 reintentos (7 min) con
  `[HEALTH] ❌ Qwen3.6 35B MTP ... : /v1/models no responde
  (RemoteDisconnected: Remote end closed connection without response)` y
  `⛔ Ningún servidor IA responde`.
- Antes de culpar a la red: `curl -m 6 http://192.168.0.100:1234/v1/models`
  desde el host y desde dentro del contenedor (`docker exec ... curl`) suele
  responder **200 en milisegundos**; un chat corto en cambio se cuelga. Eso es
  LM Studio **sin modelo cargado** (`lms ps` → `No models are currently
  loaded`): `/v1/models` sale del catálogo y las completions mueren.
- Arreglo: en .100 `lms load qwen3.6-35b-a3b-mtp --gpu max --context-length
  32768 -y` (~11 s, 24,6 GB de los 32 GB de la V100-PCIE). Verifica con
  `lms ps` (CONTEXT 32768, DEVICE Local) y un chat `max_tokens>=400`:
  `content` sale y `reasoning_content` es normal; con `max_tokens=32` el
  modelo de razonamiento devuelve `content` vacío y `finish_reason=length`
  (falso negativo).
- Después `docker service update --force --detach wp-editorial_reviewer` y
  comprueba que llega a `[*] Se han encontrado N entradas` y a
  `💾 Propuesta de versión guardada en WordPress`.
- El contenedor no lleva `http_proxy`/`SOCKS_PROXY` para el LLM: si hubiera
  proxy, `RemoteDisconnected` también aparecería con `/v1/models` OK, así que
  mira `docker exec <cid> env | grep -i proxy`.

## Diagnóstico: "0/N reelaboradas" o ciclo que se queda mudo

> Detalle completo en `references/diagnostico-0-n-reelaboradas-o-ciclo-que-se-queda-mudo.md` (movido 2026-12-18, aligerado).
>
> Síntoma en `docker logs wp-editorial_reviewer`: `Procesando #ID ...` y

## Pase de medios: pies inventados sobre tablas y alt que no se escribía

- `<figure class="wp-block-table">` envuelve una TABLA, no una imagen.
  `_collect_targets` la trataba como figura y el captioner inventaba
  "Figura N. Esquema/Gráfico..." describiendo una imagen inexistente (y
  repetía numeración). Fix 2026-11-01: el bucle exige `<img>` dentro del
  `<figure>` (`if not img: continue`). Pies falsos ya limpiados en 8895,
  8491, 7981, 7510, 7332, 2694 (backup en meta `_editorial_fix_backup`).
- `_apply_captions_to_content` solo escribía el pie: ahora también el `alt`
  del `<img>` vía `_set_img_alt` (el alt vacío era la causa de que
  `figure_gate` bloqueara para siempre).
- El gate ya NO bloquea por `sin-alt` (lo repara el propio pase); sigue
  bloqueando host externo, sin src, data URI y figura vacía. Los src
  bloqueados van a `log["blocked_srcs"]`, ya no a `fake_media` (antes se
  imprimía "Medios fabricados detectados" con imágenes reales).
- `_cap_lint` descarta pies con ≥2 stopwords inglesas: un pie con
  "American College of Medical Genetics and Genomics" se considera no
  español y el pase lo reescribe. Usa el nombre completo en español
  (Colegio Americano de Genética Médica y Genómica) y valida antes de
  guardar con `_cap_ok` + `_cap_lint(..., strict=True)` dentro del
  contenedor.
- Deploy del código: desde .105 (aarch64), `docker build -q -t
  192.168.0.101:5555/wp-editorial-reviewer:latest .` en
  `~/wp-editorial-assistant`, `docker push`, `docker service update
  --force --image ... wp-editorial_reviewer`; verifica el digest con
  `docker inspect --format '{{.Image}}' <contenedor>`.
- `wp eval-file` en el hosting: scp el PHP a `/home/u691704582/tmp/` y
  `~/wpcli-hosting.sh eval-file /home/u691704582/tmp/x.php`. Los
  argumentos tras `--` NO llegan a `$args` (wp-cli los rechaza):
  hardcodea los flags en el script.

## Feedback humano → exclusión real de la entrada (`_editorial_skip`)

- El feedback del hub (`_editorial_feedback` por entrada + opción
  `npt_editorial_feedback_log`) solo se inyectaba como texto en el prompt:
  nunca excluía la entrada, así que "no procesar" se ignoraba en cada ciclo.
- Meta canónica: `_editorial_skip = '1'` (+ `_editorial_review_status =
  'skipped'`). Ambas consultas la excluyen: `fetch_posts_to_review`
  (editorial_reviewer.py) y la del pase de medios (editorial_media.py), con
  la cláusula OR `NOT EXISTS` / `'1' !=`.
- UI en `wp-content/mu-plugins/editorial-review-ui.php` (ojo: la copia viva
  está en Hostinger, la de .105 se desincroniza): checkbox "No volver a
  procesar esta entrada" en el modal de rechazo y barra permanente en el
  editor (`edit_form_top`) con ajax `toggle_editorial_skip` para revertir.
- Migración de feedback antiguo: regex sobre `comment`
  (`no (deben|es necesario|hay que) procesar|no procesar|ya está bien`) →
  marca el meta. Verificación con un probe que reejecuta el meta_query y
  confirma que las entradas marcadas no aparecen entre las candidatas.
- Las propuestas pendientes (`_editorial_rewritten_content`) NO se regeneran
  solas: si cambias reglas de formato hay que reprocesar también ese meta o
  reaparecen al aplicar la propuesta.

## Acordeones: contenedor de la JERARQUÍA, no cajón de notas

> Detalle completo en `references/acordeones-contenedor-de-la-jerarqu-a-no-caj-n-de-notas.md` (movido 2026-12-18, aligerado).
>
> Error de diseño que denunció el usuario (2026-11-15): la regla decía «usa el

## Validación que TIRA propuestas en silencio (y reencola el fallo para siempre)

- Señal de diagnóstico: `grep -c 'Procesando #'` muy por encima de
  `grep -c 'Propuesta de versión guardada'` (medido 191 vs 169 = 22 propuestas
  tiradas). Con `NUM_WORKERS=2` la diferencia debe ser ~2, no decenas: si no
  cuadra, hay reglas duras descartando trabajo bueno y el ratio no lo dice ningún
  banner del log.
- **Regla de forma británica = propuesta perdida.** «párrafo de 46 palabras
  (máximo 45)» y «falta una lista de viñetas» se llevaban por delante entradas
  con acordeón y citas correctas. Al agotar el retry, guarda la MEJOR versión con
  aviso legible para el humano (`_residual_is_tolerable` +
  `⚠️ Aceptada con avisos de forma: …` añadido a `changes_summary`) cuando lo
  único que queda es forma: párrafo de ≤55 palabras, falta de lista o de
  encabezado. Sigue descartando lo estructural y lo de contenido: `wp:details` nativo,
  acordeón de un ítem, títulos genéricos, figura sin `<figcaption>`, longitud
  fuera de rango. Un revisor humano corrige la forma de un vistazo; no puede
  recuperar lo que nunca se guardó.
- **Un descarte que no escribe meta se reintenta cada ciclo indefinidamente.**
  `review_status` y `retry_count` se escriben SOLO al guardar, así que la entrada
  omitida se queda `pending` sin sumar intentos y el ciclo de 0,25 h vuelve a
  gastar GPU en el mismo fallo para siempre. Necesita contador propio de fallos
  (`_editorial_fail_count`: +1 al omitir, 0 al guardar, filtrado por `RETRY_MAX`
  en la cola) y NO mezclarlo con `retry_count`, que sube en cada guardado y es el
  que usa el flujo de rechazo humano.
- **Compara el `meta_query` nuevo con el viejo sobre los datos reales antes de
  desplegar a mitad de lote** y confirma que devuelve el mismo recuento: un OR mal
  formado devuelve 0 y el ciclo lo reporta como «no hay entradas pendientes» —
  cola vacía fingida que parece éxito.

## Referencias: por qué una entrada sale con 0 citas

> Detalle completo en `references/referencias-por-qu-una-entrada-sale-con-0-citas.md` (movido 2026-12-18, aligerado).
>
> Caso real (7315 «GMFCS E&R», 2026-11-15): propuesta con **0 citas de 5 fuentes**.

## Biblioteca de medios: auditoría y reparaciones típicas

> Detalle completo en `references/biblioteca-de-medios-auditor-a-y-reparaciones-t-picas.md` (movido 2026-12-18, aligerado).
>
> Volcado: PHP que recorre todos los attachments y emite JSON con file,

## Colocar figuras y pies de imagen (patrón validado)

- Convención del sitio: `<figure class="wp-block-image size-large"><img
  src="..." alt="texto completo" class="wp-image-NNNN"/><figcaption
  class="wp-element-caption">Figura N. ...</figcaption></figure>`;
  algunas entradas usan `<p><em>Figura N. ...</em></p>` tras la imagen.
- Pie: 1-3 frases en español con nombres completos, explicando lo que la
  figura aporta, sin inventar datos de la fuente. Reescribe el `alt` con
  el mismo contenido (los originales suelen tener `alt=""`).
- Coloca cada figura **justo después del párrafo que ilustra**: localiza
  el bloque con `re.search(r'<p>Texto inicial.*?</p>')` sobre el contenido
  y corta en `m.end()`; nunca dejes las imágenes apiladas al final.
- Al extraer un `<figure>` por su adjunto, **no** uses
  `re.search(r'<figure.*?wp-image-<id>.*?</figure>')`: con `.*?` el match
  arranca en la PRIMERA figura del post y se come varias. Recorre
  `re.findall(r'<figure.*?</figure>')` y filtra por `wp-image-<id>`.
- Los pies de enlace automáticos suelen repetir el mismo anchor
  ("🔗 Consultar recurso enlazado: <frase genérica>") con `href`
  distintos: dale a cada uno un texto propio con su tema.

## OCR de figuras, bibliografía y citas in-text (mesh + zotero-mcp)

> Detalle completo en `references/ocr-de-figuras-bibliograf-a-y-citas-in-text-mesh-zotero-mcp.md` (movido 2026-12-18, aligerado).
>
> Todo el LLM (reescritura, OCR, visión) apunta al **mismo endpoint directo**

## Probar cambios del reviewer sin desplegar (patrón)

> Detalle completo en `references/probar-cambios-del-reviewer-sin-desplegar-patr-n.md` (movido 2026-12-18, aligerado).
>
> Antes de reconstruir la imagen, ejecuta el código nuevo contra el entorno

## Trampas del hosting y del HTML público

> Detalle completo en `references/trampas-del-hosting-y-del-html-p-blico.md` (movido 2026-12-18, aligerado).
>
> `run_remote_php` envía el snippet a `wp eval-file`, que se comporta como

## SSH a .105 desde el perfil de escritorio

- **Auth por clave funciona**: `ssh wp105 '<cmd>'` con el `~/.ssh/config`
  (ControlPersist 30m) y `BatchMode=yes` para comprobarlo. Preferible al wrapper
  pexpect en todo lo que no sea interactivo.
- El wrapper `~/.local/bin/ssh_pw105.py` tiene **race**: manda `"("+cmd+
  "); echo __DONE_MARKER__"` y el PTY se hace eco de esa línea, que contiene el
  marcador, así que `expect` casa en el ECO y `c.before` devuelve solo el comando
  re-echo sin la salida. Síntoma: «no sale nada / sale mi propio comando».
  Arreglo: `~/.local/bin/ssh105_c.py` (igual pero con `stty -echo` antes).
- `grep -E` puede devolver `rg: error parsing flag -E: unknown encoding` si en el
  PATH remoto `grep` es alias de `rg`: `rg` usa `-e PATRÓN`, no `-E`.
- `get_post_meta($id, $key, true)` sobre un array serializado devuelve el ARRAY ya
  deserializado. Hacer `(string)` para pasarlo a `json_decode` emite
  «Array to string conversion», json_decode da null y `count()` **0**: se mide
  «0 fuentes» donde había 6. Patron: `$r = get_post_meta(...); if (is_array($r))
  return $r; $d = json_decode((string)$r, true); return is_array($d) ? $d : [];`
- Lo mismo con `$wpdb->get_var("SELECT DISTINCT p.ID ...")`: `get_var` devuelve la
  PRIMERA COLUMNA de la PRIMERA FILA, o sea un **ID de post**, no un recuento. Un
  «52 pendientes» que en realidad era el post 52 hizo perseguir un reencolador
  fantasma durante varios minutos. Para contar: `COUNT(DISTINCT post_id)`.
- Un string que solo aparece en HTML de bloques (comentarios `<!-- wp:... -->`, JSON
  de atributos de Otter) dispara los regex de «basura» pero **no es texto visible**.
  Antes de arreglar, ejecutar el mismo regex sobre `wp_strip_all_tags($c)`; si ahí no
  casa, es falso positivo. Lo contrario también vale para el markdown literal del
  modelo: solo es defecto si sobrevive en el texto plano.

## Reproceso completo y triaje de «faltan citas»

> Detalle completo en `references/reproceso-completo-y-triaje-de-faltan-citas.md` (movido 2026-12-18, aligerado).
>
> Reencolar TODO = poner `_editorial_review_status='pending'` en las publicadas; la

## Cuando el lote «se para»
- `docker service ps` con `Exited (255)` + `replicas=0` suele ser **kill externo, no
  crash**: la V100 apagada da `[Errno 113] No route to host` en `/v1/models`, el
  preflight pausa el ciclo, y si alguien escala a 0 el proceso muere en el `sleep` con
  255. Ver `curl -m 6 http://192.168.0.100:8090/v1/models`, `docker service inspect
  --format replicas=` y `docker ps -a` (el contenedor muerto conserva los logs de la
  corrida entera, útil para ver cuántas guardó y dónde quedó).
- `~/wp-editorial-stack.yml` fijaba `image: ...:vis2` con `replicas: 1` mientras el
  servicio corría `acc-6`: cualquier `docker stack deploy` revertía el pipeline a la
  versión vieja sin avisar. Actualizado el tag del yml (copia en
  `~/wp-editorial-stack.yml.bak-vis2`). Al desplegar imagen nueva, tocar también el yml.
- En `.105` hay `/etc/ssh/ssh_config.d/glue.conf` que fuerza
  `ProxyCommand socat ... 127.0.1.1:7815` para TODO host: un `ssh` normal a
  Hostinger se queda colgado con «Borrowed ...» y no avisa. No tocar la config;

  ignorar el proxy solo donde haga falta.
