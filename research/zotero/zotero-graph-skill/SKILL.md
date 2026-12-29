---
name: zotero-graph-skill
description: "Metaanálisis y gráficas desde Zotero, con motor R+Python."
version: 1.0.0
author: arkantu, Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [zotero, metaanalisis, metaanalysis, forest, funnel, R, metafor]
    related_skills: [zotero-mcp-index-ops, pi-coding-agent-config]
---

# zotero-graph-skill — Metaanálisis desde Zotero

Proyecto en `~/workspace/proyectos/zotero-graph-skill/` (SKILL.md completo,
README, tests y datos demo allí). Motor estadístico doble que se valida
cruzadamente: R+metafor (`scripts/metafor_run.R`, gold standard) y Python/scipy
(`scripts/meta_pool.py`, fallback) producen el mismo pooled (<0.005 diff) e I²
idéntica para RR/OR/HR/MD/SMD/PROP en FE y DL. R (4.6.1) + metafor (5.2.1) + jsonlite
viven en `~/R/library`; el wrapper R añade `.libPaths` solo.

Verificado contra biblioteca REAL MOGAD (12-2026): el pipeline reproduce el
metaanálisis publicado de Ali 2026 (IL-6R en MOGAD): pooled proporción sin
recaída 84.9% (IC 78.7-89.6), I²=0%, idéntico al artículo. Datos de la tabla 2
extraídos de fulltext, 6 estudios (Comet 18/18, Ringelstein 11/14, Capecchi
14/16, Xu 7/10, Shi 7/8, Vilaseca 100/116) en `examples/output/`.

## When to Use

- El usuario pide combinar estudios (metaanálisis) de la biblioteca Zotero:
  pooling RR/OR/HR/MD/SMD, forest plot, funnel plot, Q/I²/τ², meta-regresión.
- Un agente pi-zotero (qwen4) necesita ejecutar análisis (vía MCP wrapper).
- NO: simple búsqueda/lectura Zotero (skill zotero-mcp-index-ops), ni inventar
  datos clínicos.

## Cómo ejecutar

```bash
P=~/workspace/proyectos/zotero-graph-skill
# Pipeline completo desde colección Zotero (export→pool py+R→plots→resumen.md):
python3 $P/scripts/meta_run.py --collection <KEY> --effect RR --method DL --outdir runs/meta1
# Con CSV propio:
python3 $P/scripts/meta_run.py --csv $P/tests/data/demo_binary.csv --effect OR --method DL --outdir /tmp/m
# Pooling JSON (py | R):
python3 $P/scripts/meta_pool.py f.csv --effect SMD --covariate year --json
Rscript $P/scripts/metafor_run.R f.csv --effect MD --out r.json
# Plots desde un result JSON:
python3 $P/scripts/meta_plots.py result_py.json --kind forest --out forest.png
```

Formato CSV, una fila por estudio: binario `a,b,c,d` (tabla 2x2) o `effect,se`
(log para RR/OR/HR); continuo `ni,nc,mi,mc,sdi,sdc`; `study` obligatoria, opcional
`year`, covariable (nombre libre) para `--covariate`. Detalles y formato de nota
Zotero (`a=12` por línea) en el proyecto: `~/workspace/proyectos/zotero-graph-skill/references/formato-datos.md`.

## Análisis general estilo Julius (perfil Hermes `zotero`)

Para EDA, contrastes, regresión, gráficas y forest/funnel fuera del formato de
metaanálisis por estudio, el perfil `zotero` tiene la skill
`zotero-data-analysis` y el entorno listo:

```bash
PY=~/workspace/zotero-analysis/.venv/bin/python   # pandas, scipy, statsmodels, matplotlib, seaborn, openpyxl
$PY ~/workspace/zotero-analysis/stats_tool.py profile datos.csv --group grupo --outdir runs/eda
$PY ~/workspace/zotero-analysis/stats_tool.py forest meta.csv --log --effect-name RR --outdir runs/meta
```

`stats_tool.py forest` toma `study,effect,ci_low,ci_high` (escala log con `--log`),
calcula FE/DL, Q, I², τ², Egger y dibuja forest + funnel. Para datos crudos por
estudio (a,b,c,d; ni,nc,mi,mc,sdi,sdc; PROP x/n) sigue usando `meta_run.py`
de arriba (R metafor + validación Python).

La skill `zotero-data-analysis` del perfil `zotero` lleva además absorbidos en su
`scripts/`: `forest_plotter.py` (FE/DL + forest desde `effect,lower,upper`),
`forest_styler.py` (forest con subgrupos y salida PDF/SVG) y `duckdb_analyze.py`
(SQL DuckDB sobre CSV/XLSX; duckdb + xlrd en el venv). Las skills del Hermes
Market equivalentes (`meta-analysis-forest-plotter`, `forest-plot-styler`,
`data-analysis`, `exploratory-data-analysis`, `statistics-verifier`,
`results-analysis`) se instalaron, se sintetizaron aquí y se borraron para no
dejar duplicados — no reinstalarlas sin motivo; el conocimiento ya está en
`zotero-data-analysis` si es nuevo.

## Ejecución DESDE HERMES con subagentes qwen4 (recomendado, 12-2026)

El zotero-agent-chat (qwen4) en orquestación abierta entra en bucles de relectura
(fulltext sin item_key, read n=1 repetido, search_items en espiral) y vuelca
20+ fulltexts al contexto (~150k tokens) → OOM/SIGKILL del serve. Para usarloSIN ese riesgo, Hermes orquesta y qwen4 solo extrae números por SUBAGENTE:

```bash
P=~/workspace/proyectos/zotero-graph-skill
# Extracción delegada: 1 subagente qwen4 por estudio + pooling py+R + plots:
python3 $P/scripts/subagent_extract.py --collection <KEY> --effect HR --outdir /tmp/m \
    --measure-brief "HR de recaída con IC95 tratado vs control" [--key K1,K2] [--limit N]
```

`subagent_extract.py`: lista la colección, y por cada item lanza UNA llamada
`pi --mode json` fresca (PI_CODING_AGENT_DIR=~/.pi/zotero) con un prompt cerrado
que pide SOLO un JSON {label,a,b,c,d,effect,se,x,n,...,fuente}. El contexto NO
se acumula entre estudios (raíz del OOM), cada item se lee una vez, y los que no
tienen el dato se marcan — el pooling sigue con los que sí. Los metaanálisis ya
publicados aportan filas etiquetadas 'Estudio X via metaanálisis AÑO' (preferencia
del usuario).

LECCIÓN 12-2026: `meta_pool._read_effect_rows` debe OMITIR filas sin datos
numéricos (warn + continue), NO abortar — una fila vacía de un subagente sigue
adelante con las demás. Un fallo aceptable (no es bug): si un subagente devuelve
texto explicativo en vez de JSON, esa fila se descarta y el meta_run sigue;
verificar la columna `fuente` del CSV para saber qué se incluyó.

## Forest plot por tipo de tratamiento + referencia bibliográfica

El usuario quiere cada estudio etiquetado con su TIPO (agudo vs modificador de la
enfermedad/DMT) y la REFERENCIA bibliográfica del dato en la propia gráfica:

```bash
P=~/workspace/proyectos/zotero-graph-skill
python3 $P/scripts/forest_tipos.py --csv estudios.csv --effect HR \
    --out examples/output/forest_tipos.png
```

CSV esperado: `study,type,effect,se,ref` (type = Agudo/DMT; effect,se en escala
log para HR/RR/OR). El script dibuja DOS PANELES apilados con su medida correcta
por tipo: DMT → HR (escala log, eje log), Agudo → proporción (effect/se en
logit, back-transform invlogit). NUNCA mezclar medidas distintas en el mismo
pooling ni en el mismo panel: juntar HR-log con logit-proporciones no es una
estimación válida. Colorea por tipo y dibuja `ref` como segunda línea de la
etiqueta. Para las citas, sacarlas de Zotero con `zotero-cli get metadata <KEY>`
(autores, revista, año, DOI) — nunca inventar la referencia del dato. Regla
previa: si una colección no tiene ≥3 filas homogéneas, el forest aún se entrega
con las que hay pero marcando pooled no interpretable o estudios sueltos sin
pooled.

CLASIFICAR POR TRATAMIENTO, NO POR ESTUDIO: el type es del BRAZO
(fármaco/intervención: "IVIG mantenimiento" = DMT, "plasmaféresis en ataque" =
Agudo), nunca del paper que lo reporta ni de la etiqueta del autor. Un estudio
de PRONÓSTICO o timing (p.ej. "tratamiento tardío vs temprano", "tiempo a
corticoides") NO es un tratamiento ni un brazo: no se le asigna Agudo/DMT ni
entra en un pooling de tratamientos — se cita en la síntesis narrativa aparte.

## Extracción de datos por el agente (sin notas preexistentes)

Cuando el usuario pide analizar una colección real y los items NO tienen notas
con datos numéricos, el agente (pi-zotero/qwen4 o Hermes) debe:
1. Listar la colección y evaluar QUÉ datos reporta cada estudio antes de
   prometer un pooling — las colecciones clínicas mezclan consensos, guías,
   reviews y   metaanálisis ya publicados con pocos estudios primarios.
2. Leer fulltext de cada candidato (`zotero_get_item_fulltext`) y extraer los
   valores EXACTOS del texto (tabla 2x2 o HR+IC95). Nunca extrapolar de
   gráficas ni inventar.

NO VOLCAR FULLTEXTS COMPLETOS AL CONTEXTO DEL LLM: leer 20+ papers enteros
infla el prompt a ~150k tokens y el serve Qwen4/rustingstrata (32 GB V100)
muerde SIGKILL en el prefill por OOM. La extracción de datos va por la shell:
`zotero-cli get fulltext <KEY> | grep -i -B2 -A2 "<termino>"` filtra solo la
línea que interesa; `zotero` read por páginas acota; y si el metaanálisis
usado ya tiene una nota/tabla con los datos (p. ej. la de Chang 2023 por
tratamiento), usarla directamente y verificar solo las cifras dudosas. Solo el
CSV del análisis llega completo al motor; los números se escriben ahí, no se
recitan en el chat.
3. Pasar los datos al motor por la vía INLINE: `zotero_meta_analyze_data` con
   studies=JSON (x/n para proporciones, a/b/c/d para 2x2, effect/se en escala
   log para HR) — no depende de escribir en la biblioteca ni de Zotero abierto.
   La vía alternativa (nota `a=.. b=..` por línea + `zotero_meta_run`) solo
   funciona con Zotero desktop abierto: sin GUI, manage_note falla con
   "No item found".
4. Ejecutar el pooling (py+R con validación cruzada) y generar los plots.
5. Detenerse SIN combinar si hay <3 unidades de datos comparables, y decirlo
   explícitamente. Verificado: qwen4 extrajo la tabla 2x2 real de Chen 2022
   (5/29 vs 15/30) y no inventó datos de los estudios con HR/ARR.

PREFERENCIA DEL USUARIO: los metaanálisis/revisiones sistemáticas YA
publicados de la colección NO se excluyen — sus tablas de resultados
(eventos/n por brazo, HR+IC95 por tratamiento) se usan como filas de estudio
adicionales etiquetadas "Estudio X (via metaanálisis AÑO)" para sumar más
casos. Solo se excluyen consensos/guias/reviews sin datos numéricos.

## Integración pi-zotero (qwen4, agente solo-MCP sin shell)

El wrapper `scripts/zotero_graph_mcp.py` expone 7 tools `zotero_meta_*`
(analyze_csv, analyze_data, forest, funnel, export, run, backfill) y está
registrado en
`~/.pi/zotero/mcp.json` (servidor stdio: `command` string + `args` array — pi
RECHAZA `command` como array) con `toolExposure` direct y wildcard
`mcp__zotero-graph__*` en `defaultTools`. Verificado con qwen4-35B-A3B
(rustingstrata): el modelo llama a las tools, calcula pooled/IC/I² y genera
PNGs correctos. La guía para qwen4 está en `~/.pi/zotero/SYSTEM.md`.

## Backfill de estudios primarios (metaanálisis publicado → artículos originales)

Cuando un metaanálisis ya publicado cita los estudios cuyos datos se usan en el
pooling, el usuario quiere recuperar los ARTÍCULOS ORIGINALES: añadirlos a la
biblioteca con su PDF y analizarlos directamente, prefiriendo los números
primarios a los agregados de la tabla del metaanálisis. Flujo por estudio:
1. Sacar la cita (autores/año/DOI/PMID) de la tabla o referencias del
   metaanálisis; si falta el DOI, `web_search` con título+autores (máx 2
   intentos). Comprobar antes con `zotero_search_items` que no esté ya en la
   biblioteca.
2. Añadir con la tool MCP `zotero_meta_backfill` (`identifiers=[{label,
   doi|pmid}, ...]`, `collections=<colección>`) — añade cada uno con su PDF
   open-access (attach_mode auto).
3. Leer el fulltext del artículo original (`zotero_get_item_fulltext`) y
   extraer los números reales; usarlos en el pooling en lugar de los agregados.

GATE CRÍTICO: toda ESCRITURA en Zotero (add/backfill/notas) requiere el GUI de
Zotero abierto — la API local :23119 solo existe con el proceso corriendo; sin
él, `zotero-cli add` falla con `[Errno 111] Connection refused`. La LECTURA
(get/fulltext) funciona sin GUI. Antes de prometer un backfill, comprobar
`curl :23119` o pedir al usuario que abra Zotero.

## Pitfalls

- No inventar datos: si una fila del CSV no trae `a=`/`ni=`/`effect=`, el
  pooling la ignora — verificar el CSV antes de interpretar.
- BUCLE DE FULLTEXT (visto 12-2026 con qwen4/rustingstrata temp 0): al agotar
  los items reales de la colección, el modelo empieza a inventar claves falsas
  (ABC12345, 11111111…) y repite `zotero_get_item_fulltext` en bucle
determinista. Mitigación en `~/.pi/zotero/SYSTEM.md`: claves solo de
  listados de búsqueda/colección, máx ~10 fulltexts por metaanálisis, y al
  agotar candidatos pasar DIRECTO a `zotero_meta_analyze_data` (o parar si
  <3 estudios). Si ves el bucle, cancelar la sesión y reiniciar: el contexto
  ya está envenenado con las llamadas repetidas.
- PROBADO con pi: el agente qwen4 DEBE pasar los números inline a
  `zotero_meta_analyze_data` (studies=JSON con x/n o a/b/c/d o effect/se) en vez
  de escribir notas (el MCP falla "No item found" si Zotero desktop está
  cerrado). Cada tool nueva necesita su entrada en `toolExposure` de mcp.json
  (el wildcard `*: codemode` la oculta). Prompt directo "EJECUTA la tool AHORA"
  para vencer la renuencia de qwen4 a llamarla; limitar lecturas de fulltext
  (agota su presupuesto de output ~16k tokens).
- Para proporciones de un solo brazo (p.ej. % sin recaída) usar `effect=PROP`
  con columnas `x,n` (pooling logit, back-transform invlogit).
- En neuroinmunología (MOGAD/NMOSD/EM) la prevención de recaídas se publica
  casi siempre como HR o ARR, NO como tablas 2x2: planificar `effect=HR` con
  `effect,se` en escala log para esas preguntas, no esperar columnas a,b,c,d.
- NO HACER UN SOLO POOLED CON COMPARACIONES DE DIRECCIÓN OPUESTA: juntar
  'tratamiento vs no-tratamiento' (HR<1) con 'tratamiento X vs el mejor brazo de
  referencia' (HR>1 porque el denominador es el bueno) produce un pooled ~1 con
  I²>90%, numéricamente correcto pero clínicamente vacío. Separar por pregunta
  homogénea (p.ej. solo 'vs no-tratamiento') y entregar un forest por tipo
  (agudo/DMT) con pooling solo dentro del grupo homogéneo; externalizar a la
  síntesis narrativa lo que no se puede poolar.
- El dato está en los textos, no en los metadatos: revisar primero la mezcla
  de la colección (cuántos son primarios) antes de prometer un pooling.
- zotero_meta_backfill usa `zotero-cli add doi|pmid --collections X --attach-mode auto`:
  --collections SÍ existe para doi/pmid (no solo para file); si se omite, el item
  entra sin colección. También `add file` requiere --attach-mode auto para PDF. Verificado con biblioteca real MOGAD (Comet RGHDK9V7, Capecchi AHJSK58X, Xu F75YT3PL, Shi 8HDD79MC añadidos; Ringelstein ARZKNVUD; 2 con PDF open-access, 2 paywalled).
- metafor NUNCA es dependencia de jsonlite; instalar ambos en `~/R/library`.
- En R, `cbind(...)` inline dentro de `rma()` falla por evaluación perezosa;
  pasar columnas nombradas (`ai=, bi=, ci=, di=`), como hace el wrapper.
- `meta_plots.forest_plot` lee `per_study` con `ci_low_nat`/`ci_high_nat` en
  TODAS las medidas (RR/OR/HR/PROP/MD/SMD); no usar `ci_low`/`ci_high` ahí (no
  existen en per_study; KeyError solo para MD/SMD). Hedge: tras tocar plots,
  revalidar un CSV continuo (`--effect MD`) que el forest se genere.
- DOI de revistas Elsevier (EJPN, MSRD): Crossref a veces NO indexa el artículo
  (query.bibliographic devuelve otra cosa); el DOI exacto se saca con la API de
  contenido de Elsevier a partir del PII de la URL de ScienceDirect:
  `curl api.elsevier.com/content/article/pii/<PII>?httpAccept=text/xml | grep -oE
  "10\.1016/[A-Za-z0-9./-]+"`. Usar ese DOI en `zotero-cli add doi`.
- `zotero-cli add doi --attach-mode auto` puede imprimir "no open-access PDF
  could be downloaded" y aun así dejar el PDF adjunto (descarga posterior vía
  OpenAlex/fetch); antes de declarar un item sin PDF, comprobar con
  `zotero-cli get children <KEY>` si hay attachment application/pdf y verificar
  el `file` del PDF en storage.
- Items añadidos por backfill: asignar la colección TEMÁTICA (p.ej.
  Desmielinizantes) además de la específica (MOGAD) para respetar la taxonomía
  del usuario; verificar después con `get metadata` que `collections` contiene
  ambas keys.
- La raíz de un bucle de `zotero_get_item_fulltext sin item_key` es el agente
  tratando la key como opcional. Cualquier tool MCP `zotero_get_item_*` exige
  item_key; una llamada `{}` devuelve basura genérica y el LLM la reintenta
  como si hubiera más (bucle determinista). El SYSTEM.md/AGENTS.md del chat
  debe declarar item_key OBLIGATORIO y prohibir >3 llamadas repetidas a la
  misma tool.
- ORQUESTAR LO ABRE TODO A BUCLES: los diente de sierra de qwen4 (fulltext sin
  key → read n=1 → search espiral) son síntomas de que un LLM pequeño no debe
  orquestar una exploración abierta de N artículos. La solución robusta es
  `subagent_extract.py`: UN subagente qwen4 por estudio con prompt cerrado y
  contexto fresco — ni relectura ni acumulación de contexto. Hermes resume y
  corre el motor determinista.
- El MCP corre el motor en el python del host (`HOST_PY` en el wrapper); el
  sandbox de pi solo ejecuta el wrapper stdlib.

## Verificación

`python3 $P/scripts/meta_run.py --csv $P/tests/data/demo_binary.csv --effect OR
--method DL --outdir /tmp/check` debe imprimir `✓ coincide` y generar
forest/funnel.png. Los PNGs demo están en `$P/examples/output/`.
