# Recuperar imágenes rotas: mapa firma → causa

## Firma en el contenido → qué es

| Firma observada | Significado |
|---|---|
| fence de tres backticks | Reescritura LLM que devolvió markdown en vez de HTML |
| `"figure":{...,"url":"..."}` | Bloque JSON de imagen inventado/copiado dentro del párrafo |
| `"},` + comilla tipográfica | Cierre de ese JSON filtrado; el texto posterior queda corrupto |
| `example.com` | URL plantilla del esquema, nunca resuelta |
| `<figure id="...">` | `id` no estándar inyectado por el asistente |
| `wp-image-N` con N sin adjunto | Bloque `wp:image` apuntando a attachment inexistente |
| src `...-WxH.png` que da 404 | Solo falta la variante redimensionada → usar el src canónico |
| basename con `+` o `%2B` | Nombre de fichero corrupto al migrar |

## Secuencia de diagnóstico

1. `src` del `<img>` vs `find` de `uploads` (basename) → ¿existe el fichero?
2. Si no existe: ¿existe el attachment (`media_dump`) y su
   `_wp_attached_file`? → distinguir "adjunto sin fichero" de "ref inventada".
3. ¿Hay revisión con el src bueno? (`revs.php` / `revcontent.php`) →
   recuperar el markup original completo de la sección.
4. Solo entonces decidir: reparar src, restaurar el bloque original, o
   proponer 2 imágenes nuevas al usuario.

## Estrategia de reparación aplicada con éxito (8820, 7874)

- Reconstruir el artículo con: intro (h2 + 3 párrafos) → **figura real con
  pie** (imagen del adjunto existente) → secciones `h3` → imagen final.
- Convertir los `h4` inyectados a `h3` para no romper la jerarquía.
- Validar el HTML generado contra las firmas de corrupción **antes** de
  aplicarlo (`</p></p>` dobles incluidos).
- Aplicar por `eval-file` con guarda md5 + backup, y verificar por HTTP.
