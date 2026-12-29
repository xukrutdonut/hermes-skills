---
name: zotero-mcp-index-ops
description: "Operate zotero-mcp: index, search, add_item and pi."
metadata:
  hermes:
    tags: [zotero, mcp, chroma, index, bibliografia, add-item, searxng]
    related_skills: [pi-coding-agent-config, zotero-agent-flatpak-pi, zotero-graph-skill]
---

# zotero-mcp index operations

## El servidor: fork 54yyyu (no el plugin psiQAQ)

Cuándo usar esta skill: el usuario quiere que un agente Zotero busque en internet
y/o añada bibliografía (DOI, URL, ISBN, PMID, BibTeX, CSL JSON) a la biblioteca;
hay que diagnosticar la tool `zotero_add_item` / `search`, integrar este servidor
a un agente pi, o mantener/reparar el índice de búsqueda.

Servidor MCP del stack Zotero del usuario (el que usa `~/.local/bin/zotero-cli`
y el panel pi). Repo: `https://github.com/54yyyu/zotero-mcp`; fork del cookjohn
original; expone ~60 tools `zotero_*` más `search`/`fetch`. Lo que el llamado
`zotero-agent` de GitHub (psiQAQ, plugin MCP embebido :23120) NO es — este es
el servidor Python que corre en el stack host.

## CRITICAL: --force-rebuild RESETS the whole collection

`--force-rebuild` DELETES every document in the Chroma collection and then
repopulates from scratch. Killing the process mid-run leaves the index EMPTY or
PARTIAL — observed 2026-10-30: killing a force-rebuild at 12% of the embedding
phase left 546/6362 items (the reset had already run). Never kill a
force-rebuild; once started, let it finish. There is no "resume".

## Architecture (2026-10, host-based — no longer docker)

The zotero-mcp stack now runs on the host, NOT in a `zotero-mcp` container:
- CLI: `~/.local/bin/zotero-cli db update --fulltext [--force-rebuild]`
  (uv tool; the old `zotero-mcp update-db` and `docker exec zotero-mcp` are gone).
- Config: `~/.config/zotero-mcp/config.json` (embedding base_url
  `http://127.0.0.1:8012/v1`, model `qwen3-embedding-0.6b-int4-ov` on the NPU).
- Chroma: `~/.config/zotero-mcp/chroma_db/chroma.sqlite3` (resolve_chroma_dir
  defaults here; an old `~/.config/zotero-mcp/chroma/` is a stale leftover).
- OCR: `~/workspace/zotero-ocr/pdftext.py` → local `ocrmypdf`/tesseract
  (eng+spa). The Hailo-8L OCR (.80:8000) and `zotero_mcp/hailo_ocr.py` are
  RETIRED and removed — OCR runs on this host.
- Live index count: use chromadb `col.count()` (not `select count(*) from
  embeddings`, which counts tombstones and over-reports).

## Diagnose whether text was really indexed

Trust the DB, not the report count. The indexer can report "6383 items" while
none of the PDFs were actually parsed.

```bash
docker exec zotero-mcp python -c "
import chromadb, collections
c=chromadb.PersistentClient(path='/root/.config/zotero-mcp/chroma_db').get_collection('zotero_library')
d=c.get(include=['metadatas','documents'],limit=20000)
print(c.count(), collections.Counter(m.get('has_fulltext') for m in d['metadatas']))
print(collections.Counter(m.get('fulltext_source') for m in d['metadatas']))
lens=sorted(len(x or '') for x in d['documents']); print('median', lens[len(lens)//2])
"
```

- `fulltext_source='zotero-cache'` means the text came from Zotero's own
  `.zotero-ft-cache`, not from parsing PDFs. Lots of those plus a huge
  `has_fulltext='failed'` count = extraction is broken.
- A fast index run (thousands of items in minutes) is itself a red flag.
- Real PDF text gives median document length in the tens of thousands of chars.

## Root cause of silent extraction failure (Hailo OCR adapter)

`extract.py` calls `extract_pdf_with_ocr(..., reuse=...)`, but the wrapper in
`zotero_mcp/hailo_ocr.py` did not accept `reuse`. Every extraction raised
`TypeError`, was caught, and was recorded as `has_fulltext='failed'`. Nothing
appears in the logs: `worker pool died` and `Extraction worker failed` both stay 0.

Fix inside the container (site-packages is writable, container is not recreated):

```python
def extract_pdf_with_ocr(file_path, *, pages=None, max_pages=None, reuse=False):
    ...
    doc = original(file_path, pages=pages, max_pages=max_pages, reuse=reuse)
```

Reapply with `docker exec -i zotero-mcp python - <<'PY'` (the `-i` is required;
without it the heredoc is silently not applied). Keep a copy on the host:
`docker cp zotero-mcp:/usr/local/lib/python3.12/site-packages/zotero_mcp/hailo_ocr.py ~/zotero-patches/`.
The patch dies if the container is recreated from the image.

## Rebuild properly

The MCP tool `zotero_update_search_database` has no fulltext switch; use the CLI
inside the container with extraction workers (16 CPUs, 8 workers: extraction of
6383 items takes ~3 min instead of ~20):

```bash
docker exec zotero-mcp sh -c "rm -f /root/.config/zotero-mcp/update.lock"
docker exec -d zotero-mcp sh -c "ZOTERO_MCP_FORCE_UPDATE=1 zotero-mcp update-db --fulltext --force-rebuild --extraction-workers 8 > /root/.config/zotero-mcp/rebuild.out 2>&1"
tr '\r' '\n' < ~/.config/zotero-mcp/rebuild.out | grep -E 'Extracting text|%\]|completed|Duration'
```

Pitfalls:
- A stale `update.lock` (often with a bogus PID) makes the CLI print an empty
  "Database update completed / 0 items" and exit. Delete the lock first. The
  CLI does NOT clean up the lock after a CLEAN, successful run either (observed
  2026-12-08: PID of the finished run left behind) — after any `update-db` via
  systemd, `rm -f ~/.config/zotero-mcp/update.lock` before the next manual one.
- Never run two `update-db` at once (e.g. force rebuild + watcher). Neither
  detector is reliable: the FORCE path does not create the lock, and a naive
  `/proc` grep matches the `sh -c` wrapper itself.
- Embedding phase is rate limited (~950k tokens/min); big fulltext docs slow it down.
  A full rebuild of 6383 items takes ~40 min total.
- During a rebuild the collection is empty, so semantic search returns nothing.
- Items whose PDF has no text layer need the Hailo OCR service; a handful can still
  come back empty (image-only books) and stay `failed`.

## Keep the library watched

Do not rely on the package's `auto_update` config (disabled by default). Use a
user systemd timer running a small host-side script.

Design that works:
- fingerprint = mtime+size of `zotero.sqlite` **and** `zotero.sqlite-wal` (Zotero
  writes to WAL, the main file may not change) plus storage dir count and max dir mtime.
- if fingerprint unchanged: exit silently (a no-op run costs ~3 s anyway, since the
  incremental update reports "N already up to date").
- if changed: `docker exec zotero-mcp zotero-mcp update-db --fulltext --extraction-workers 8`.
- serialize with `flock` on a host lockfile and skip if an `update-db` python process
  is running in the container (match full argv: `argv[1]` endswith `/zotero-mcp` and
  `update-db` in `argv[2:]`; a substring grep matches the `sh -c` wrapper itself).
- persist the fingerprint only on success so failures retry next tick.
- `loginctl enable-linger $USER` so the timer runs without a login session.

## Audit real coverage (items vs. PDFs on disk)

`has_fulltext='failed'` mixes three very different things. Classify per *item*
against a **copy** of the live DB (`cp ~/Zotero/zotero.sqlite*` to scratch, never
query the live one) before calling it a gap:

1. `pdf_en_disco` — attachment `contentType='application/pdf'` and `path` starts
   with `storage:` and the file exists in `~/Zotero/storage/<attachmentKey>/`.
2. `pdf_link_sin_fichero` — `linkMode=3` + `path IS NULL` + no storage dir: the
   attachment record exists but the file was never downloaded. Bulk `failed`,
   nothing to extract. Check for an indexed twin (same DOI/title) before
   reporting it as missing content.
3. `adjunto_no_pdf` — html/jpeg/xhtml snapshots, also mostly file-less.
4. `sin_adjunto` — nothing to index at all.

Exclude `deletedItems` rows first: the library can look 2-3 items short of the
index purely because of trash.

Before deleting a "corrupt" PDF, prove it with poppler:
`pdfinfo f.pdf` and `pdftotext f.pdf - | wc -c`. pdf-inspector (the Rust parser
inside `extract_file`) rejects some perfectly valid PDFs — 3 of 15 "corrupt"
files yielded 41k-100k chars with `pdftotext`. Genuinely broken ones show
`pdfinfo` failing with 0 pages, sizes that are exact multiples of 4KB
(147456/229376/786432 = truncated downloads), or `file` reporting `data` instead
of `PDF document`. Root fix for the false positives is a `pdftotext`/pypdf
fallback in `extract_file`, not deletion.

## SIGSEGV on every Chroma client = corrupt HNSW segment, not concurrency

`db-status`, `db-inspect --stats` and any fresh `chromadb` client exit **139**
with empty output. Before blaming a concurrent `update-db`, check the segment:

```
du -sh ~/.config/zotero-mcp/chroma_db/*/        # segment dirs, one per collection
ls -l  ~/.config/zotero-mcp/chroma_db/<seg>/    # data_level0.bin 19MB for 6k docs
```

A healthy 6.4k-doc library is `data_level0.bin` ~20MB, `link_lists.bin` <100KB.
Seen 2026-10-25: `link_lists.bin` **1.3TB apparent / 791GB allocated, growing
~1GB/s** during a long incremental `update-db` (8 extraction workers) — the disk
went 45%→89% in minutes and every client segfaulted. `du --apparent-size` vs
`du` tells you how much is really allocated.

Recovery: `docker stop zotero-mcp zotero-mcp-sse` (stops the growth), back up
`chroma.sqlite3` + the good segment dir, `rm -rf` the bloated segment, restart,
then `update-db --force-rebuild --extraction-workers 8` (~25 min for 6.4k docs,
it re-embeds everything: vectors live only in the HNSW segment, not in sqlite —
a recreated empty segment silently degrades search to the items it happens to
hold, so always verify `data_level0.bin` size afterwards). Search quality check:
`query(query_texts=['Rett syndrome atypical variants'])` should return Rett
papers at distance <0.75.

Mitigation against recurrence: never let two indexers overlap. Stop
`zotero-watch.timer` before any manual `update-db`/audit, restart it after.

## CLI exits 139 without saying why

It also exits 139 (SIGSEGV) after printing the "readable by other users" notice
unless you run `chmod 700 /root/.config/zotero-mcp`. Compute stats from your own
`collection.get()` dump instead of trusting the CLI.

## Búsqueda semántica y bibliografía (qué herramientas y flujo)

El mismo servidor `zotero-mcp` (SSE `http://127.0.0.1:8766/sse`, uv tool `zotero-mcp-server`, config en `~/.hermes/config.yaml` → `mcp_servers.zotero.url`) expone ~43 tools `mcp_zotero_*` para buscar y citar.

**Reconexión / registro si se pierde**: verificar `grep '8766' /proc/*/cmdline`; `hermes mcp list` debe mostrar `zotero ✓`; si no está, `hermes config set mcp_servers.zotero.url 'http://127.0.0.1:8766/sse'` (`hermes mcp add` usa un prompter que ignora stdin — usar `config set`). La herramienta aparece en una sesión hermes fresca; en una ya abierta solo tras reiniciar.

Flujo:
1. **Descubrimiento por tema** → `zotero_semantic_search(query=...)` (parámetro `limit`, no `max_results`): devuelve título, tipo, autores, fecha, **Relevance** (0-1), **Location** (página/`passage i/n`) y **Matched Passage** (ventana citable del PDF que solapa la query). Devuelve el **Item Key de Zotero** (`R8TXK9PL`), NO la citation key de BetterBibTeX. Preferir el `matched_passage` antes que truncar el abstract a ciegas.
2. **Citar** → `zotero_export_bibliography` (estilo CSL) para pasar de Item Key → cita formateada. Las citation keys de BBT no las emite la búsqueda semántica: resuélvelas con `zotero_search_by_citation_key(citekey=...)` (reverse) o el client BBT — **nunca inventes `autorAño` a partir del Item Key**.

Cierre de bibliografía: `zotero_get_item_metadata`, `zotero_search_by_citation_key`, `zotero_advanced_search`, `zotero_search_collections`, `zotero_get_pdf_outline` + `zotero_read_pdf_pages`, `zotero_synthesize_annotations`, `zotero_get_search_database_status` (estado del índice; `zotero_update_search_database` es incremental y barato, `force_rebuild=True` re-embebe todo, lento), `zotero_get_recent`, `zotero_get_tags`.

## Añadir items y archivar en colección

`zotero_add_item` añade items desde `source` (auto-detecta): DOI, URL, ISBN, PMID, BibTeX, CSL JSON, o ruta absoluta a PDF local. Acepta lote por comas/nueva línea.

Parámetros:

- `source_type`: `auto` (default) | `doi` | `url` | `isbn` | `pmid` | `bibtex` | `csl_json` | `file`.
- `if_exists`: `file` (default; reutiliza item con el mismo DOI/arXiv/ISBN/URL y añade colecciones/tags que falten) | `duplicate` (crea siempre) | `skip`.
- `attach_mode`: `auto` (adjunta PDF open-access) | `linked_url` | `none` | `required` (falla si no encuentra PDF).
- `collections`: claves, nombres o rutas `Parent/Child`; con `create_missing_collections=True` crea las que falten.
- `fetch_pdf=true` además corre el "Find Available PDF" de Zotero.

**Regla de primer orden para el AGENTE:** añadir SIEMPRE por DOI, PMID, arXiv o ISBN — nunca por URL genérica de revista/PubMed. El servidor convierte una URL que no sea doi.org/arxiv.org en un item "webpage" con la URL como título y sin metadata (log: *"Only the URL could be recorded: the page carries no citation metadata"*), que el usuario ve como un error. El SYSTEM.md del perfil debe enseñar: si solo hay URL, primero extrae el DOI de la página (fetch_content / web_search / zotero_find_doi) o pide el DOI al usuario, DESPUÉS añade por ese DOI; una URL de PubMed se usa como PMID (source_type=pmid, source=<numero>); y confirmar que el item creado tiene TÍTULO real y tipo journalArticle, no "webpage item". Preferir DOI: el metadato ISBN es ruidoso (verificarlo).

Pitfalls:

- **Verifica que la DOI resuelva al artículo esperado antes de darlo por bueno**: en series numeradas (Parte 1/2/3…, consensos multi-artículo) una "DOI hermanada" adyacente puede apuntar a un artículo distinto del que pretendes y `zotero_add_item` la añade tal cual. Obtén la DOI canónica de un PMID vía NCBI `esummary` (`https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id=<PMID>&retmode=json` → `articleids[]` donde `idtype=='doi'`) en lugar de deducirla del patrón de la serie, y compara el título devuelto con el buscado antes de conservarla.
- **Idempotencia**: `if_exists='file'` deduplica por DOI/URL — si el item ya está, devuelve `Already in library` con su Item Key y las colecciones que ya ocupa; úsalo para no crear duplicados y para comprobar que un item ya existe.
- **`zotero_delete_item` mueve a papelera** (recuperable); no borra en firme. Para limpiar un item mal añadido, es el mecanismo.

## Búsqueda web y sourcing

- `search` (connector ChatGPT): búsqueda **semántica** sobre la biblioteca activa; cae a keyword si el índice semántico no existe/no encuentra.
- `fetch`: trae contenido (para coger el texto de una URL y luego añadirlo).
- Herramientas remotas de sourcing: `zotero_find_related_papers`, `zotero_expand_from_paper`, `zotero_find_contradicting_evidence` (OpenAlex/scite), `scite_*`.
- La búsqueda web propiamente dicha (SearXNG/DuckDuckGo) no la hace el servidor por sí solo: hay que darle un conector web en el cliente (pi `pi-web-access` con `web_search` keyless DuckDuckGo, o web-search.json con `searxngBaseUrl` apuntando a un SearXNG raw `/search?format=json`).
- **SearXNG**: devuelve resultados irrelevantes o vacíos según qué engines estén en la categoría `general`. pi-web-access solo manda `q` y `format=json` (sin categoría), y por defecto SearXNG consulta SOLO `general`. Para bibliografía añade **crossref + openalex** (APIs académicas, responden bien) y asígnale `categories: [general, science]` en settings.yml; si no, una query general sale por bing (diccionarios, turismo) o vacía. No uses google_scholar: cae bajo el mismo bloqueo de tráfico que Google.
- Lectura correcta de un "bucle de web_search" del agente: si TODAS las queries devuelven 0 resultados, es que el backend está sordo (engines muertos), no que el LLM esté mal — arreglar engines antes de tocar el prompt del modelo.
- Otras tools relevantes: `zotero_batch_update`, `zotero_copy_items_between_libraries`, `zotero_manage_collection`, `zotero_manage_note`, `zotero_write_capabilities` (informa qué se puede escribir), `zotero_list_libraries`.

## Integrar el servidor en un agente pi

El panel pi del widget (perfil `zotero`, `~/.pi/zotero`) solo expone la tool
`zotero` (lectura + edición de colecciones/notas). Para BUSCAR EN INTERNET y
AÑADIR bibliografía hay que integrarle este servidor MCP, no cambiar de repo:

- No confundir `zotero_add_item` del servidor con `collection_add` del panel pi: el primero AÑADE bibliografía nueva a la biblioteca; el segundo solo mete items YA existentes en una colección.
- `zotero-cli` (`~/.local/bin`, uv tool) ya expone `zotero-cli add` con subcomandos doi/url/file/isbn/pmid/bibtex/csl-json — es la vía sin MCP.
- Registrar el servidor en `<agentdir>/mcp.json` (streamable HTTP o stdio; pi rechaza `sse`). MCP en pi ≈ +1.9k tokens; exponer solo las tools directas que se necesiten con `toolExposure`. Cada perfil pi tiene su propio `mcp.json`: un servidor en `~/.pi/agent` no existe en `~/.pi/zotero`.
- **`-builtin:mcp` en `extensions` oculta las tools MCP direct**: con el builtin MCP deshabilitado, pi registra los tools del servidor solo para codemode y el modelo no los ve (`pi mcp list` sigue diciendo connected, pero `toolsAdded` no los incluye). Para exponerlos, el perfil NO debe deshabilitar `-builtin:mcp`.
- **El paquete pi-web-access se declara `npm:pi-web-access` (con prefijo `npm:`)**, no `pi-web-access`; sin el prefijo pi no lo carga y `web_search` no aparece.
- **`defaultTools` es una allowlist por nombre de tool**: las MCP tools se nombran `mcp__<server>__<tool>` (p.ej. `mcp__zotero_mcp__zotero_add_item`), y un wildcard `mcp__zotero_mcp__*` las expone todas a la vez. `defaultTools=[]` no expone nada más que las definidas; para que las MCP aparezcan hay que listarlas (o usar `*`). Verificado end-to-end: 15 tools MCP del servidor streamable-http :8767 quedan visibles junto a `web_search`/`source_check`/`fetch_content`/`get_search_content`.
- Si el widget dice "no hay agente" o el selector no ve el modelo, el panel pi (no este servidor) es el culpable; para el panel/flatpak ver `zotero-agent-flatpak-pi`.
- **Un error de conexión del panel no es necesariamente zotero-mcp**: el perfil pi `zotero` usa como LLM a ninfer `:8090` (provider `ninfer`, `apiKey: ***`, baseUrl `http://127.0.0.1:8090/v1` en `~/.pi/zotero/models.json` + `settings.json`). Un `401 invalid_api_key` en el log de sesión del perfil = el backend LLM rechazó la clave, no el servidor MCP (:8766/:8767): aplicar el triage de 401 de `ninfer-inference-ops` antes de tocar `mcp.json`.

## Perfil Hermes dedicado `zotero`

El agente Zotero principal es un perfil Hermes aislado (creado 2026-12-22 con
`hermes profile create zotero --clone-from default`; wrapper `~/.local/bin/zotero`):

- Sólo MCP `zotero` (:8766); skills sólo `zotero-mcp-index-ops`,
  `zotero-graph-skill`, `zotero-inline-citations`, `zotero-agent-flatpak-pi`;
  plugins `holographic`, `model-providers`, `web`; toolsets web/terminal/file/
  code_execution/skills/todo/memory/session_search/clarify.
- Modelo `qwen4-35b-a3b` en ninfer :8090. Uso: `hermes -p zotero -z "..."`
  (o `zotero -z`). SOUL.md impone: añadir sólo por DOI/PMID/arXiv/ISBN,
  item_key/citekey nunca inventados, datos clínicos sólo en modelos locales,
  borrados/fusiones con confirmación.

### Plugin llm-for-zotero (chat IA dentro del lector)

Instalado `llm-for-zotero` 3.9.24 (repo yilewang) como
`extensions/zotero-llm@github.com.yilewang.xpi`, configurado contra ninfer
(`extensions.zotero.llmforzotero.*`: `apiBase=http://127.0.0.1:8090/v1`,
`apiKey=ninfer`, `model=qwen4-35b-a3b`, `modelProviderGroups` con
`providerProtocol=openai_chat_compat` y entryId `model-ninfer-qwen4`).
`enableSemanticSearch=false` (el índice lo lleva zotero-mcp), `mineruEnabled=false`,
`tavilyApiKey` vacío.

Pitfall de instalación en Zotero 10: copiar el .xpi a `extensions/<addon-id>.xpi`
con Zotero cerrado NO basta — no lo escanea. Hay que insertar además la entrada
del addon en `extensions.json` (copiar la estructura de otro addon `app-profile`,
cambiar id/version/path/rootURI/defaultLocale/icons/targetApplications), retirar
`addonStartup.json.lz4` y arrancar. Verificar `active: true` en `extensions.json`.
Ojo: nunca `pkill -f 'zotero-app/zotero-bin'` desde un comando que contenga ese
texto (se mata a sí mismo); usar `pgrep -x zotero-bin | xargs -r kill -TERM`.

### Menú de modelos de Zotero Agent / pi-zotero: no basta editar `models.json`

El panel-chat de Zotero (plugin `chat@zotero-mcp`, backend `pi`) hereda
`PI_CODING_AGENT_DIR=~/.pi/zotero` del proceso de Zotero, así que su menú es
la lista de `pi --list-models` de ese perfil. Dejar sólo ninfer en
`~/.pi/zotero/models.json` NO elimina los demás modelos del menú: pi sigue
exponiendo los proveedores presentes en `~/.pi/zotero/auth.json` (p.ej.
OpenRouter → cientos de modelos) y en el catálogo cacheado
`~/.pi/zotero/models-store.json`. Para ofrecer sólo un modelo local:

1. `models.json` → único provider (`ninfer` → `http://127.0.0.1:8090/v1`,
   `qwen4-35b-a3b`).
2. Dejar `auth.json` en `{}` y `models-store.json` en `{}` (con backup).
3. Verificar: `PI_CODING_AGENT_DIR=~/.pi/zotero pi --list-models` debe mostrar
   sólo esa fila (no fiarse de la GUI; el panel puede cachear hasta reabrirse
   o reiniciar Zotero).

## MarkDB-Connect + Obsidian

Notas `.md` enlazadas a Zotero por `zotero_key` (plugin `daeda@mit.edu`, tag
`ObsCite`), prefs `extensions.zotero.mdbc.*` y bóveda Obsidian dedicada (no
abrir `~/workspace`/`~/produccion` como bóveda). Receta completa y pitfalls en
`references/markdb-obsidian.md`.

## Desambiguar colecciones homónimas

`zotero_search_collections` devuelve el **nombre** del padre, no su key, y varias colecciones pueden compartir nombre bajo padres distintos (p. ej. dos `Desmielinizantes`, dos `Neuroinmunologia`). Para saber cuál es la carpeta correcta, lista el contenido de cada candidata con `zotero_get_collection_items(collection_key=...)` y elige la que contenga items del dominio esperado; una vacía o de otra especialidad indica que no es la tuya. Archiva pasando la key exacta de 8 caracteres a `collections=[...]`.

En la biblioteca de este usuario la ruta pediátrica es `Neuropediatria › Neuroinmunologia › Desmielinizantes`; la colección `Artículos propios` es SOLO para sus publicaciones, no para bibliografía de trabajo. No archivar por defecto guías/oetes de adultos en la ruta pediátrica.

Transporte: el SSE legacy responde `event: endpoint` → `/messages/?session_id=...`; un POST simple devuelve `Accepted` y la respuesta llega por el stream. Zotero desktop API local en `:23119` para el client BBT.

Gotcha: `update-db` reports items as "N item(s) skipped (PDF extraction
previously failed)" and will not retry them; only `--force-rebuild` does. Items
with no attachment path can never be indexed and should be counted separately
(`sin_adjunto`) before claiming a coverage gap.
