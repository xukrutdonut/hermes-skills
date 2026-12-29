# Trampas del hosting y del HTML público

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


- `run_remote_php` envía el snippet a `wp eval-file`, que se comporta como
  `include`: un fichero SIN `<?php` se imprime tal cual y parece que el
  comando "devolvió el código". Empieza siempre el PHP por `<?php`.
- **Todo fichero que escriba el PHP del `eval-file` con rutas derivadas de
  `WP_CONTENT_DIR` cae dentro del docroot**: `WP_CONTENT_DIR . '/../backups_editorial'`
  es `public_html/backups_editorial`, y un volcado con el contenido íntegro del
  sitio queda descargable por URL. Escribe en `~/backups_editorial` (fuera de
  `domains/`); si ya ocurrió, `mv` y **verifica con `curl -sI <url>` que da 404**,
  no asumas que el `mv` lo ha puesto a salvo.
- Las páginas públicas de neuropediatoolkit.org no llevan `<img>` en el HTML
  servido (carga diferida): descargar la página y pasarla a
  `_collect_targets` da 0 targets y no prueba nada. Verifica el pase de
  medios con `post_content` real vía `fetch_post_by_id`.
- Si `fetch_posts_to_review` devuelve 0 (cola consumida), localiza
  candidatos con un `WP_Query` por `run_remote_php` que emita
  `ID|n_imgs|título` y elige el de más `<img>`.
- `_collect_targets` no filtra por tamaño: solo descarta figuras cuyo pie ya
  pasa `_cap_ok` + `_cap_lint`. Un post con 12 imágenes puede dar 0 targets
  legítimamente (ya están bien); no lo leas como bug.
- El parser de WordPress **tolera** los cierres con guiones
  (`<!-- /wp:themeisle-blocks-accordion-item -->`): el bloque parsea y sale con
  sus innerBlocks. No anunciar «N bloques inválidos» por haber visto ese patrón
  a regex: se mide con `parse_blocks()`, y ahí un `blockName === null` con
  `innerHTML` en blanco es solo el whitespace entre bloques, no un error.
- `$wpdb->get_var('SELECT DISTINCT p.ID ...')` devuelve el **primer ID**, no un
  recuento: usado como «pendientes=52» me hizo perseguir un reencolador fantasma
  que no existía (la cola nunca subió: 167 → 161 → 154). Para contar,
  `SELECT COUNT(DISTINCT ...)`, y ante un estado que «cambia solo» revisa tu
  propia medición antes de buscar quién lo escribe.
- **No definir `function walk()`** en el PHP del eval: ya existe en el sitio →
  fatal silencioso, el comando no imprime nada y devuelve RC=0. Usar closures
  (`$walk = function () use (&$walk)`).
- Regex PHP con acentos dentro de clase de caracteres: `[aá]` sin modificador
  `u` casa **bytes**, así que «Más detalles» nunca pasa y el contador sale 0 de
  forma engañosa. Añadir `/iu` o comprobar en Python.

- Los prompts se construyen con literales concatenados que llevan `\n`
  dentro de la cadena: al parchear con `patch`, el guard de escape-drift
  rechaza el `old_string` con esas secuencias. Ancla en un fragmento sin
  backslashes (una frase del texto) y deja la edición en esa misma línea.
  Para cuñas de prompt tan largas como las del acordeón, lo que funciona es
  sustituir la LÍNEA entera por índice (`lines[n-1] = nuevo`) con un `assert
  must in lines[n-1]` previo: nada de regex sobre el `\"` escapado.

