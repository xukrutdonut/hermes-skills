---
name: exome-coverage-comparison
description: Use when building or updating the exome-coverage web.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [genomics, exome, coverage, neuropedialab]
    related_skills: [homelab-reverse-proxy-dns, blocked-page-recovery]
---

# Exome coverage comparison (NeuropediaLAB)

## When to Use

Use when the task is to compare commercial exome capture kits by design coverage or
empirical depth, to add a kit/gene, or to redeploy the web.

Project: `/home/arkantu/workspace/proyectos/exome-coverage` (GitHub `NeuropediaLAB/exome-coverage`).
Live: https://exomecoverage.neuropedialab.org (nginx container on `.100:8401`, NPM host 29,
Authelia `authelia-neuro.conf`). Do not confuse with `~/produccion/exome-coverage-advisor`, an
older Streamlit+FastAPI advisor (gnomAD/MyGene lookups, user BEDs) whose container is gone; its
old host was repurposed for this static site.

## Data model (two layers — never mix them)

1. **Design coverage** — computed from BED target files (AstraZeneca-NGS/reference_data,
   `hg38/bed/*.bed`: 17 designs + `CDS-canonical.bed` 32,74 Mb / 19 586 genes as denominator).
   Metrics: % CDS covered, CDS ±25/±100 pb, per-gene %, per-chromosome %, genes 100 %/0 %,
   and the core consensus = intersection over whole-exome designs only (>= 50 % CDS; exclude
   OneSeq-like panels or the core collapses to ~1 %).
2. **Empirical performance** — NAR Genomics & Bioinformatics 2025 `lqaf115` (PMC12408908),
   Tables 1-2: 11 kits, 10 samples, downsampled to 40M reads. Depth over kit target, Fold-80
   (target and CCDS), capture at 10x/20x for target/±25/±100/CCDS/CCDS±25. Parse it from the
   Europe PMC fullTextXML, not from hardcoded numbers.

## Pipeline

```sh
cd ~/workspace/proyectos/exome-coverage
bash scripts/fetch_raw.sh             # clones AZ reference_data to /tmp/azref, copies BEDs, fetches nar_full.xml
python3 scripts/build_data.py         # ~1.5 min -> web/data/exome_data.json + genes_data.json
python3 scripts/build_extras.py       # cds_intervals.json + panels.json (PanelApp, cache en data/raw/panelapp/)
```

`build_extras.py`:
- `cds_intervals.json`: CDS fusionado por gen, flat `[s,e,gi,...]` por cromosoma + `bp[]`
  (denominador = CDS fusionado; suma 32.77 Mb). Se carga solo al abrir Mi BED.
- `panels.json`: 420 paneles de PanelApp (433 en la API). `page_size` está limitado a 100
  por la API aunque pidas 500: paginar con `count`. La API da 429 con frecuencia: paralelizar
  páginas (3 hilos), reintentar 429/5xx con espera y caché por panel
  (`data/raw/panelapp/panel_<id>.json`) para reanudar. El panel 486 (Paediatric disorders,
  9 916 genes) devuelve 500 en páginas profundas → se omite si `n_pages > 30`.

`build_data.py` reads BEDs to dict chrom -> sorted intervals, merges, and intersects with a
two-pointer sweep; per-gene stats loop over genes x chromosomes, so keep the interval lists
sorted and reuse the merged targets. JSON: `exome_data.json` = kits, empirical, chrom, core,
sources; `genes_data.json` = genes[], cds_bp[], kits[], pct{kit:[]}.

## Verification (do it every build)

The computed design % must track NAR Table 1 within ~1-2 pp: V6 91.67 vs 91.78, V5 88.23 vs
88.50, xGen V1 96.97 vs 98.71. If it drifts, the CDS denominator or the merge is wrong.
Sanity: DMD CDS = 11 055 pb; 408 heatmap cells = 17 kits x 24 chromosomes.
Cross-check the live site in a browser: 17 points unfiltered / 16 with whole-exome filter,
11 bars per empirical chart, gene lookup fills 17 bars.

## Web

Static, no dependencies: `web/index.html` + `app.js` (hand-written SVG) + `style.css`, data in
`web/data/`. Tabs: panorama (design vs target size), empirical (10x/20x bars, depth vs Fold-80,
design vs captured), gene lookup, paneles clínicos (PanelApp o lista propia), mi BED (subida
local, BED/.bed.gz, comparación con los 17 diseños, por cromosoma, genes peor cubiertos y
detalle por exón), chromosome heatmap, method. Serve via `docker compose up -d --build`
(nginx:alpine, port 8401); `nginx-gzip.conf` se copia a `/etc/nginx/conf.d/gzip.conf`
(panels.json 273 KB → 87 KB gzip).

La antigua `~/produccion/exome-coverage-advisor` (Streamlit+FastAPI) está **archivada** en
GitHub y su repo solo apunta aquí; su funcionalidad útil vive en las pestañas Paneles y Mi BED.

### Verificación de las pestañas nuevas

- Paneles: seleccionar «Intellectual disability» → 17 barras, 2727 genes en CDS (15 símbolos
  ORF antiguos no reconocidos), detalle por kit de exoma completo (excluir OneSeq del selector).
- Mi BED: subir `data/raw/bed/Exome-Agilent_V6.bed` (244 482 intervalos, 173 omitidos) →
  91,73 % del CDS, 60,26 Mb, 1821 genes 100 %, ~150-200 ms en local; el 91,67 % almacenado
difiere solo por el denominador (CDS fusionado 32,77 vs 32,74 Mb).
- En `browser_exec` usar un `session` propio: la sesión compartida puede ser redirigida por
  otra pestaña del usuario.
- `genePct` usa `BED.r.cov` (no `BED.cov`): `BED = {merged,n,used,skipped,r}`.

## Deployment reality (app host vs NPM host)

The container can live on a different host than the NPM: the compose publishes
`0.0.0.0:8401:80` on `.100`, while NPM runs on `.101` and proxies the domain to
`192.168.0.100:8401`. Do not assume the app host is the host running Docker Swarm or NPM.
Verify the app container and its published port on the host that actually runs it
(`docker ps -a` + `docker inspect ...PortBindings`) before concluding the site is down.

The vhost file `/data/nginx/proxy_host/29.conf` is generated from the NPM DB row by the NPM
container: editing the file alone is overwritten on the next API edit/restart. Change the
upstream through the API/DB (or keep the file and DB in sync and reload), then
`nginx -t && nginx -s reload` inside the NPM container.

### Do not conclude "the proxy is fine" from a 302

Authelia answers 302 to `auth.../?rd=...` for every vhost, whether its upstream is alive or
returning 502/404 — a 302 only proves the domain reaches NPM. Prove the app separately:

1. From inside the NPM container, `curl` the published upstream directly (200/404 = app up;
   000/502 = app down or port not published).
2. Check the app host itself (`docker ps -a` + the published port + `ss -ltnp` on that host);
   the app may run on a different node than Swarm/NPM.
3. Only after the app answers, test the authenticated path; an Authelia error page after login
   is an Authelia-side problem (rejection/throttling/redirect target), not the proxy. Check the
   Authelia log and the `rd` parameter before touching the vhost again.

Deploy/Authelia changes: see `homelab-reverse-proxy-dns`.

## Pitfalls

- Do not invent or round empirical figures: only the NAR tables and the BED intersections are
  real data. Label design coverage as design-level (no GC/complexity bias modelled).
- The NAR Table 2 XML drops part of the hierarchical header; the data has 18 columns
  (kit, manufacturer, target Mb, depth, Fold-80 target, Fold-80 CCDS, five 10x, five 20x,
  sequencer, source). Confirm against the PMC HTML before indexing.
- `Exome-MedExome` and `Exome-MedExome_empirical_targets` are identical files; keep both only
  if the label matters, otherwise dedupe the table.
- NGv3/AZ_V2 BEDs are large (150/158 Mb) because the published file includes much more than
  canonical exons; don't "fix" them, just report target size as published.
- `gh` in this host may be unauthenticated (expired token): the repo can be committed and the
  remote set, but push needs `gh auth login`. Don't block the deployment on it.
