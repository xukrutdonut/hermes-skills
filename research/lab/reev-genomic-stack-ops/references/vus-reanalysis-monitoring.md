# VUS reanalysis and monitoring (casearchive module)

Depth for the "monitor VUS reclassification" class of request: what the fork already implements,
which parts are broken, and the probes that prove it. Always re-verify against the live stack
before asserting any of this — the module is young and was extended more than once.

## What exists

Code: `backend/app/casearchive/{service,acmg,tasks}.py`, `backend/app/models/casearchive.py`,
`backend/app/api/api_v1/endpoints/casearchive.py`; frontend `src/api/casearchive/`,
`src/stores/casearchive/`, `CaseArchiveCard.vue` (mounted only in `ProfileView.vue`).

Tables: `caseinfo`, `case_variant` (flag `follow`), `acmg_assessment` (class + `criteria` +
`engine_version` + `data_signature` + `data_versions`), `reanalysis_run`, `reanalysis_alert`,
`data_version`, plus `acmgseqvar` (the clinician's saved rating).

Pipeline: `_call_auto_acmg` (in `api/internal/endpoints/remote.py`) → flat bool map of criteria
plus a side channel `_strengths` → `casearchive/acmg.py: classify()` (line-by-line port of
`frontend/src/lib/acmgSeqvar.ts`) → `AcmgAssessment` and an alert when the class changed.

Schedule (`casearchive/tasks.py`, gated by `CASEARCHIVE_REANALYSIS_ENABLED`):
`poll_data_versions` at minute 17 every 6 h, `reanalyze_all_cases` Sunday 03:41
(`CASEARCHIVE_REANALYSIS_WEEKDAY=6`). API: `/{case}/variants`, `/{case}/reanalyze`,
`/{case}/alerts`, `/{case}/alerts/{id}/read`, `/{case}/summary`, `/data-versions`.

## Verified gaps, in order of impact

1. **ClinVar never reaches the signal.** `/annos/db-info` answers `clinvar: null` on both builds
even when a ClinVar dataset is present and served (MTHFR C677T grch37 → `VCV000003520`).
`poll_and_maybe_reanalyze` hashes only the versions db-info reports, so a ClinVar release — the
main real-world reclassification trigger — cannot change the signature.
2. **No `clinvar-grch38` dataset.** Only `clinvar-grch37-*` exists on disk; hg38 cases get no
ClinVar at all and auto-acmg answers `pm1`/`pp2`/`bp1` as `failed` for common GRCh38 variants.
3. **auto-acmg ↔ mehari shape mismatch.** mehari 0.25.3 returns `hgvs_p` at the top level of each
consequence; the auto-acmg client reads a nested field and gets `pHGVS=''` → `ps1`/`pm5` fail with
"No valid primary amino acid change" and `bp7` with "Missing phyloP100 score". PS1/PM5 are exactly
the criteria that flip a VUS when ClinVar accumulates observations.
4. **`failed` collapses to `false`.** `_call_auto_acmg` keeps only `prediction == "applicable"`, so a
dead database is indistinguishable from absent evidence and the run still ends `success`.
5. **Strength is discarded when classifying.** `_strengths` travels in the response but
`classify()` counts every criterion as one supporting item → PP3 strong/moderate underweighted.
6. **The baseline is the engine, not the clinician.** `assess_variant` diffs against the previous
automatic `AcmgAssessment`; the signed rating in `acmgseqvar` plays no part.
7. **No literature job.** The only contact with publications is the PubTator3 passthrough proxy in
`api/internal/endpoints/remote.py`.
8. **Alerts stay in the app** (no Telegram/email, no per-criterion diff) and `CLINVAR_USE_PRODUCTION`
is `False`, so `clinvarsub` submits to the test API.

## Probes (run them through `reev-backend`: the annonars/mehari images have no `curl`)

```
docker exec reev-backend python -c "import httpx,json; print(json.dumps(httpx.get('http://annonars:8080/annos/db-info',params={'genome_release':'grch38'},timeout=60).json(),indent=1))"
docker exec reev-backend python -c "import httpx,json; print(json.dumps(httpx.get('http://annonars:8080/annos/variant',params={'genome_release':'grch37','chromosome':'1','pos':11856378,'reference':'G','alternative':'A'},timeout=60).json(),indent=1)[:800])"
docker exec reev-backend python -c "import httpx,json; print(json.dumps(httpx.get('http://auto-acmg:8080/api/v1/predict/seqvar',params={'variant_name':'grch37-17-41242961-G-A','genome_release':'GRCh37'},timeout=180).json()['prediction']['criteria'],indent=1)[:1500])"
```

- `/annos/variant` answers `{server_version, query, result}`: the per-database payload lives under
  `result.<db>`, not at the top level — checking top-level keys makes a healthy stack look empty.
- A rare coordinate legitimately returns `None` for every database. Validate any "the annotation
  layer is broken" hypothesis against a common variant first (MTHFR C677T,
  `grch37-1-11856378-G-A` → ClinVar + gnomAD + cadd non-null, auto-acmg → BA1/BS2/PP3/BP4).
- `auto-acmg` criteria carry `{prediction, strength, summary}`: `failed` + a message is the signal
  that an upstream call broke, and the `summary` names the exact missing field.

## Ingesta de la lista de VUS del laboratorio (HGVS con transcrito)

El laboratorio no da coordenadas: da `NM_004992.4:c.397C>T p.(Arg133Cys)` (o `p.Arg133Cys`).
Cadena validada contra el stack:

1. `GET http://dotty:8080/api/v1/to-spdi?q=<NM_x>:<c.>&assembly=GRCh37|GRCh38` →
   `{assembly, contig, pos, reference_deleted, alternate_inserted}`. Acepta transcript accession;
   un símbolo de gen (`MECP2:c.397C>T`) devuelve 500 siempre.
2. `GET http://mehari:8080/seqvars/csq?genome_release=grch37&chromosome=..&position=..&reference=..&alternative=..`
   → `hgvs_p` recalculado. Compáralo con la `p.` declarada normalizando 3 letras a 1
   (`p.Arg133Cys` == `p.R133C`): si no cuadra, el transcrito es otro o falta secuencia — marca la
   fila, no la ingestes a ciegas.
3. Dedupe por `(transcrito, c.)` y por `(contig, pos, ref, alt)`: el mismo VUS suele venir escrito
   con dos transcritos del mismo gen, y cada uno resuelve a la misma coordenada.

Casos comprobados (GRCh37): MECP2 `NM_004992.4:c.397C>T` → X:153296882 G>A p.R133C ·
HBB `NM_000518.5:c.20A>T` → 11:5248232 T>A p.E7V · TP53 `NM_000546.5:c.743G>A` → 17:7577538 C>T p.R248Q.

Bloqueante a comprobar ANTES de prometer una ingesta: la integridad de seqrepo. Los `.fa.bgz`
truncados hacen que dotty conteste 500 con un error de "opening file" que suena a permisos y que
mehari devuelva `prediction failed: sequence operation failed`. Auditoría:
`scripts/seqrepo-integrity-check.py` (CRC de gzip por cromosoma).

## Rules when extending it

- Any change to the criteria engine bumps `ENGINE_VERSION` in `casearchive/service.py`, so stored
  assessments remain interpretable.
- Never auto-degrade a class because a criterion is `failed`: persist the per-criterion state
  (`applicable`/`not_applicable`/`not_automated`/`failed`) and raise a coverage alert instead.
- The data signature must include ClinVar (dataset directory date or NCBI release) or the loop is
  blind to its main trigger.
- Keep the watchlist independent of `caseinfo`: a VUS must be followable without inventing a case,
  otherwise nothing gets loaded in practice.
- Class changes worth alerting are the ones seen by the clinician: compare against the signed
  `acmgseqvar` rating (criteria + strengths at sign-out), not only against the previous auto run.
