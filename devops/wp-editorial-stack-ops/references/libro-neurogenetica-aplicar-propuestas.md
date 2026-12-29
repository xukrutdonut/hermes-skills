# Libro de Neurogenética: aplicar propuestas a los capítulos (mpl_chapter)

Pipeline completo en `~/workspace/proyectos/wordpress-mpl-publisher-gateway`:
`capitulos_originales/<ID>.html` → lanzador kanban genera `propuestas/<ID>.html`
(reglas en INSTRUCCIONES.md + INDICE_LIBRO.md) → `generar_vistas.py` produce
`vistas/<ID>.html` para revisión humana → aplicación a WordPress (este documento).

## Datos del libro

- Los capítulos son posts de **post type `mpl_chapter`** (no `post`), publicados.
- `libro.json` trae `order` (IDs en orden de lectura) y `titles`. El índice
  legible está en `INDICE_LIBRO.md`.
- Antes de aplicar, valida en vivo: para cada ID, `~/wpcli-hosting.sh post get
  <ID> --fields=ID,post_title,post_status --format=json` en bucle por ID.
  NO uses `wp post list --include=...`: el filtro se ignora y devuelve otros
  posts (parece que faltan todos los IDs).
- Comprueba que el contenido en vivo aún coincide con el original (longitud
  ±1) antes de sobrescribir; si alguien editó a mano, decidir caso a caso.

## Aplicación (patrón validado)

1. Sube las propuestas al hosting: `scp propuestas/*.html hostinger:~/tmp/libro_prop/`
   (la entrada ssh es `hostinger`, no `wp105`; wp105 no tiene ese directorio).
2. Script PHP en `~/tmp/apply_book.php` con los IDs hardcodeados (los args tras
   `--` no llegan a wp eval-file). Por cada ID: leer el fichero, guardar el
   contenido anterior en meta **`_book_prev_content`** (reversibilidad),
   `wp_update_post`, log `OK <id>: <antes> -> <después> bytes`. Saltar si el
   contenido ya coincide (idempotente).
3. Ejecutar: `ssh wp105 '~/wpcli-hosting.sh eval-file /home/u691704582/tmp/apply_book.php'`.
4. Verificar: longitud en vivo = longitud de propuesta + 1 (newline final que
   añade WP) y `curl` HTTP 200 a `https://neuropediatoolkit.org/?mpl_chapter=<ID>`
   en muestra.

## Trampas de wp eval-file en este hosting

- `shell_exec()` está deshabilitado: cualquier función que lo llame (p. ej.
  resolver `$HOME`) mata el script con «Call to undefined function». Usa rutas
  absolutas (`/home/u691704582/...`) hardcodeadas.
- El contenido puede cambiar de longitud al guardar (kses/wptexturize): valida
  por HTTP y longitud aproximada, no por md5.

## Reestructuración: purgas, fusiones y renumeración

Patrón validado cuando el usuario pide «revisar la estructura, purgar y
renumerar»:

1. **Mapa de referencias cruzadas**: regex `cap[íi]tulos? (\d+(\.\d+)*)` sobre
   TODAS las propuestas; lista por capítulo a qué capítulos referencia. Las
   referencias ambiguas (p. ej. «capítulo 6.2» puede ser VSI o informe) se
   resuelven leyendo el contexto de cada ocurrencia, no adivinando.
2. **Renumeración sin colisiones**: sustituye primero las referencias más
   específicas (6.3.4 antes que 6.3) con tokens temporales (`@644`), luego las
   peladas (6.3→6.4 ANTES de 6.2→6.3, o la segunda pisa la primera), y al
   final resuelve los tokens. Después valida que toda referencia restante
   coincide con algún título del mapa nuevo («refs rotas: ninguna").
3. **Fusiones**: el capítulo supervisor conserva su ID; el absorbido se añade
   bajo `<!-- wp:heading {"level":3} -->` con su título propio; las referencias
   internas al absorbido («capítulo 3.4») se reescriben («la sección
   siguiente», «el apartado anterior de este capítulo»). Los `[zotpress]`,
   imágenes y bloques de la pieza absorbida se llevan tal cual.
4. **Papelesera**: `wp_trash_post($id)` tras respaldar contenido en
   `_book_prev_content`; el título viejo se respalda en `_book_prev_title`.
5. **Escaneo de erratas tras reestructurar**: grep de los términos sabidos
   (`microdelección`, `indivíduo`, `Phenomyzer`, dobles espacios, dos puntos
   finales de título, inglés en títulos) sobre las propuestas; los ficheros
   corregidos se re-suben y se reaplica (el script idempotente solo toca los
   que cambiaron).
6. **Verificación de subida antes de aplicar**: el número de ficheros scp
   debe igualar al de IDs del script. Un scp fallido (p. ej. lista mal
   concatenada en subprocess) hace que el PHP corra con ficheros VIEJOS y
   reporte éxito; el skip idempotente lo oculta aún más. Compara `ls | wc -l`
   en el hosting tras subir.
