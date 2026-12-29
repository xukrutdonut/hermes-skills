# Verificar antigüedad / tiempo trabajado de un facultativo vía registros públicos (C. Valenciana)

Use when the task is "cuánto tiempo trabajado / qué antigüedad tiene X" (candidato, colega, oposición) and you do NOT have the official listado at hand, or the subject is a third person.

## Qué es público y qué no (reglas de dominio)
- **Vida laboral / tiempo en Seguridad Social de otra persona NO es consultable por internet** (RGPD): solo la titular, con cert/cl@ve en la sede electrónica de la SS. Nunca prometer que se puede obtener de un tercero.
- **Consulta individual de las listas de empleo temporal** (san.gva.es → consulta situación personalizada): exige identificación de la propia persona (DNI + verificación/certificado). Los terceros no entran.
- **Sí es público**: resoluciones del DOGV (listados de admitidos/excluidos de OPE con DNI + nombre completo) y, con navegación manual, los PDFs de valoración de méritos de las OPE/estabilización en san.gva.es.

## Rastrear en DOGV (lo que funciona)
1. **Google site: es el único buscador que funciona aquí.** `site:dogv.gva.es "APELLIDOS NOMBRE"` (mayúsculas, apellido compuesto entero). El buscador propio del DOGV (dogv-portal-frontend, /es/buscar, /es/cercador) redirige a la home para accesos automatizados; el buscador Liferay de san.gva.es tokeniza mal la frase y devuelve cientos de resultados irrelevantes. No gastar tiempo en ninguno de los dos.
2. Los snippets de Google ya muestran el fragmento con la línea de la persona. En las páginas públicas el DNI sale **truncado** (últimas cifras + letra, p.ej. "...330F"): junto al nombre completo basta para confirmar identidad.
3. **El DNI completo está en la exportación XML**: `https://dogv.gva.es/dogv-portal/export/disposicion/xml/dinamico/<id>?lang=es_es`. El `<id>` numérico aparece en la URL del snippet de Google. Localizar la línea con `body.find(apellido)`; para saber la categoría, el último encabezado `FED de ... / FED ...` anterior a esa línea (regex sobre el texto previo).
4. **El contenido de `resultat-dogv?signatura=AAAA/NNNNN` carga en un iframe**: web_extract devuelve solo la cáscara ("Iframe resultat-dogv"). Leer con browser_exec: `js("document.querySelector('iframe').contentDocument.body.innerText")`. El iframe incluye el anexo completo con TODOS los aspirantes de la convocatoria — buscar la línea con `.find()`.
5. Google indexa solo una fracción: variar la consulta (apellido solo, con/sin segundo apellido, DNI parcial) para no dejar registros fuera. Si no aparece el listado de valoración de méritos de un proceso, no significa que no exista — significa que no está indexado.

## Los listados de valoración de méritos (la puntuación de antigüedad)
- La fase de concurso barema **servicios prestados** y publica DNI + puntos por mérito. Es la única fuente pública que convierte "registro" en "tiempo": baremo típico 0,2 pt/mes → meses ≈ puntos / 0,2.
- **No están en Google ni en el buscador del DOGV**: son PDFs colgados de san.gva.es. Puerta de entrada: los cuadros generales por OEP, que dan las fechas de provisional/definitivo por categoría:
  - `https://www.san.gva.es/documents/d/recursos-humans/cuadro_web_conc_meritos_20_2021` — estabilización concurso de méritos Ley 20/2021 (la antigüedad es el mérito principal)
  - `cuadro_web_conc_opo_20_2021` — concurso-oposición Ley 20/2021
  - `cuadro_web_conc_opo_17_18_est19` — OEP 2017-18-Est19
- Después navegar san.gva.es → OEP → categoría → resolución definitiva de valoración. La página del concurso de estabilización muestra el contenido central vacío para web_extract (solo menú lateral): usar browser_exec para leerla.

## Inferir antigüedad desde los registros
- El registro más antiguo (p.ej. admitido en una OPE de 2009) da una **cota mínima**: para ser admitido a una OPE de FEA hacía falta ya el título de especialista. El ejercicio real empezó antes (residencia MIR previa).
- **Listados de admitidos ≠ trabajo efectivo**: solo acreditan participación en el proceso. No convertir "admitido" en "años trabajados".

## Verificación de identidad
- **Cruzarse el DNI entre varios documentos**: las erratas existen (el DNI aportado por el usuario puede diferir del oficial en un dígito). El nombre completo (apellidos compuestos incluidos) es el ancla fiable; si el DNI difiere, señalarlo y no asumir cuál es el bueno.
