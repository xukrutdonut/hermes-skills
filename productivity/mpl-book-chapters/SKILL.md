---
name: mpl-book-chapters
description: Use when improving neurogenetics book chapters in situ.
---

# Libro de neurogenética — mejora de capítulos

Repo: `/home/arkantu/workspace/proyectos/wordpress-mpl-publisher-gateway`. Lee `INSTRUCCIONES.md` e `INDICE_LIBRO.md` antes de tocar nada.

Flujo: un capítulo por `delegate_task` (secuencial, no en paralelo). El subagente lee `propuestas/<id>.html`, lo mejora y reescribe el MISMO archivo.

Reglas para el prompt del subagente:
- HTML de bloques WP; corrige ortografía/gramática/estilo; divide párrafos largos.
- NO cambiar hechos clínicos ni cifras; NO inventar referencias.
- NO borrar ni editar shortcodes `[zotpress ...]`, imágenes ni secciones.
- No traducir términos estándar; no renumerar el título.
- Responder en español con los cambios principales; `output_schema` {id, changes}.
- En el prompt del child: «Lee los ficheros con read_file (no web_extract)» — web_extract bloquea direcciones privadas/locales.
- En el prompt del child: «reescribe el MISMO archivo (sin copias en scratch)» — el child a veces intenta volcar una copia en /home/arkantu/.hermes/cache/scratch y recibe Permission denied; y write_file se niega a sobrescribir sin lectura previa, así que debe releer el archivo antes de reescribirlo (o usar patch).
- Capítulos grandes (≳15 KB): prompt ligero — reglas inline, sin leer INSTRUCCIONES.md/INDICE_LIBRO.md; el contexto grande dispara compresión y el child muere antes de escribir.

Tras cada lote:
- Reconcilia la cola con un barrido de mtime (`ls -la propuestas/*.html` filtrando por la fecha de hoy) en vez de fiarte del orden de los avisos: los lotes llegan desordenados y con retraso; el barrido dice qué capítulos llevan ya mejora y cuál toca.
- Si el owner sale sin registrar resultado («owner exited before recording a terminal result»), NO reintento ciego: mira primero las últimas líneas del transcript (`tail /home/hermeswebui/.hermes/cache/delegation/live/<deleg_id>/task-0.log`) — si aparecen `write_file` o `patch` con `success: true`, el child ya escribió; luego confirma con mtime y grep de una frase característica en `propuestas/<id>.html`. Si está escrito y verificado, cuenta como hecho. Si solo quedaron parches parciales (child murió a mitad), lanza una pasada de cierre con el mismo prompt ligero indicando que el archivo ya tiene una pasada parcial.
- Varios lotes del mismo capítulo pueden terminar desordenados o duplicados (reintentos solapados): el último escritor gana; verifica el estado final con mtime + grep de una frase característica del último cambio reportado, no con el orden de los avisos.
- Si el child murió antes de escribir (mtime viejo), reintenta una vez; la V100 a veces corta conexiones bajo carga (APIConnectionError) y el reintento pasa.

Entorno: delegación actualmente en V100 ninfer :8090 (qwen4-35b-a3b, sin auth); RX480 :8081 inestable (bucle de reinicios con key rotativa).