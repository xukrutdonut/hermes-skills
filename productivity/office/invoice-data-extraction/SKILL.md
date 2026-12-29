---
name: invoice-data-extraction
description: "Use for invoice PDF batches: kWh/€ records + Excel charts."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [invoices, utilities, pdf, extraction, excel, electricity, gas]
    category: productivity
    related_skills: [ocr-and-documents, microsoft-office]
---

# Invoice data extraction

## When to Use

Use when the user brings utility invoices (electricity/gas PDFs) to
download, extract, check monthly coverage, or refresh the consumption/
price Excel — including re-runs after manually downloaded invoices
arrive.

Class of task: take a folder of utility-invoice PDFs (electricity/gas),
extract per-invoice structured records, and produce/refresh an analysis
workbook (Excel with charts). The working project holds the source of
truth — do NOT rewrite the per-company regexes from scratch:
`~/workspace/proyectos/facturas-electricidad/`

- `scripts/extract2.py` — PDFs → `facturas_data.json` / `gas_data.json`
  (pymupdf text + per-company regexes; reports any PDF it fails to parse)
- `scripts/extract_td.py` — PDFs → `td_data.json` (desglose horario P1/P2/P3 +
 potencias contratadas por factura) + simulación de tarifas sobre la curva real
- `scripts/coverage.py` — monthly coverage per CUPS/supply point → gaps
- `scripts/build_xlsx.py` — the two JSONs → `facturas_electricidad_gas_*.xlsx`
  (Resumen / Gráficas / Facturas / Mensual / PorCompañía / Gas)
- `FALTANTES.md` — months with no invoice found (manual portal-download list)
- `manifest.csv` — download provenance

## Standing spec (user-defined; applies to every refresh)

- Always BOTH statistics: total consumption (kWh) AND energy price (€/kWh).
- Energy cost = energy line ONLY: exclude taxes (IVA, impuesto de la
  electricidad), peajes, cargos, término de potencia, bono social,
  counter rental.
- Monthly series: prorate each invoice across its consumption-period
  days; where supply points overlap (company change), a day belongs to
  the invoice with the most recent period start.
- Months with no invoice stay BLANK — never estimated; charts must show
  the gap (build the full month range; see the charts pitfalls in the
  microsoft-office skill's Excel reference).
- Sanity-check extracted prices against known market history before
  trusting them (Spanish crisis peak 2022 ≈ 0.27–0.35 €/kWh energy,
  post-suppression 2023–24 ≈ 0.10–0.12).

## Procedure (refresh after new invoices arrive)

1. Drop new PDFs into the company subfolders, keeping the
   `YYYY-MM-DD__<contract>_<timestamp>.pdf` naming.
2. Run `"$PY" scripts/extract2.py` (from the project dir); confirm the
   script reports zero unparsed PDFs.
3. Run `"$PY" scripts/coverage.py`; update `FALTANTES.md` with any
   remaining gaps.
4. Run `"$PY" scripts/build_xlsx.py`; deliver the workbook with MEDIA:.
   `$PY` = the documents venv (see microsoft-office Prerequisites block).

## Pitfalls (already paid for — don't re-derive)

- Each company's invoice format differs; `extract2.py` carries the
  regexes. For a new company/format, dump one PDF's pymupdf text first
  and extend the script — never hand-parse.
- pymupdf text layers can drop the € glyph; price regexes keep the
  currency symbol optional and anchor on the unit.
- Multi-period invoices (sub-periods, mid-period price changes): sum
  ALL energy lines with findall; searching for the first match
  undercounts.
- Chart ranges must exclude TOTAL rows and trailing blanks (off-by-one
  silently adds them) — details in the microsoft-office skill's Excel
  reference (charts pitfalls).
- Provider-portal downloads need Vaultwarden credentials; a headless
  session cannot unlock a locked vault — hand the user `FALTANTES.md`
  and let them download manually, then refresh per the procedure.

### Desglose horario P1/P2/P3 (`extract_td.py`)

- Validar siempre p1+p2+p3 contra el kWh total de cada factura (±2%); un
  descuadre significa que el parser cogió lecturas del contador o acumulados
  en vez de consumo del periodo.
- Iberdrola: anclar en "desagregados han sido punta: …"; la misma factura
  contiene líneas de lecturas ("punta: 48.705 kWh") que un regex sin ancla
  matchea primero (valores ~100× mayores).
- Plenitude tiene dos formatos de TD: nuevo (KF*): "Periodo P1 <lectura>
  <lectura> <consumo>" — el consumo es el último valor kWh del bloque; cortar
  el bloque P3 en "Su consumo acumulado"/etiquetas de gráfico o captura el
  acumulado anual. Viejo (F25ES*): tabla de columnas "Consumo en el periodo"
  + tres valores.
- Octopus: sumar Punta/Llano/Valle a lo largo de TODOS los subperiodos
  "Periodo:" de una factura; las líneas de potencia llevan "kW *", lo que las
  desambigua de las de energía en kWh.
- Curenergía: las líneas de TD son "Consumo en P1:" (no "Lectura en"); las
  facturas más antiguas (2021-24) no llevan desglose horario.
- Un parser de respaldo solo se salta si el principal capturó TODOS los campos
  esperados; un match parcial case-insensitive del formato principal bloquea
  el respaldo en silencio y deja datos a medias.
- Números españoles: coma decimal y punto de miles ("31.887,00") — normalizar
  con replace('.','').replace(',','.').
- Para elegir/comparar comercializadoras con la curva real → skill
  `electricity-tariff-analysis`.
