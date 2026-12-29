# apps/knowledgebase — arquitectura y contrato de datos

App de panel genético pediátrico (`/app/knowledgebase/`). Único app del
suite con "backend": pero **no es dinámico**. Es `api.php` que lee un JSON
pre-generado `data/api_data.json`, enrutado por `.htaccess`.

## Arquitectura (verifica `/api/*` en vivo, no des por muerto el backend)

- `.htaccess`: `/api/.*` → `api.php`; todo lo demás (ficheros reales y
  SPA fallback) → `index.html`.
- `api.php` hace `json_decode(file_get_contents(__DIR__.'/data/api_data.json'))`
  y sirve routing plano (grupos, genes, stats). **No hay BD ni proceso**: el
  "backend vivo" es el JSON + PHP estático en Hostinger.
- Para un deploy solo se suben dos ficheros: `data/api_data.json` y
  `index.html`. `api.php` y `.htaccess` rara vez cambian.
- Pitfall: un subagente pudo afirmar "el backend ya no existe" (porque un
  stack `webapps-static` se retiró del .105). Lo que responde 200 en
  `neuropediatoolkit.org/app/knowledgebase/api/*` es este PHP estático, no
  el stack retirado. Antes de concluir que falta el backend, haz
  `curl /app/knowledgebase/api/stats` y mira el contenido real.

## `data/api_data.json` — estructura

```json
{ "genes": { "<SYMBOL>": {gene...}, ... },   // dict por símbolo, 1.000+
  "groups": [ { id, label, description, color, gene_count, gene_symbols: ["SCN1A",...] } ],
  "stats": { total_genes, panel_version, by_group: [{group, genes}...], groups } }
```

Endpoints servidos: `/api/groups`, `/api/groups/{id}` (añade `genes` =
los del `gene_symbols` que existan), `/api/genes` (`?group=,?label=,?q=`),
`/api/genes/{symbol}`, `/api/stats`, `/api/panel/version`.

## Contrato del frontend — campos que ROMPEN la ficha si faltan

`loadGroup()` hace `fetch("${API}/api/groups/{id}")` y espera `data.genes`.
`renderGeneCard()` usa `.map()` **sin guard** sobre:
- `g.inheritance`  — OBLIGATORIO como array. Si falta → `TypeError` al renderizar.
- `g.mechanism_groups` y `g.clinical_labels` — arrays (pueden estar vacíos).

Y trata como objetos, no como escalares:
- `g.treatable` — objeto (`g.treatable.urgency/treatment/...`), **no bool**.
  Un `true` simpe no rompe pero no muestra nada útil.
- `g.links` — **`null`** si no hay enlaces. `{}` es truthy y renderiza una
  fila de links vacía (`g.links ? ...`).
- `g.mechanism` — string (`"loss_of_function"`) o array; contienen `"gain_of_function"`.
- `g.clingen` — si presente, objeto con `gene_validity`.

## Añadir una subcategoría nueva (grupo) de datos a Epilepsia

Receta validada (integración de genes externos, p.ej. Beyond the Ion Channel):

1. En `api_data.json`: append al array `groups` un grupo con `gene_symbols`
   (todos los símbolos que quieres en la subcategoría). Añade al dict `genes`
   cualquier símbolo que no exista aún, **normalizado al contrato** (los
   arrays vacíos + `treatable:{}` + `links:null`). `stats.total_genes` =
   len(genes); `stats.groups` = len(groups); añade `by_group`.
   No sobreescribas un símbolo ya curado en el panel: conserva su ficha rica.
2. En el `index.html` desplegado: añade `{ id:'<grupo>', label:` al array
   `groups` de la sección correcta de `HIERARCHY_CLINICA` (Epilepsia = `epi`),
   y una entrada `'<grupo>': '🚩'` en `groupIcon()`.
3. Sube SOLO `data/api_data.json` + `index.html` por FTP. El grupo aparece
   si `byId[gid] && gene_count > 0`; súbelo a un árbol ya existente para que el
   sidebar `loadGroup` lo pinte.
4. Verifica con cache-buster: `/api/groups/{id}` devuelve `genes` de longitud
   esperada, y **cada ficha** tiene `inheritance` de tipo `list` y
   `treatable` de tipo `dict` (simula el routing de `api.php` en Python antes
   de desplegar para validar sin tocar producción).

## Tratabilidad: fuente y deep-links de Treatable-ID

- Los genes `treatable` del panel provienen de Treatable-ID (treatable-id.org → app APEX
  en treatable-id.net) y Treatabolome. **Treatable-ID solo cubre 117 enfermedades curadas**
  (no las 1029 del panel); el resto de genes "tratables" son de Treatabolome y no tienen
  página allí.
- Deep-link a la página de la enfermedad (funciona sin sesión):
  `https://treatable-id.net/ords/r/a12231/treatable-id/disease-details?p6_diseaseid=<ID>`.
  El valor por defecto `https://www.treatable-id.org/` (portada) es el bug de "el enlace no
  abre la entrada del gen".
- Taxonomía de tratamiento de TID (8 tipos, coinciden con los chips 💊 del frontend
  `treatment_types_es`): Nutritional therapy, Vitamin & trace element, Pharmacological
  therapy, Solid organ transplant, Stem cell therapy, Enzyme replacement therapy,
  Gene-based therapy, Other.
- Cada página de enfermedad (por `disease-details?p6_diseaseid=N`) trae: nombre, gen/es,
  diagnóstico (síntomas neuro y no-neuro), tratamiento en episodios `[nivel, tipo,
  "Level of Evidence: N", terapia, efecto]`, y recursos (OMIM, GeneReview…).
- Para enriquecer un gen: si su símbolo aparece en alguna de las 117 enfermedades,
  escribe `treatable` como `{status:true, treatable_id_url:<disease-details>, treatable_id_name, tid_category, treatment_types, treatment_types_es, therapies, evidence_level, symptoms:{neural,non_neural}}`. No pisar `treatment` (lista ES) ni `urgency`
  existentes.
- El frontend resuelve la búsqueda por etiquetas con `buildGeneIndex()`: para replicar el
  buscador de TID hay que indexar en el `blob` los campos `treatment_types(+_es)`,
  `tid_category` y `symptoms.neural/non_neural`. `isTreatable()` debe devolver true si
  `treatable.status===true` (además de la heurística). Los chips de TREAT_TAGS deben
  coincidir exactamente con `treatment_types_es` para que `stemMatch` los encuentre.

## Tratabilidad: genes de Treatabolome (web caída → derivar de la curación previa)

- El portal de Treatabolome (`treatabolome.com` → redirige a `treatabolome.cnag.crg.eu`)
  es la fuente live. Frecuentemente está **en mantenimiento (404)** y no tiene dataset
  descargable accesible ni deep-links por enfermedad (es una tabla con búsqueda, no
  páginas). No perseguir el scrape de la web caída: derivar.
- Los genes `database:[TreatableID]` **sin símbolo en las 117 enfermedades de
  Treatable-ID** son los de Treatabolome (≈157). Para que entren en la búsqueda por chips
  💊: darles `treatment_types_es` **derivando** de la curación previa (`category` +
  `treatment[]` en español) con un mapeo por keywords sobre texto normalizado (sin
  acentos).
- Pitfalls del mapeo por keywords: (1) tokens cortos dan falsos positivos por solapamiento
  léxico — `"genica"` casa con `"ceto**genica**"` → usar tokens largos/distintivos
  (`"terapia genica"`,`"aav"`, fármacos); (2) quitar cláusulas de futuridad
  (`en investigacion`,`en ensayo`,`experimental`) antes de etiquetar o etiquetas
  "terapia génica" por boilerplate "× en investigación"; (3) eliglustat/migalastat son
  SRT/cicupe, NO ERT.
- Taxonomía de tags ES = idéntica a los chips TREAT_TAGS (8 tipos).
- Añade `treatabolome_url` (= "https://treatabolome.com") a cada gen de Treatabolome, y
  la ficha (`treatable-footer` + enlace 💊 ext) cita la fuente correcta por gen:
  `treatabolome_url ? 'Treatabolome' : 'Treatable-ID'`. Sin esto, los genes de
  Treatabolome apuntan erróneamente a la portada de Treatable-ID.
- `isTreatable()` también acepta `status==='partial'`; NO acepta `false`/`no`/`unknown`
  (sin terapia modificadora).
- Genera `treatment_types` (EN) y `treatment_types_es` (ES) juntos; `buildGeneIndex` ya
  indexa ambos.

## Divergencia repo ↔ deploy

El `index.html` **desplegado** puede tener `const API = '/app/knowledgebase'`
(subpath) mientras el repo local tiene `const API = ''` (raíz) e `svgUrl =
/diagrams/...` en vez de `${API}/diagrams/`. La versión desplegada es la
funcional. Antes de commitear ediciones del frontend, sincroniza el repo con
la versión subpath desplegada para que el siguiente deploy no la revierta
y para que diffs y md5 cuadren.

## Estructura 3D de genes (NGL Viewer + AlphaFold PDB) — patrón validado

Para genes canalopáticos/estructurales sin vía metabólica útil se incrusta un
PDB Viewer real: **NGL Viewer** autocontenido en `diagrams/vendor/ngl.js`
(~1.4 MB, se baja de jsdelivr y se sube local — sin CDN en runtime). Desde
`renderGeneCard` un botón '🔬 Estructura 3D' llama a `openPdbViewer(symbol)`:
1. `loadNGL()` inyecta el `<script>` bajo demanda (`if typeof NGL ===
 "undefined"`),
2. `new NGL.Stage(vp,{backgroundColor,quality:'high',sampleLevel:2})` y
 `stage.loadFile('${API}/diagrams/pdb/{symbol}.pdb',{ext:'pdb'})` +
 representación `cartoon` con color por gen (mapa `PDB_FILES`),
3. `stage.autoView()`; fondo `#070a14`; `toggleAxes(false)` opcional.

Los **PDB vienen de AlphaFold**, no de RCSB (que no tiene estructura
experimental para casi ninguno). Endpoints — ojo, no asumas versiones:
- `https://alphafold.ebi.ac.uk/files/AF-<ACC>-F1-model_v<VER>.pdb` — la
versión que existe es la `latestVersion` del modelo (p.ej. `v6`; `v4` da
404; sin User-Agent de navegador da 403 por WAF). Consulta la versión con
`/api/prediction/<ACC>` (también 403 desde el sandbox sin `-A Mozilla`).
- Accessions reales (no adivinar, confirmar con UniProt
`rest.uniprot.org/uniprotkb/search?query=gene_exact:<SYM>`): KCNT1=Q5JUK3,
KCNT2=Q6UVM3, CNNM2=Q9H8M5, EFHC1=Q5JVL4, SCNM1=Q9BWG6, GABRD=O14764,
GABRG1=Q8N1C3, GABRP=O00591.
- Sube PDB + ngl.js por FTP; el `.gitignore` raíz (`*.svg`/`*.png`) puede
ignorar assets nuevos: usa `diagrams/.gitignore` local con negaciones
(`!pdb/**.pdb`, `!vendor/**.js`, `!*.pdb`, `!ngl.js`).

## Pipeline de actualización de genes desde HPO (nuevos genes del panel)

Fuente autoritativa para añadir genes nuevos: los assets del release de
HPO en GitHub (`obophenotype/human-phenotype-ontology`). El endpoint
`/api/hp/terms/<ID>/genes` de la API de JAX devuelve 404 — no lo uses;
baja los ficheros del release:

1. Obtén el tag latest con `https://api.github.com/repos/obophenotype/human-phenotype-ontology/releases/latest` y descarga de sus assets:
   - `phenotype_to_genes.txt` (TSV: hpo_id, hpo_name, ncbi_gene_id, gene_symbol, disease_id) — anotación gen→fenotipo con enfermedad.
   - `hp.obo` — jerarquía `is_a` para calcular ancestros.
   - `genes_to_disease.txt` (TSV: ncbi_gene_id, gene_symbol, association_type, disease_id, source) — para filtrar `MENDELIAN`.
2. Genes de neurología = los anotados al **subárbol** de `HP:0000707` (Abnormality of the nervous system): calcula los **descendientes** transitivos desde `hp.obo` (no los ancestros — con ancestros solo capturas los términos genéricos de la raíz) y filtra `phenotype_to_genes.txt` por esos términos.
3. Diff contra los símbolos ya en `api_data.json` → candidatos nuevos. Cada candidato nuevo se normaliza al contrato de ficha (arrays vacíos, `treatable:{}`, `links:null`) y se asigna a un grupo; nunca pisar un símbolo ya curado. Categorización por **categoría dominante** (la que acumula más términos HP coincidentes del gen), no por el primer término que casa; excluye de los síntomas los términos genéricos ("All", "Phenotypic abnormality", etc.).
4. **Tras añadir genes, reconstruye `gene_symbols` y `gene_count` de TODOS los grupos** recorriendo `mechanism_groups` de cada gen. `api.php` sirve `/api/groups/{id}` desde `gene_symbols`: un grupo nuevo sin esa lista responde con `genes:[]` y el panel lo muestra vacío pese a tener `gene_count` correcto.
5. El script (`scripts/update_genes.py`) debe ser **idempotente y re-ejecutable**: sin genes nuevos → reconstruir gene_symbols/stats y salir SIN tocar el changelog; el changelog solo se añade dentro de `if added_genes`. Cacha las fuentes en `data/cache/` para no re-descargar el release en cada corrida.
6. Registra el update en `data/updates.json` (fecha, fuente+versión del release, símbolos añadidos, desglose `by_group`, total) para que el frontend pinte el panel de actividad y los badges NUEVO.

Frontend (validado): botón 🕒 "Actualizaciones" en el sidebar que renderiza el changelog (fetch de `${API}/data/updates.json` — fichero real, lo sirve el estático; el SPA fallback solo afecta a rutas inexistentes); badge 🆕 NUEVO en la ficha cuando `g.added === latestUpdate.date`; árbol de grupos HPO propio en el sidebar. Tema claro/oscuro: clases `body.light` que sobreescriben las variables CSS + los colores hardcoded de chips/tags/cajas, botón en el header, persistencia en `localStorage('kb-theme')`.

Verificado en el panel: ~4.216 genes anotados a neuro (subárbol HP:0000707, HPO v2026-12); el pipeline añadió 3.429 → total 4.458 genes, 64 grupos, 9 grupos HPO nuevos.

## Añadir grupos (categorías) desde una clasificación de mecanismo

Si una clasificación externa (p.ej. genes estructurales sin vía) acaba en
categorías nuevas: (1) asigna a cada gen `mechanism_groups` con los grupos de
su categoría; (2) crea los grupos nuevos en `api_data.json`
(`{id,label,description,color:null,gene_symbols,gene_count}`) y sync
`stats.by_group`/`total_genes`/`groups`; (3) añádelos a `HIERARCHY_FISIOPA`
y `groupIcon` en `index.html`. Validado: 3 grupos nuevos (trafico_vesicular 4,
adhesion_ecm 11, proteasas_enzimas 7) y 75 genes re-asignados.

## Modo estudio (flashcards + quiz) y filtros — views del frontend

El `index.html` despacha vistas con `showView(view)`; las vistas registradas
son `overview`, `updates`, `study` y `filters` (botones 🎓 Estudio y 🔎
Filtros en el sidebar). Al añadir una vista nueva hay que registrarla en
dicho dispatch y en los botones, o `showView` la deja en blanco.

- **Estudio**: flashcards (gen → revelar fenotipo/mecanismo/herencia/
  tratable/AlphaFold) y quiz (fenotipo→gen, mecanismo, herencia) con
  repetición espaciada SM-2 ligero (`STUDY_INTERVALS = [0,1,2,4,8,16,32]`
  días por caja 0-6; acierto → caja+1, fallo → caja 0). Progreso por gen en
  `localStorage('kb-study')` = `{SYM:{box,seen,correct,wrong,last}}`.
  Alcance (`studyScope`): `__all`, `__treatable` (isTreatable),
  `__curated` (links o clingen) o id de grupo (filtra por
  `mechanism_groups`). Las vistas de estudio/filtros cargan TODOS los genes
  en cliente vía `ensureGenes()` → `fetch(${API}/api/genes)` sin query.
- **Filtros**: chips en vivo sobre grupo/herencia/mecanismo/clínica +
  "solo tratables", estado en un objeto `filters`; resultados como chips
  clicables (tope 300) que llaman a `loadGene()`. **Genes similares**
  (`showSimilar(symbol)`): genes que comparten algún `mechanism_group` o
  `clinical_label`; botón 🧩 en la ficha de cada gen.
- Los genes autogenerados por el pipeline HPO no tienen `mechanism` ni
  `inheritance` curados: las preguntas de quiz sobre ellos deben caer en
  "Sin mecanismo claro"/"Desconocida" sin romperse (mapea códigos AD/AR/XL/
  de_novo a etiquetas ES con fallback).
