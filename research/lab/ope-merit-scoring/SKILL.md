---
name: ope-merit-scoring
description: Use when scoring a CV against a Spanish OPE baremo.
---

# OPE merit scoring (Spanish public employment offers, esp. Valencian SVS)

## The governing rule

**The candidate's autobaremo (self-declared merit form) is NOT the awarded score.** Previous autobaremos from the same person have been inflated by tens of points vs. what the tribunal finally published (notably apartado B.3 — formación). The scoring body publishes a definitive listado per category; that is the ground truth. Always locate and read the official definitivo listado and build the table from it, then contrast with the autobaremo to expose where it deviated.

## Workflow

1. **Identify the process**: categoría (e.g. FE Pediatría, FEA Neurología, Pediatra EAP), the Decreto/resolución that convened it, and the applicable baremo resolution. For FORWARD planning ("prepare for my next OPE"), re-verify the legislation VALID TODAY before picking a baremo — autonomous decreto-ley/laws can change the selection SYSTEM itself (exam vs merit-only), not just point values; a baremo stored from a past process may be a dead game. For SVS specialists see references/svs-dificil-cobertura-concurso.md (concurso-only since D.Llei 2/2024).
2. **Find the official pages**: for Valencian health go to `san.gva.es` → `web/recursos-humans` → the concurso/estabilización page. Per-category document lists live under GVA's public employment detail pages (`gva.es/.../busc_empleo_publico/detalle_oposiciones?id_emp=<id>`); their PDF links are `sede.gva.es/per descarregues/...`. The definitive *listados* are often mirrored (better indexed) by professional unions — e.g. file URLs under `*/wp-content/uploads/<y>/<m>/listado-definitivo_<category>.pdf`.
3. **Read the valoration listado**, not the 'personas que acceden a plaza' (Anexo I) — the merits breakdown is the valoración de méritos (Anexo II).
4. **Reconstruct the per-apartado table** matching the baremo columns, compute the totals, and lay them out next to the autobaremo figures so the delta is visible.
5. Output in the user's language (Spanish/Catalan-Valencian) and keep the table concise; the user already knows their own infrastructure and history — recap findings, not background.
6. **Deliverable shape for strategy tasks** (this user's standing expectation): an HTML widget opened in the desktop preview pane (per-block table with today-vs-plan bars, actions ordered by ROI, honest caps) AND a persistent markdown plan saved alongside the CV in the user's Curriculum folder. Update the widget when figures change; the .md is the versioned artifact (v1/v2/v3 headers with what got superseded and why).

## Pitfalls

- **Broken/scrambled text layer is not an unreadable document.** Some official listado PDFs extract as control characters / garbage from `get_text` yet render perfectly (broken ToUnicode or font encoding). Before declaring it unreadable, render to images and OCR — see references/pdf-listado-ocr.md.
- **Low-DPI OCR of scanned union mirrors is unreliable** (names merged, columns mixed). At 200 DPI the numbers are not trustworthy; re-render at 300-400 DPI and isolate the target row before trusting any digit.
- **The same applicant's definitivo score differs per category** — each specialty has its own convocatorio and listado; check each category you claim, don't extrapolate one score to the others.
- **When cropping a row too tightly you lose the grid** and OCR returns nothing: OCR a wider band, or use tesseract TSV output to get word/row coordinates, then extract cells.
- **Verify totals twice** (column-sum vs. printed total). A single OCR misread on a total changes the whole verdict.
- **Cross-compare the same person's B.3 across their categories** to spot unclaimed merits: if B.3 is high in one category (otra especialidad recognized) but low in another, the title likely wasn't ticked/attached there — that's the recoverable gap.
- **Improvement plans must respect apartados' caps** (B max 30, B.3 max 15): once B is at its ceiling, extra C2/máster/courses add 0 to the total. Compute the net delta after caps, never the sum of individual item values — the same inflation error as the autobaremo.
- **Cap-coherence test when a baremo clause is ambiguous** (e.g. "only the highest level counts"): compare the block cap with a single item's max — if the cap (4) exceeds the best single value (2), accumulation across items is intended; if cap = lone max, it is single-item. Never resolve baremo wording without this check.
- **Audit courses against the current baremo's four gates** — accreditation route (CFC/EVES/public SNS school), rolling date window, content list, certificate fields. See references/svs-dificil-cobertura-concurso.md §Course-eligibility audit. título propio masters score 0 anywhere.
- **A "buy it now" course recommendation is a purchase vetting task, not just a baremo-score task** — before telling the user matriculate, verify on the product page that (a) a FUTURE edition exists (the edition selector can list only past editions while the page still says "matrícula abierta" — no future-end edition = not currently purchasable), and (b) the accreditation is CFC, not the ECTS-university extension series (AKA "título ECTS de universidad privada" = 0 unless also CFC-covered). Also check split courses branded "Parte 1/Parte 2": each part needs its OWN CFC expediente to count 2+2. See references/aulacem-verification-2026-11.md §Receta de vetting.
- **Enumerate the CLOSED generic-content list WHOLE to the user** — never answer "does X course field score?" with examples. The user anchors on what you named: listing only informática/investigación/estadística made them wrongly assume gestión/ordenación sanitaria was excluded, when it is explicitly on the list (management courses score for any clinical category, same as AI courses). The full 9.10 generic list: informática, investigación, calidad, estadística, PRL, igualdad, ordenación/planificación/gestión sanitaria. State the whole list in one go and the user can self-check any field they care about.
- **Never score past service under a later zone incentive**: bonus rates (difícil cobertura etc.) run from the DOGV publication of the declaration, and presence-type blocks require active posting at publication date. Frame "I already worked there" as zero, then pivot the plan to moving before the next call.
- **The only unbounded lever is A (time served):** same-category SVS months at 0.30/mo (+pandemic windows). Frame long-term projections as accrual rate × years, capped at the block max.

## References
- `references/svs-dificil-cobertura-concurso.md` — the CURRENT SVS route for specialists: merit-only concurso for difícil cobertura (2024→), its own per-call baremos (max 63 example), the legal chain, course-eligibility audit, and idioma accumulation rules. Check this FIRST for any "next OPE" planning in Valencia.
- `references/valencian-svs-baremo.md` — structure of the SVS estabilización baremo (A méritos / B otros) and where listados are published.
- `references/orden2-2020-permanent-baremo.md` — the PERMANENT SVS baremo (Ordre 2/2020): block structure, point values, and the table contrasting it with the exceptional 2022 one. Use this whenever the task is "prepare for the next OPE" (ordinary concurso-oposición), NOT the estabilización baremo.
- `references/cfc-acreditacion-proveedor.md` — the PROVIDER side of CFC accreditation in the CV (how to get the courses you sell / your academy CFC-accredited — ógano CFCPS-CV/EVES, trámites GVA 23945 vs 94061, requisitos, requisitos no-presenciales/Moodle), plus the legal-form decision for a for-profit course provider (SLU via CIRCE recommended, CNAE 8559) and domain/nombre-comercial availability via RDAP. Use when the task is "acreditar mis cursos" / "crear una academia para vender cursos baremables", distinct from scoring a CV.
- `references/pdf-listado-ocr.md` — recipe for recovering a scanned/broken-PDF merit table.
- `references/verificar-antiguedad-registros-publicos.md` — tracing a THIRD person's antigüedad/tiempo trabajado from public records (DOGV + san.gva.es) when no official listado is at hand: what is public vs private, the Google site: technique, reading DOGV iframe/XML exports, and the valoración de méritos cuadros generales. Use for "¿cuánto lleva trabajando X?" / candidate verification.
