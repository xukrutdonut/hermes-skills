# Gráficos de vías metabólicas: sustituir KEGG por una fuente didáctica

Los ficheros `diagrams/<grupo>.svg` de `apps/knowledgebase/` **no son
diagramas de vía**: son tarjetas informativas con estilo (badge
`KEGG PATHWAY hsaXXXX`, caja de descripción, genes clave y botones). El
diagrama real aparece solo al clicar a KEGG.jp, que es denso y poco
didáctico. Si el usuario pide "mejorar los gráficos de vías", lo que hay
que sustituir es esa dependencia de KEGG por un diagrama real y didáctico.

## Fuentes evaluadas

- **Reactome — RECOMENDADA.** Exporta el SVG y el PNG *oficiales* de cada
  vía, es CC-BY-4.0, y permite resaltar genes del panel. Se puede
  **cachear localmente** en `diagrams/` (cero dependencia de terceros en
  runtime, coherente con el resto de la app estática).
- **WikiPathways — didáctica y con buena cobertura, pero no cacheable.**
  El webservice clásico está retirado; la API JSON nueva vive en
  `/json/*`, y el **SVG no es descargable por URL simple** (solo vía su
  visor JS), así que incrustarlo exigiría iframe de terceros. Úsala solo
  si aceptas esa dependencia.

## Reactome — endpoints que funcionan

- **Exportar diagrama** (método, no raster):
  `https://reactome.org/ContentService/exporter/diagram/{stId}.png`
  (mismo path con `.svg`); `?quality=N` para el PNG.
- **Resaltar genes del panel:** `?flg=<ACCESSION>` — y *ojo*: espera el
  **UniProt accession** (p.ej. `GLDC=P23381`), no el símbolo del gen. Con
  un símbolo no colorea nada.
- **Buscar la vía por texto:** el endpoint es
  `https://reactome.org/ContentService/search/query?query=<término>&species=Homo+sapiens&types=Pathway&rows=N`.
  `search`, `search/find` y `search/query/finder` devuelven 404.
- **Formato de respuesta:** NO es una lista plana. Es
  `{ "results": [ { "entries": [ { "stId", "name"(con <span class=highlighting>), "species": ["Homo sapiens"], "type": "Pathway" } ] } ] }`.
  Filtra por `"Homo sapiens" in e["species"]` y `e["type"]=="Pathway"`;
  limpia las etiquetas `<span class="highlighting">` del `name`.

## Pitfall: el mapeo grupo→vía NO es fiable por texto automático

Al buscar las 66 vías por nombre devuelve **falsos aciertos** (p.ej.
`channelopathy_glycine` aterriza en "Glycine degradation",
`autoinflammatory_cns` en "Insulin signaling"). Para cada grupo hay que
**curaduría manual** (aceptar/rechazar el `stId` propuesto antes de
usarlo) de un ojo fisiológico/neuropediátrico. No des el primer hit por
bueno.

## Patrón de integración (VALIDADO en producción, 2026-11-18)

1. **mapeo grupo→Reactome curado** en `index.html` como `REACTOME_MAP =
   { grupo: {st, name} }`, reemplaza a KEGG para los ECM metabólicos. Los
   13 SVGs oficiales se cachean en `diagrams/<grupo>.reactome.svg` (sube
   **solo el SVG**, no el PNG que son 2–3 MB). `showPathwaySVG` antepone un
   bloque Reactome (object → `<img src=….png>` de fallback) y conserva
   KEGG como fallback para grupos sin vía curada.
2. **enlace gen→vía correcto** (NO por texto): endpoint
   `/ContentService/search/query?query="<SÍMBOLO>"&species=Homo+sapiens&types=ReferenceGeneProduct`
   → `dbId` del RGP humano; luego
   `/ContentService/data/pathways/low/entity/{dbId}` devuelve las vías LOW
   (con `displayName`) donde el gen participa. Dos llamadas por gen, ~0.5–1 s
   cada una; 1029 genes ≈ 15 min (lanza en background con sleep 0.1 y
   volcado de progreso). Inyectar campo `reactome: [{stId,name}…]` en cada
   gen de `api_data.json`, y renderizar en `renderGeneCard` como chips
   `🔬 <name>` con link `https://reactome.org/PathwayBrowser/#/<stId>`.
   **Ha de ir FUERA del guard `g.links ?`** (los genes del blog sin `links`
   también llevan vía).
3. Los SVG Reactome son autocontenidos pero **con texto rasterizado** (0
   `<text>`, font 'Dialog'): NO hay símbolos de gen editables/clickeables
   (a diferencia de los SVG info-card locales del panel).
4. Verificar: server local con `data/api_data.json` real + `API` con
   prefijo `/app/knowledgebase` (replicando `.htaccess`); luego en vivo con
   cache-buster md5 `local vs remoto` por archivo y `/api/genes/{sym}`
   devolviendo el campo `reactome`.

## Endpoints confirmados (evita fallos de 404)

- búsqueda por texto: `/ContentService/search/query` (NO `search`,
  `search/find`, `search/query/finder` → 404). Respuesta `{results:[{entries:
  [{stId, name(con <span class=highlighting>), species:[…], type}] }]}`.
- nombre/spec de una vía: `/ContentService/data/query/{stId}`.
- exportar diagrama: `/ContentService/exporter/diagram/{stId}.{svg|png}`;
  `?flg=<UniProt accession>` resalta (el símbolo NO colorea).

Cobertura destacada de los 13 ECM curados: nkh→R-HSA-6783984 (Glycine
degradation), gaba_metabolism→R-HSA-888568, organic_acidemia→R-HSA-70895
(BCAA catabolism, no el 'Urea cycle' R-HSA-70635 que acierta menos),
mitochondrial→R-HSA-611105, cdg→R-HSA-446193, cofactor_nt→R-HSA-1474151.

## KEGG ELIMINADO por completo (2026-11-18, commit a023c60)

El panel ya **no usa KEGG en ningún sitio**: se borró `KEGG_MAP`, el fallback
en `showPathwaySVG`, y los 66 SVGs info-card con badge KEGG (repo y server).
Única fuente de diagramas = `REACTOME_MAP` (56 grupos → 41 stId únicos, SVG
cacheado en `diagrams/<grupo>.reactome.svg`). Criterio: **los canales
iónicos y los fenotipos sin vía metabólica real NO llevan diagrama de vía** —
se representan por su estructura 3D, no por un KEGG forzado (la entrada
`channelopathy→hsa04020 Calcium signaling` era inválida; idem potassium→
calcium, sodium→cardiomyocytes, ion_pumps→calcium). Solo se conservan vías
Reactome sinápticas reales (gaba/glicina/glutamato). `genomic_cnv` y
`repeat_expansion` no tienen vía → sin tarjeta (correcto).

Config del diagrama (showPathwaySVG): usa `<object data="...reactome.svg">`
con fallback `<img ...png>`; caption "Diagrama curado Reactome" + licencia
CC-BY-4.0; botón "Abrir en Reactome.org". No hay botón KEGG.

## Estructura 3D en TODOS los genes estructurales (NGL + AlphaFold PDB)

`PDB_FILES` (111 genes estructurales, ~59 MB) con `{acc, arch, color}` por
categoría; botón '🔬 Estructura 3D' en cada ficha → `openPdbViewer(symbol)`
carga NGL (vendor/ngl.js, lazy) con el PDB local `diagrams/pdb/<SYM>.pdb`.
Cobertura: 111/123 estructurales tienen modelo AlphaFold; los sin modelo son
proteínas muy grandes → sin botón (correcto). Solo ~12 quedan fuera (CRIPAK
no existe, +CELSR3/DCHS1/FAT4/TENM4/CMYA5/EPPK1/SELENON/LRP1B/BPTF/SACS/
VPS13A no predichos por AlphaFold).

PITFALL acceso AlphaFold por lotes: la query UniProt masiva con `OR` de mil
símbolos devuelve 0; usa batches de ≤20 `gene_exact:x`. Para la accession que
va en PDB_FILES, **no teclees de memoria**: extrae la del propio PDB
(regex `\(([OPQ][0-9][0-9A-Z]{3}[0-9])\)` en el TITLE) o usa la del batch
`estruct_acc.json` (coincide 100%). El fichero para subunidades usa entity
`AF-<acc>-<N>-F1-model_v6.pdb` (p.ej. USH2A=AF-O75445-2-F1, ASPM=AF-
Q8IZT6-2-F1, VPS13B=AF-Q7Z7G8-5-F1); desde el sandbox sin `-A Mozilla` da
403/429 por WAF — añade UA y reintento.

## Comprobar que el deploy quedó sin KEGG

`curl .../index.html?cb=X | grep -ci kegg` debe dar 0; `curl
.../diagrams/ | LIST` debe listar solo `.reactome.svg`, `.pdb`, `vendor/`.

## Estructurales (sin vía metabólica) → iconografía propia

De los 1000+ genes del panel, ~123 no tienen vía Reactome (estructurales:
canales, receptores, citoesqueleto…). Clasificación fisiopatológica curada en
`apps/knowledgebase/genes_estructurales_iconografia.json` (v2): cada gen con
`categoria_fisiopatologica` (16 alto-nivel) + `subtipo` + grupo panel +
fenotipos, para aportarles iconografía aparte (canalopatías → representación
3D del canal, etc.). No forzarles una vía metabólica de Reactome.

**Separar ruido ANTES de clasificar:** entre los "sin grupo" del Beyond the
Ion Channel hay símbolos que son **loci OMIM/abreviaturas, no genes HGNC**
(DFNB1, DFNB86, SCA6, SCA12, SPG30, MCPH3, FEB4, HPE2, EFMR, EGI, ANE1,
"AS", "ON", "RSS", STPG2, PRR19, ABCC13→pseudogén). Los 124 funcionales
reales se identifican porque NO están en ese set de loci y tienen nombre
descriptivo; los loci quedan en `ruido_loci_omim` (17). Al listar los genes
sin vía, cruza el símbolo contra la lista de loci o los phenotypes vacíos y
`símbolo==name` para detectar estos falsos.

Categorías alto-nivel (2026-11-18): Transcripción/cromatina (26),
Citoesqueleto-cilio-división (16), Proteínas sinápticas/SNARE (13),
Adhesión-ECM (12), Proteasas/enzimas (9), Tráfico vesicular (9), Vía
lisosomal-CLN-GPI (8), Reparación ADN (7), Canalopatías iónicas (5),
Señalización Ras/kinasas (4), Receptores-GPCR (4), Mitocondria (3),
Canalopatías ligando-gated (3), Mielina (2), Nucleasas (1), Repeticiones
ataxia (1).
