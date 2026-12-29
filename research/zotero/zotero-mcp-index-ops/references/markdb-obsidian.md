# MarkDB-Connect + Obsidian (notas Markdown enlazadas a Zotero)

Plugin Zotero `daeda@mit.edu` (MarkDB-Connect): escanea una carpeta de notas
`.md` y etiqueta con `ObsCite` los ítems de Zotero cuyo `zotero_key` aparece en
la nota; desde el menú contextual del ítem abre la nota en Obsidian. Config en
`prefs.js` del perfil (`extensions.zotero.mdbc.*`), con Zotero CERRADO:

- `sourcedir`: ruta de las notas; `filefilterstrategy=customfileregexp` y
  `filepattern` regex JS (p.ej. `".+\\.md$"`; en prefs.js los backslashes van
doblados igual que en JSON) porque por defecto solo acepta ficheros `@*.md`.
- `matchstrategy=zotitemkey` + `zotkeyregexp` (con grupo de captura): para notas
exportadas de Zotero que llevan `zotero_key: "XXXXXXXX"` en el YAML. NO usar
`citekeyyaml` salvo que la biblioteca tenga poblado el campo Zotero
`citationKey` (en la biblioteca del usuario está vacío → 0 coincidencias aunque
el citekey del YAML coincida con el `key` del ítem).
- `mdeditor=obsidian`, `obsidianvaultname=<nombre de la carpeta vault>`,
  `tagstr=ObsCite`.
- Al arrancar Zotero el plugin sincroniza solo y crea el tag `ObsCite`. Verificar
  copiando `~/Zotero/zotero.sqlite*` a scratch (la BD viva está bloqueada); en
  Zotero 10 la tabla es `tags(name)` no `tag`.
- El escáner ignora symlinks (`zfile.isSymlink()`): la carpeta fuente debe ser
  real, no un árbol de enlaces.

Obsidian (Flatpak `md.obsidian.Obsidian`): config en
`~/.var/app/md.obsidian.Obsidian/config/obsidian/obsidian.json`. **Una bóveda
NO debe ser `~/workspace` o `~/produccion`**: Obsidian indexa todos los archivos
del árbol (480k ficheros / 26G) y parece colgarse al arrancar. Crear una bóveda
dedicada solo con `.md` (p.ej. `~/Documentos/Biblioteca-MD` copiando
`~/produccion/Literatura`, 6.380 notas / 31M en metadatos), escribir
`obsidian.json` con una sola vault `open:true` (id = hex de 16) con Obsidian
cerrado (`flatpak kill md.obsidian.Obsidian`), y relanzar; tarda segundos y crea
`.obsidian/` al momento. Si se quiere fuente única sin duplicar, apuntar bóveda
y `sourcedir` a la misma carpeta real de notas.

## Las notas exportadas NO traen el texto del PDF

La carpeta `~/produccion/Literatura` (y su copia en la bóveda) contiene solo
metadatos + abstract. Si el usuario quiere leer/buscar el contenido en Obsidian,
añadir el texto extraído del PDF de cada ítem:

1. Copiar la BD a scratch (`cp ~/Zotero/zotero.sqlite* ~/.hermes/cache/scratch/`)
   y mapear `zotero_key` → PDF: `itemAttachments.parentItemID` → `items.key` del
   padre; el adjunto es `~/Zotero/storage/<attachmentKey>/<path sin 'storage:'>`
   con `contentType='application/pdf'`.
2. Extraer con `pymupdf` (instalado en el python del host); ~0,1 s/PDF, ~4.400
   PDFs ≈ 9-18 min y ~330 M caracteres. No usar OCR si hay capa de texto.
3. Idempotencia: añadir bloque con marcadores al final de cada `.md`
   (`<!-- inicio-texto-pdf -->` … `<!-- fin-texto-pdf -->`) y saltar ficheros que
   ya lo tengan; así se puede repetir sin duplicar. Hacer backup del vault antes.
4. Registrar aparte `no_pdf` (notas sin adjunto), `low_text` (PDF escaneado sin
   capa de texto: `len(texto)<200`, candidatos a OCR) y `errors` (adjunto
   inexistente). No inventar texto para esos casos.
5. Obsidian no siempre reindexa un cambio masivo en caliente: reiniciar Flatpak
   tras el lote; la bóveda con texto completo (352M) abre igualmente rápida.
6. La copia de la biblioteca original (`~/produccion/Literatura`) queda intacta;
   si se actualiza allí, recopiar a la bóveda (o unificar ruta fuente/vault).

Resultado de referencia en esta biblioteca: 4.450 notas con PDF, 4.439 con texto
anexado, 1.920 sin PDF, 8 sin capa de texto y 3 adjuntos rotos.

## Adjuntos rotos o corruptos: diagnosticar y reparar

El fallo `Failed to open file ... as type pdf` de pymupdf puede ser un adjunto
que EXISTE pero está corrupto, no inexistente. Comprobar con `file -b`, `pdfinfo`
y `xxd`/`stat -c '%s %b'`: un fichero de tamaño múltiplo de 16 KB con bytes
`00` (sparse, `%b` mucho menor que `%s`) es un fichero de ceros irrecuperable.
Un PDF válido de la misma obra puede estar en el `storage` de otro ítem duplicado
o en `~/produccion/zotero_pdfs` (ambos pueden contener la misma copia truncada:
comparar tamaño antes de copiar).

Reparación (con Zotero CERRADO y backup de `~/Zotero/zotero.sqlite`):

1. Identificar el ítem padre real: el `zotero_key` del `.md` es el `key` del
   ítem regular; su adjunto es la fila `itemAttachments` con `parentItemID`.
2. Elegir la fuente correcta por título/DOI del ítem, NO por el nombre del
   fichero: varias filas pueden llamarse igual y pertenecer a papers distintos
   (importación defectuosa). Verificar que el PDF elegido corresponde al título.
3. Si hay PDF válido de esa obra: copiarlo al directorio del adjunto roto,
   borrar el corrupto, actualizar `itemAttachments.path` a `storage:<nuevo-nombre>`
   y el `title` del adjunto en `itemDataValues` (vía `itemData` fieldID de title).
4. Si no existe PDF válido para ese paper, NO pegar el PDF de otro ítem aunque
   se llame igual: borrar los ficheros del directorio y mover el adjunto a la
   papelera con `INSERT OR IGNORE INTO deletedItems (itemID, dateDeleted)`.
5. Reiniciar Zotero y verificar cada PDF con `pymupdf` (`page_count`, caracteres),
   y anexar el texto a la nota como en la sección anterior.

No confundir con los adjuntos sin fichero de los 23 sin PDF: esos tienen solo
`.zotero-ft-cache` (texto de Zotero, sin PDF) y no se reparan copiando ficheros.