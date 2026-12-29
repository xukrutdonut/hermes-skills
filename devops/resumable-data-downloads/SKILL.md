---
name: resumable-data-downloads
description: "Use when downloading large datasets; resume and verify."
version: 0.2.0
author: Hermes Agent
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [downloads, datasets, aria2, recovery]
    related_skills: []
---

# Resumable Dataset Downloads

Use this workflow for large public files or database snapshots downloaded to local disks, NAS mounts, or remote hosts. Preserve partial data when possible, run only one downloader per target set, and report progress only from observable transfer state.

## When to Use

- Starting, checking, or resuming a large multi-file download.
- Diagnosing an interrupted data/database download or a downloader script that skips existing files.
- Verifying that a dataset is complete before a consuming service loads it.

Don't use for model-hub workflows governed by a model-specific skill or for backup/synchronization tasks governed by a backup skill.

## Procedure

1. Identify the authoritative downloader, destination, source manifest, and consuming application. Read the script/config and its log before changing anything; determine which host owns the process and data path. Completion criterion: source, destination, expected objects, and status/log locations are known.
2. Check destination mount and free space (`findmnt -T <destination>`, `df -h <destination>` on Linux); inspect expected files, control files, sizes, timestamps, and source checksums/lengths where available. A directory's aggregate size alone cannot establish completeness. Completion criterion: destination is writable, has adequate headroom, and partial versus complete files are identified.
3. Check both managed background jobs and host processes before starting work (`process_manage` where available; `pgrep -af aria2c`, or the relevant downloader on the owning host). Match command arguments to the destination and input manifest. If a process is already transferring the same objects, monitor it rather than starting another. Never run overlapping downloaders against the same output files; concurrent writers can corrupt or lock partials.
4. Inspect the script's skip condition. Do not treat file existence as proof of completion: a partial file can remain after interruption. For aria2, a sibling `.aria2` control file is evidence of resumable state; preserve it and resume to the same output path with continuation enabled. Prefer validating size/checksum against the source manifest before declaring any existing file complete. If correcting a script, skip only verified-complete files, then run that script's syntax check and test both complete-file and partial-file behavior.
5. If no matching downloader is active, resume through the canonical script when it supports continuation. When the partials are plain `.part` files with no control file (see 'Resuming after a crash, reboot or kernel panic'), skip aria2 and use that curl procedure instead. Otherwise, construct one aria2 input manifest with the exact source URL, destination directory, and output filename for each incomplete object, then run one `aria2c` with `--continue=true` and `--auto-file-renaming=false`. Compare the manifest entries against the discovered partial objects before launch; do not remove `.aria2` control files or locks while a downloader may be using them. Completion criterion: one process is running with the intended destination and inputs.
6. Verify actual movement after launch: inspect the downloader log/status, confirm the process remains alive, and compare transfer counters or file timestamps/actual bytes at two separated checks. Do not infer a percentage from directory size or allocated file length: preallocation can make incomplete files appear full-sized. Calculate percent only when the expected total is known from a trustworthy manifest or server metadata.
7. Declare completion only when the downloader exits successfully, every expected object passes its length/checksum check (sha256 against the LIVE source manifest — never rely on size, allocation, or a cached hash for a repo that may have re-uploaded), and no unfinished aria2 control files remain. On scripted batch downloaders, read the run's final summary and warning lines from the log (ok/skip/fail counters, lists of unfetchable items) rather than trusting the exit code: an exit 0 with a large 'no URL after retries' list is an incomplete transfer, and the pending set is whatever the script could not fetch, not what the process reports. Then run the dataset's application-level validation or load/read check when available. Report current state, evidence, and any remaining uncertainty; never call a transfer complete based only on a UI response or log file existing.

## Mirrors behind a human-verification wall

Some mirrors (academic/gov data mirrors, Anubis-style challenge pages) answer an
unauthenticated request with an HTML challenge instead of bytes. Recursive
`wget -r`/`rsync` against them is the wrong tool: it descends into the challenge
page, follows links that were never file listings, and re-triggers the gate.
Do this instead:

1. Get the file inventory from the dataset's **own index** (manifest, sqlite
   `seqinfo`-style table, published checksums), not by crawling HTML listings —
   the crawl is what trips the gate and its links are unreliable anyway.
2. Keep the browser's cookie header in a file (one line, exactly as devtools
   shows it) and pass it whole: `curl ... -H "$(cat /tmp/site.cookie)"`. Do NOT
   strip the `Cookie:` prefix — `-H` needs a full header line, and a stripped
   value produces a malformed-header request that looks like an auth failure.
3. Probe each remote size with a range request, not HEAD:
   `curl -sf -r 0-0 -D - -o /dev/null "$URL"` then parse
   `Content-Range: bytes 0-0/<TOTAL>`. HEAD is often not supported/cached on
   these mirrors and returns no length, which silently zeroes every
   pending-bytes/ETA computation. A `206` here is also your proof that the file
   resumes.
4. Fetch per file with `curl -C - --fail` and compare the finished size against
   the probed total; keep 3-4 workers, log one line per file (`OK`/`FAIL` +
   bytes) and retry FAIL in a later pass. A single-file worker loop gives
   resumable, verifiable progress where a tree mirror gives neither.
5. Report progress from probed totals versus `os.path.getsize` per file at two
   separated samples, never from aggregate directory size.

## Resuming after a crash, reboot or kernel panic

Plain-`curl` transfers (`.part` files, hub CLIs with their own naming such as
`~/.runai/models/<name>.gguf.part`) leave no aria2 control file and no
`*.incomplete` in a HF cache: the only resume state is the byte count already on
disk, which `-C -` continues from. Recover in this order.

1. Find the interrupted set **by time, not by scanning the tree**:
   `journalctl --list-boots --no-pager | tail -5` gives the previous boot's end,
   then `find <dirs> -name '*.part' -printf '%s %p\n' -newermt '<that time>'`.
   A `.part` whose mtime equals the crash minute is exactly the killed transfer.
2. Get authoritative totals per repo:
   `https://huggingface.co/api/models/<org>/<repo>?blobs=true` →
   `siblings[].size` keyed by `rfilename`. Catalog metadata (`diskNeededGB`,
   quant labels) is a rounded guess and is never the completion criterion.
3. Resume to the same path inside a bounded retry loop, and promote the file
   only on an exact size match:
   `curl -L -C - --retry 5 --retry-all-errors --connect-timeout 30
   --speed-limit 8192 --speed-time 120 -o "$part" "$url"`, then
   `stat -c%s`; equal to expected → `mv "$part" "$final"`, else sleep and
   repeat. `-C -` against an already-complete file answers `416` and exits
   non-zero, so compare sizes before reading the exit code as a failure.
4. Keep the `.part` name the owning tool expects (runai, hf, LM Studio import
   naming) so its own lookup still finds the model afterwards. Before declaring
   a GGUF done, prove it parses: `head -c4` must be `GGUF` — in a SHARDED
   GGUF every shard file carries its own `GGUF` magic, so check each shard,
   not just the first — then unpack `<IQQ` right after the magic = version,
   tensor count, KV count.
5. Re-measure bytes at two samples ≥60 s apart and compare the delta with the
   rate you measured; only then state an ETA. Parallel streams share one route
   cap, so three workers at ~4 MB/s each is the same ~10 MB/s total — never add
   workers to "speed up" a resumed set.
6. `scripts/resume-part.sh` implements steps 3-4 for one file (chain the mmproj
   after the main weight in the same subshell); it exits 0 only on a size match.

## Pitfalls

- **Un release de GitHub partido en varias partes `.001`/`.002` (multi-part tarball) NO es un split GNU: `tar -xzf` sobre una parte sola falla (`unexpected end of file`) y el `-tzf` de una parte da error inmediato.** Concatenar primero: `cat a.tar.gz.001 a.tar.gz.002 > a.tar.gz` y solo entonces `tar -tzf`/`-xzf`. Verificar siempre con `tar -tzf` (que lista el contenido completo) antes de declarar la descarga buena — los tamaños por separado no prueban integridad del conjunto.

- **El formato del manifest `-i` de aria2 es crítico: cada directiva `out=` debe ir INDENTADA (2 espacios) en la línea que sigue a su URL.** Una directiva `out=` al inicio de línea se parsea como OTRA URL → aria2 falla al instante con `URI no reconocida o protocolo no soportado: out=<nombre>` para cada entrada (exit 1 sin bajar nada). Y las URLs desnudas (sin directiva) sí descargan pero el fichero queda con el nombre hash del CDN, no el del modelo. Formato correcto: línea con la URL, línea siguiente con dos espacios + `out=<nombre>`, línea en blanco entre entradas. El sintoma "aria2 exit 1 con todas las entradas ERR n/a" es este, no un problema de red.
- **`aria2c -c` sobre un fichero cuya descarga ANTERIOR murió NO cura la corrupción: el bitfield `.aria2` marca como hechos los rangos que la run vieja escribió (aunque sean agujeros esparsos de ceros), y una reanudación respeta esa marca y solo rellena los rangos aún sin bajar.** Resultado: archivo con el tamaño EXACTO esperado Y con bloques totalmente asignados (`du -B1` == tamaño aparente, así que no hay huecos que detectar) pero el contenido sigue siendo basura (muestreo de bloques → la mayoría de offsets dan el md5 de 4096 ceros `620f0b67a91f7f74151bc5be745b7110`). La ÚNICA prueba es el sha256 contra el manifest VIVO: si una descarga interrumpida murió sobre un fichero, bórralo junto a su `.aria2` y re-descarga FRESCO sin `-c`; el `-c` nunca reconstruye rangos que ya creía terminados. Al validar un GGUF partido, verifica cada shard contra su sha256, no solo el tamaño ni el % que reporta el descargador.
- **`du`/bloques asignados == tamaño aparente NO prueba integridad de contenido**: un archivo puede estar 100% asignado y totalmente lleno de ceros. El único cierre fiable es sha256 contra la fuente; el tamaño y la asignación de bloques solo descartan huecos esparsos, no corrupción de contenido.
- **El header `ETag` que devuelve `curl -sIL <hf /resolve/main/...>` ES el sha256 LFS del archivo** (64 hex) — la forma barata de obtener el hash esperado sin tocar la API: `curl -sIL "$URL" | grep -i '^etag:'` (sigue el 302 con `-L` y coge el ETag del CDN). Útil justo antes de lanzar una descarga que quieras verificar con `--checksum=sha-256=...`.
- **NUNCA mezclar aria2 y curl -C - en la MISMA descarga**: reanudan desde offsets distintos (aria2 usa su .aria2 control, curl el tamaño actual) y el resultado puede quedar con tamaño exacto correcto pero contenido corrupto (huecos/rangos mal). El sha256 no cuadra aunque el byte-count sí. Usar UNA herramienta de principio a fin; para HF, `hf download` (con hf_transfer) hace multiparte + verifica sha256 automáticamente — es la opción segura.
- **NO usar aria2c ni curl contra el CDN xet de HF**: incluso una descarga limpia de aria2 -x16 (fresca, sin mezclar herramientas) puede producir archivo con TAMAÑO correcto pero sha256 mal — los rangos HTTP arbitrarios no se reensamblan a los bloques xet. Solo el cliente oficial `hf download` (+hf_transfer) reconstruye el contenido xet correctamente y verifica sha256 al final. SIEMPRE verificar sha256 contra el `lfs.oid` de la API tras cualquier descarga.



- Recursive mirroring (`wget -r`, `rsync -a`) is not a substitute for a per-file
  resumable fetch against a gated mirror; see the section above.
- - Two `aria2c` on the SAME output file (a batch script launched twice, or a manual resume while the script runs) race the shared `.aria2` bitfield: the transfer freezes (0 bytes over a 15 s sample) and the control file stays open even when the data file already holds the exact remote size. Check `pgrep -af aria2c` and match arguments to destination+outputs BEFORE launching — a second launch of the same script is the usual cause. Repair a raced file: kill every instance (explicit PIDs), then relaunch ONE `aria2c -c` on the same path; it re-downloads only the pieces the bitfield does not mark (data file size static while the `.aria2` grows = reconciliation, not a stall) and closes cleanly when the control file disappears.
- `.aria2` files are resume metadata, not disposable clutter. Deleting them can discard recovery state; stale locks may be cleared only after proving no downloader owns them.
- A partial with no control file is still valid recovery state after a crash: resume it with `-C -` rather than deleting it because the writer died. `-C -` continues from the current EOF, so untouched bytes are never re-fetched.
- Scripts created by `write_file` (or any editor) land without the execute bit: running one from a background launch dies in milliseconds with `Permiso denegado`, and a chained `chmod` in the same rejected command never ran. Run `chmod +x` in its own call first, then launch, then poll the job once — an instant exit otherwise looks like a silent no-op.
- Do not attempt to daemonize inside the command (`setsid`, `nohup`, `disown`, a detached subshell): the terminal tool rejects such commands outright, which also kills anything chained after them. Launch with `background=true` plus `persist_on_release`, and start a separate small watcher with `notify=true` if you need a completion ping for a run you launched silently.
- A script that skips every existing path can silently omit interrupted files. Fix the completion predicate instead of downloading the entire dataset again.
- `du`, apparent file size, and free-space changes are not reliable progress measures when the downloader preallocates files; use transfer counters or repeated verified byte/timestamp checks.
- If the source provides no total size or manifest, state that a percentage cannot be calculated rather than estimating one.
- Cloud API sources (OneDrive/Graph, Drive, Dropbox): choose concurrency by measuring aggregate MB/s and 429 rate at several worker counts, never by "more is faster" — past the limit per-stream speed collapses and a sustained burst earns a penalty that outlives it. See `references/cloud-api-throttling.md`.
- Items missing a download URL because a batch call was throttled must be retried and logged, never filtered out of the work list; skipping them silently leaves files that no later resume will ever fetch.
- When a large set of items exhausts every in-run URL retry, count how many genuinely persist across whole runs (batch URL lookups, file existence, checksums) before concluding the run failed: a scripted batch downloader may report 'no URL' for items whose URL request merely landed inside one throttled batch. Rerun the same idempotent script on the same mirror to reclaim them; only treat as permanently unfetchable the set that reappears after a clean full pass.
- Write the downloader's unfetchable-item list (per-item reason) to a file every run, and diff runs against it; a fix that no longer moves the file between passes is not working.
- Resolve/refresh download URLs only for files that are still incomplete — checking remote URLs for already-downloaded files is the main cause of API throttling.
- Measure a host's throughput with a range request on a real payload (`curl -L -r 0-40000000 <file-url>`), never with a tiny API/JSON response: a 200-byte reply times latency, not bandwidth, and makes a fast CDN look dead. Measure each host separately — one host can be throttled to 1.5 MB/s while another gives 10 MB/s over the same line. **Incluye `-L`:** contra HF `/resolve/main` un `curl -r` sin `-L` devuelve el cuerpo del redirect 302 (~1 KB, leído como ~4 MB/s = latencia, no ancho) y hace parecer muerto un CDN sano. `hf download` tira por un pool de sockets de baja concurrencia (~2 MB/s aquí), así que para un bulk de cientos de GB decide la tool/concurrencia sobre el número medido, no sobre el nombre del repo — y verifica sha256 cuando el origen es el CDN xet (ver el pitfall sobre xet/aria2: no uses aria2 a ciegas contra él).
- HF `resolve/main` answers HEAD with a 302 whose `Content-Length` is the redirect HTML body (~1.2 KB), never the file size; the real size is the `x-linked-size` header on that 302. Extract it with `grep -i '^x-linked-size:'` — a bare `grep -i 'x-linked-size'` also matches the `access-control-expose-headers` line that merely lists the name, and `awk '{print $2}'` then returns the header list instead of the number, silently breaking size comparisons.
- HF Xet progress is BURSTY: `.cache/huggingface/download/*.incomplete` can hold an
  identical size for minutes and then jump hundreds of MB in one pass. A short
  `stat` delta, or an unexplained stream of interface RX bytes, is not evidence of
  a stall: cross-check with `rx_bytes` on the egress interface and a window of
  minutes, and never kill healthy streams on the strength of a one-minute
  measurement. The route to HF is capped independently of the LAN (measure it), so
  adding parallel repos does not add throughput — they just share the same cap.
- HF Xet CAS can abort a large file **near completion** with HTTP 403 (aria2 exit 22,
  `estado=403`) from `us.aws.cdn.hf.co/xet-bridge-*`, leaving a file whose SIZE equals the expected
total but whose sha256 is WRONG (corrupt tail) with a leftover `.aria2` control file. The 403 is
HF rate-limiting the burst of concurrent connections, and it is how a nearly-done file silently
becomes corrupt garbage. Never trust size-equality on a big .ninfer: a pending `.aria2` (or a
sha mismatch) means incomplete — resume the SAME path with
`aria2c -c ... --checksum=sha-256=<expected-lfs-sha>` so aria2 re-fetches the corrupt pieces and
verifies; that repaired the file where a plain `-c` had just handed back the bad tail.
- **`--checksum` can fail (aria2 exit 32) on a GOOD file when your expected sha is stale** — a HF
  repo re-uploads an artifact (new revision) so a sha cached from an earlier `?blobs=true`/API call
  is obsolete. The tell: the downloaded size DIFFERS from the cached expected size (aria2 wrote the
  newer revision, often larger). Before deleting on a checksum mismatch, re-fetch the repo's CURRENT
  `SHA256SUMS` (and the `blobs=true` size/sha) and compare against the on-disk file; if they match,
  the file is valid and the cached `--checksum` target was simply stale. Only a mismatch against the
  LIVE manifest is real corruption.
- More than a few concurrent `aria2c` (each `-x8`/`-s8`) saturates the shared HF cap and **starves the
tail of every near-complete file** (it grinds at 99% while the big ones hoard bandwidth) and is exactly the
pressure that triggers the xet 403 above. For a batch, run them sequentially or cap total connections low
enough that each file finishes its last ~2 GB; connect-count is the knob, not per-stream speed.
- `hf download` con `HF_HUB_ENABLE_HF_TRANSFER=1` exige el paquete `hf_transfer` en el MISMO python que ejecuta el shim `hf` (`#!/usr/bin/python3`); si `pip install hf_transfer` a secas fue a otro python (PEP 668, venv distinto), el download no baja nada y lanza `ValueError: Fast download using 'hf_transfer' is enabled ... package is not available`. Instálalo en el python real del shim (`pip install --break-system-packages hf_transfer` cuando el sistema es externally-managed) y reintroduce la variable, no des el descargue por muerto.
- `hf download` can sit at 0 bytes forever on repos served by the Xet backend while the plain-HTTP path is fast: set `HF_HUB_DISABLE_XET=1` and rerun. A killed `hf download` resumes from `.cache/huggingface/download/<dir>/*.incomplete`; delete the leftover `*.lock` files first, and move the whole `--local-dir` (cache included) when the destination has to change mid-download.
- `pkill -f <pattern>` also matches the shell running the command when the pattern appears in its own command line, so the kill lands on your own process and the downloader keeps running (or your ssh session dies mid-restart). Use `pgrep -af` to get the PID and kill that, or a pattern the wrapper cannot contain. Si el downloader es un job `terminal(background=true)` trackeado, márcalo con `process_manage(action='kill', session_id=<id>)` en vez de un `kill`/`pkill` de shell: un patrón amplio sigtermiza tu propia sesión (exit -15) mientras el downloader sigue vivo, y ya no hay PID limpio que dar.
- Never transfer directly into an sshfs/FUSE mount with concurrent writers; download to local disk and `rsync -a --inplace` afterwards.
- A tool result showing 'exit 0, 1 lines output' for a multi-line Python heredoc lost its stdout: don't assume the computation failed — redirect results into a workspace file and read that file instead of losing an expensive analysis pass.

## Post-Download Curation and Purge

When the goal is a cleaned photo/media library rather than just a transfer, run analysis, purge, and delivery as three gated steps on the local mirror before any copy to a consuming service (e.g. an Immich external library path).

1. Analyze: score files for capture-vs-asset signals (EXIF camera, screenshot name patterns, web-asset signatures like small PNG/GIF/ICO under `*_files` or app asset dirs, OCR/screen-resolution hints) and group exact duplicates by content hash, not perceptual hash. Write scores to CSV/JSON so selection is reproducible.
2. Build a purge plan from those scores, never by ad-hoc deletion: for perceptual (pHash) groups, purge NOTHING automatically — pHash collisions include real camera bursts; only byte-identical (SHA-256) groups qualify, keeping one copy (prefer the unsuffixed filename). For web UI assets restrict to image files inside obvious asset contexts matching strong signals, leaving HTML/CSS/JS and app code intact.
3. Validate every planned path immediately before deleting: it must be a regular file (no symlinks) under the mirror root (check `os.path.realpath` prefix), its size must match the analysis record, and re-hash SHA-256 at deletion time — abort the run if any check fails rather than deleting with stale metadata. Record path, category, size, SHA-256, and mtime in a JSON manifest BEFORE deletion so the purge is fully reversible.
4. Delete from the validated manifest only, then verify: every selected candidate path must be gone (count remaining = 0), report counted bytes and per-category totals, and report the remaining analyzed file count/size. Numbers must be measured, not estimated.
5. Deliver with `rsync -a` from the purged mirror to the consumer's host path; when the consumer is a container with a bind mount, use the HOST path as the rsync destination and the container path only in the consumer's config (e.g. Immich External Library import paths). Check destination free space and what already exists there first — a prior partial copy is updated in place, which is what you want.

## Verification

Before reporting, confirm: exactly one intended downloader per output set; the destination is mounted and has space; incomplete objects are progressing or the transfer has completed; and completion claims are backed by expected object counts plus source lengths/checksums and any available application-level validation.
