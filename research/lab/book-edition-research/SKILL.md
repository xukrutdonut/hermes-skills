---
name: book-edition-research
description: Find book editions on Anna's Archive, libgen, OpenLibrary.
version: 1.0.0
author: arkantu
license: CC-BY-4.0
metadata:
  hermes:
    tags: [books, editions, annas-archive, libgen, openlibrary, audit]
    related_skills: [resumable-data-downloads]
---

# Book edition research (Anna's Archive / libgen / OpenLibrary)

## When to Use

Use when given a book title (+author) to find its editions, year, file format/size, or availability — e.g. auditing a local PDF library to spot newer editions.

## Auditar una biblioteca local de PDFs

Two preconditions, check both before writing any download script:

1. **Parseable identity.** Every PDF needs `title + author + year` to compare editions. Most clinical library filenames carry only a title or a chapter number, so a filename regex finds year on a minority of files. Decide the source of truth up front and state it: (a) the user supplies metadata, (b) extract it from the PDF itself (title page / XMP) — cheap only if the PDFs are text-based, (c) infer it from a metadata catalogue — weakest, a title hit can be a different book with the same words (e.g. *Pediatric Neuroimaging* vs *Pediatric Neuroradiology*, and *Neuroimaging Clinics* issues are separate books, not editions). Never report an edition delta from a fuzzy title match alone; print the candidate editions with publisher + year next to each local file so a human can confirm before a download.
2. **Access to the catalogue.** Probe reachability first with one cheap request per host and one probe from the download host; if every mirror is unreachable from here, stop and ask for a route (proxy/VPN/browser with a live session) rather than producing a script that cannot run.

Then: batch the titles into groups, query per batch, write matches to a workspace file with the local path, candidate edition (year, publisher, ISBN if any) and a confidence flag, and only escalate to downloads after the list is reviewed or the user asked for it unattended.

## Verificación de una edición concreta

When the question is 'is this the same book, and which edition is this', use the edition record rather than the work record: the work-level entry aggregates several editions and may show only one or none. Filter the editions endpoint by publisher/year to pin the edition, then confirm by ISBN where the record carries one. Worked example: *Pediatric Neuroimaging* has a 2018 LWW edition (ISBN 9781496337207) and a 2020 Elsevier one (9781437715521); they are different books/editions and must not be collapsed. Filter fields on the search endpoint drop undocumented fields from the response — always echo the returned keys once before trusting a filtered query.

## Antipatrones de auditoría

- **No deduzcas 'edición más nueva' del año del nombre del archivo** cuando la mayoría de los ficheros no llevan año: el resultado sería una lista vacía o un falso positivo, no un hallazgo.
- **No concatenes libros parecidos** (mismo título, autor/distintos, o una revista/serie) en un mismo paquete de descarga; cada match debe identificarse por autor + año + editora.
- **No envíes a JDownloader más de lo que el usuario ha autorizado**: el envío es una descarga real y consume tráfico del hoster; confirma el lote antes de añadirlo si la auditoría es de reconocimiento.

## Ranked sources (try in this order)

### 1. Anna's Archive — `annas-archive.is` (primary)

```python
import urllib.request
hdr = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36'}

```python
import urllib.request
hdr = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36'}
u = 'https://annas-archive.is/search?q=' + quote(title) + '&sort=title%2Csize'
html = urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=20).read().decode('utf-8', 'replace')
# results (author, year, format PDF/EPUB/MOBI, size) are IN this server-rendered HTML
```

- Returns HTTP 200 and the results page is server-rendered: the record list (title, author, year, format, size) is parseable from the initial HTML — including the search term in `<title>`. Works from the homelab network with a browser UA.

### 2. OpenLibrary API (metadata/editions check)

```
https://openlibrary.org/search.json?q=<query>
```
Returns clean JSON metadata. Editions lookup returns empty for many specialist clinical titles — still useful for author/year cross-check, not a primary edition source.

### 3. libgen mirrors (`libgen.is`, `libgen.rs`)

Plain HTTP from the homelab network commonly TCP-blocks (`000`, timeout, `RemoteDisconnected`) — geoblock/network, not the query. When they time out, do not keep retrying the mirror; go straight to Anna's. No stable public REST endpoint was found on the mirrors.

## Requisito crítico: navegador de trabajo (no perfil real)

En el perfil localai, `browser.use_real_profile: true` dejaba el agente **sin ningún navegador**: browser_exec fallaba con `real_profile_unavailable` porque el perfil real `/home/arkantu/.hermes/browser-profile/chrome` lo tiene bloqueado el Chrome del usuario (SingletonLock). Sin navegador, el reto DDoS-Guard de Anna's nunca se pasa y la búsqueda se atranca.

**Fix aplicado en el perfil localai:** `hermes config set browser.use_real_profile false` + `browser.headed true`. El navegador de trabajo arranca, llega al reto DDoS-Guard y se auto-resuelve en ~15-20 s (wait_for_load + time.sleep(15)) cargando la búsqueda real.

## Dominios que funcionan

- `.gl` y `.is` (el `.is` también funciona): resuelven y sirven la búsqueda pasando DDoS-Guard con navegador de trabajo.
- `.se` **no resuelve** desde esta red; no perder tiempo con él.
- Con navegador renderizado, los registros aparecen como `<a href="/md5/...">`; en `.is` a veces 0 anchors — recargar o usar `.gl`.

## Cómo extraer el enlace de descarga de un registro

1. Ir a `https://annas-archive.gl/md5/<md5>` (wait_for_load + ~16 s). Título del `<title>` confirma el libro/edición.
2. Los enlaces de descarga reales son **Fast Partner Server**: `a[href^='/fast_download/<md5>/']`. Formato completo (absoluto): `https://annas-archive.gl/fast_download/<md5>/0/N` (N = nº de servidor 0,1,...).
3. Cuidado con falsos positivos:
   - `[Down Linked Guidances]` NO es un archivo descargable — es texto explicativo.
   - Links `#` / `/torrents` / `/torrentexternal/...` son helpers de UI o torrent, no el archivo.

## Enviar el enlace a JDownloader

```bash
~/.local/bin/jdadd "https://annas-archive.gl/fast_download/<md5>/0/0" --pkg "<Titulo Libro>"
# verificar (JD tarda ~8-10 s en analizar):
edu -h; myjdapi query_links — el recuento del add sube, luego TEMP_UNKNOWN mientras analiza.
```

Ver skill `jdownloader-ops` (sección "Enviar enlaces al LinkGrabber") para el contrato completo (links como string con newlines, venv `~/jdapi/bin/python`, reintentos ×3).

## Pitfalls

- **Anna's has NO REST API, no GraphQL, no `__NEXT_DATA__`, and no inline data scripts.** `GET /api/v1/search` → 404, `/graphql` → 404. Do NOT probe API/debug endpoints — the data is in the search HTML.
- **Results page renders client-side for some queries.** If raw-HTML parsing returns 0 result entries (`Found 0 result entries`, `'Showing 5'` absent), the records are loaded by JS. Switch to a real browser render (browser_exec with `new_tab`, `wait_for_load`, `time.sleep` ~8 s, read `document.body.innerText`) instead of re-parsing HTML patterns — that render does return the full record list.
- **A single browser_exec against these sites can take minutes** (several 8 s page sleeps per call). Do not flag a task as hung on a single slow browser call — judge a long-running agent task by its last DB write / last tool result, not by graph activity or empty assistant text between tool calls (empty assistant text is normal for a local qwen model streaming).
- **`.se` domain does not resolve** from this network; use the `.is` mirror.

## Embedding in a larger audit

When auditing a PDF library, split book titles into batches and delegate one batch per subagent (each queries the sources above for editions newer than a cutoff year), then write matches to the audit DB. Preserve delegation results to a file — compacted contexts can drop a subagent's summary and force a `session_search` re-fetch.
