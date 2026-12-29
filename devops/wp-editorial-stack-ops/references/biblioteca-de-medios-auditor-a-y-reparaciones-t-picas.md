# Biblioteca de medios: auditoría y reparaciones típicas

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


- Volcado: PHP que recorre todos los attachments y emite JSON con file,
  exists, metadata, sizes y `missing_sizes`; después analiza con Python
  (mimes, existencias, basenames duplicados, títulos duplicados).
- Fallos vistos en neuropediatoolkit (1308 adjuntos):
  - fichero original ausente → 404 en el post y miniatura rota en la
    biblioteca; `file_exists()` sobre `get_attached_file()` es la verdad,
    no el meta.
  - adjuntos sin `_wp_attachment_metadata` (subidos por fuera de WP) → sin
    miniatura: `wp media regenerate <ID> --yes`.
  - basenames genéricos (`image.png`, `image-1.png`…) repetidos en cada
    carpeta año/mes: no es un bug de WP, es la migración sin nombres; no
    renombrar en masa sin actualizar los `src` y los `-1024xNNN` derivados.
  - nombres con caracteres corruptos en disco (p.ej. Cyrillic д en lugar de
    ñ): renombrar el fichero real y luego corregir la URL del post; hasta
    entonces el href percent-encoded da 404.
- Antes de relinkar un adjunto huérfano a una copia con el mismo basename,
  compara dimensiones: un `image-44-1024x746` no puede venir de un original
  retrato 1828x2560.

### Renombrado masivo de medios genéricos (con trampas)

- Plan: volcar adjuntos usados (`wp-image-N` + URLs en el contenido), filtrar
  basenames `^image(-\d+)?\.(png|jpe?g|webp|gif)$` y generar nombre
  `<slug-del-post>-<k>.<ext>`.
- PELIGRO: renombrar por prefijo arrastra los ficheros de OTROS adjuntos de la
  misma carpeta (renombrar `image` se lleva `image-1.png`, `image-15.png`…).
  Hay que construir el conjunto de stems de TODA la carpeta, no solo de los
  planificados, procesar primero los stems largos y saltar cualquier fichero
  cuyo nombre-tras-el-stem no empiece por `.` o `-`, o cuyo
  `stem-antes-del-primer-punto` sea el de otro adjunto.
- Si ya hubo daño colateral: para cada adjunto sin fichero buscar en su carpeta
  el mapeo `old_stem → new_stem` donde su stem empiece por `old_stem` y el
  siguiente carácter sea `-` o `.`; el fichero actual es `new_stem + sufijo`.
  Verificar por tamaño (`filesize` del metadata) cuando haya ambigüedad.
- Al eliminar referencias muertas, comparar SIEMPRE con `urldecode()`: los
  enlaces con `%C3%B1` fallan `file_exists()` y se borran bloques válidos.
- Bloques a borrar: por `"id":<aid>` en el JSON del bloque (image/file),
  más una pasada aparte para HTML clásico `<div class="wp-block-file">`.
- Verificación final obligatoria: HEAD de todas las URLs `wp-content/uploads`
  citadas en los posts → 0 rotas, y comprobar que ningún adjunto usado
  conserva nombre genérico.

