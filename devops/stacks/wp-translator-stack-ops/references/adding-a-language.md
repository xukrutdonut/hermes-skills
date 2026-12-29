# Anadir un idioma destino (lado WordPress)

Los idiomas activos estan en la opcion `trp_settings` del sitio (una lista paralela de codigos). El translator solo cicla lo que este en `LANG_MAP` de `translator.py` Y cuya tabla de diccionario exista; habilitar el idioma (settings + tabla) es el prerrequisito que el traductor no hace por ti.

## Estructura de `trp_settings` (leida via `run_remote_php`)
```json
{
  "default-language": "es_ES",
  "translation-languages": ["es_ES","en_GB","de_DE",...],   // <- hay que anadir el nuevo
  "publish-languages":    ["es_ES","en_GB","de_DE",...],   // <- paralela a la anterior
  "url-slugs": {"es_ES":"es_es","en_GB":"en","de_DE":"de",...}  // code -> slug
}
```
No tocar el resto de claves (force-language..., formality, etc.). Solo anadir el idioma a `translation-languages` + `publish-languages` + `url-slugs` (slug p.ej. `it` para `it_IT`).

## CRITICO: update_option NO crea las tablas
`update_option('trp_settings', ...)` guarda los idiomas pero **NO crea ni puebla las tablas de diccionario** de los idiomas nuevos (la inicializacion solo dispara en admin/front-end que no se toca desde un `wp eval`). Si dejas el idioma a medio: los numeros salen `0/0` y el traductor no hace nada con el. Llave el paso de seeding manual (abajo) si no vas a forzar el filtro nativo.

## Procedimiento completo (via el contenedor del translator, PYTHONPATH=/app)
1. Alta en settings: leer `trp_settings`, anadir el/lo idioma(s) a `translation-languages`, `publish-languages`, `url-slugs`, `update_option`, releer para confirmar.
2. Comprobar si el plugin ya creo las tablas: `information_schema.tables` para `wp_trp_dictionary_es_es_<lang.lower()>`.
3. Si no existen, crearlas manualmente replicando el esquema EXACTO de una tabla buena (`SHOW CREATE TABLE wp_trp_dictionary_es_es_fr_fr`): id autoincrement, `original` longtext, `translated` NULL, `status`/`block_type` int DEFAULT 0, `original_id`, claves index_name/block_type, FULLTEXT original, ENGINE InnoDB utf8mb4_unicode_520_ci.
4. Sembrar `original` (y `original_id`) desde EL inventario mas completo disponible copiando de la tabla con mas filas (en_gb, ~25.9k) — `INSERT INTO nueva (original,status,block_type,original_id) SELECT original,0,0,original_id FROM wp_trp_dictionary_es_es_en_gb`. Dejar `translated` NULL/'' para que el fetch los coja.
5. Verificar: `get_language_stats(lang)` da total~25.9k con 0 traducidas, y `fetch_untranslated_batch(lang,10)` devuelve cadenas reales (no solo URLs). El translator los recoge al final del ciclo (el orden es la secuencia de `LANG_MAP`, anade los nuevos al final).

Nota: copiar el inventario de en_gb es correcto porque la columna `original` es SIEMPRE la cadena fuente (es), valida para cualquier idioma destino; en_gb es el mas completo pero sirve cualquiera de las tablas activas.

Referencia cruzada: la mitad translator.py (LANG_MAP, DEEPL_LANG_MAP, LANG_NAME_MAP, _LANG_TARGET_MARKERS, deploy) esta en el cuerpo de SKILL.md seccion "Anadir un idioma al translator".
