---
name: certificados-valencia
description: Descargar modelos de examen de valencià JQCV/CIEACOVA/EOI.
---

# Certificados de valencià: exámenes y convocatorias

Procurar modelos de examen y convocatorias para acreditar valencià (niveles A2-C2) cuando el usuario se presenta a las pruebas oficiales (p. ej. para baremo OPE).

## Qué es cada organismo
- **CIEACOVA** = Comissió Interuniversitària d'Estandardització d'Acreditacions de Coneixements de Valencià. Exámenes de las 7 universidades valencianas. Sitio oficial: `cieacova.com`. Sus certificados equivalen a los de la JQCV y las EOI.
- **JQCV** = Junta Qualificadora de Coneixements de Valencià (Generalitat). Sitio: `www.jqcv.gva.es`.
- **EOI** = Escoles Oficials d'Idiomes (también publican modelos).

## Fuentes de modelos de examen
1. **Academia La Llibreta** (colección pública completa, resuelta + audios):
   - Web índice: `academialallibreta.es/tu-centro-de-estudios-en-valencia/clases-valenciano/examenes-valenciano-cieacova/` (y versión `?lang=va`, y `.../examenes-valenciano-jqcv/`)
   - Moodle con los archivos: `aula.academialallibreta.es/course/view.php?id=198` (el curso "Exàmens valencià"). Cada nivel tiene una sección: `course/section.php?id=<sectionId>` (lista sus recursos con etiquetas). Los archivos son públicos, no piden login.
2. Sitios de los servicios lingüísticos de las universidades (UJI, UPV, UMH) y criterios de evaluación en cieacova.com.

## Procedimiento de descarga
1. Convocatoria oficial (fechas, inscripción, estructura): bajarla de `cieacova.com` — enlazan todas las convocatorias marco (PDF). Leerla con `read_file` (extrae texto de PDF).
2. Enumerar el nivel deseado: `curl` el `course/section.php?id=<id>` y extraer pares `etiqueta -> mod/resource|folder/view.php?id=N` con regex sobre los `<a href>`.
3. Descargar cada recurso siguiendo la redirección de `mod/resource/view.php?id=N`: con `urllib`/`curl -L` la redirección aterriza en `pluginfile.php/…/mod_resource/content/0/<archivo>` que sí es público. Guardar por convocatoria en subcarpetas.
4. Verificar con `file --mime-type`: los PDF deben ser `application/pdf`, nunca `text/html`.

## Trampas
- **`web_search` puede devolver arrays vacíos** para consultas con tildes/ortografía en valencià. No concluir "no hay resultados": caer a `web_extract` sobre `html.duckduckgo.com/html/?q=…` o `bing.com/search?q=…`.
- **Los recursos de audio son la trampa mayor**: `mod/resource/view.php` que apunta a un `.mp3` devuelve una **página HTML del reproductor**, no el archivo (se descarga un `text/html`). El MP3 real está embebido en esa página como `https://aula.academialallibreta.es/pluginfile.php/…/content/0/NOMBRE.mp3` — extraerlo con regex y descargarlo directamente. Así se baja el audio de comprensión oral.
- Los `mod/folder` (p. ej. "proves orals") agrupan sub-recursos; expandir el folder para listar cada archivo.
- Los cuadernos de examen a veces son **escaneos sin capa de texto**: `pdftotext` puede fallar, no implica que el PDF esté corrupto.
- La fecha de inscripción suele **cerrar semanas antes del examen** (la de gener 2027 cerró el 19 nov 2026 para examen de enero). Al preparar un plan, avisar si la ventana de matrícula ya pasó (la alternativa es la convocatoria de maig-juny).

## Detalle del formato actual (paquete de enero 2025)
Estructura del C2 CIEACOVA y mínimos de palabras: ver `references/estructura-c2.md`.
