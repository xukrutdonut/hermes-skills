# Google Sheets → native Excel (xlsx) migration & skeleton workbooks

## When

User hands a workbook exported from Google Sheets (QUERY/ARRAYFORMULA
everywhere, 15–20 tabs) and wants it rebuilt as a standalone `.xlsx`, or
wants a new workbook structured like an old one — "copia la estructura, no
los datos".

## User workflow preference (clinical/consulta data workbooks)

- **Skeleton first:** "prepara el esqueleto, yo me encargo de los datos."
  Deliver the full tab structure plus automatic formula sheets; leave data
  cells empty for the user to fill. Do not pre-populate data beyond what
  the input file already carries.
- Copy column/block **structure** from the reference workbook, never its
  data rows.
- Keep **all** tabs of the original, transformed — do not drop the
  "query" sheets; convert them instead.
- Include a **data-entry form sheet** ("Formulario de alta"): fields with
  dropdowns + a preview row that composes the master-table row via
  `=B{row}` links, auto ID (`=MAX(master!A3:A302)+1`), computed age. User
  copies the preview row and pastes values into the first empty row of the
  master — or uses Excel's native Datos → Formulario.

## Inspecting an unknown xlsx without openpyxl

Stdlib only (zipfile + ElementTree):

- `xl/workbook.xml` → sheet names with `r:id`; map ids via
  `xl/_rels/workbook.xml.rels` (`Target` → `worksheets/sheetN.xml`).
- `xl/sharedStrings.xml` → `<si>` entries; concatenate inner `<t>` texts.
  A cell with `<c t="s"><v>N</v></c>` indexes this list.
- `xl/worksheets/sheetN.xml` → `<row r=..>`/`<c r="A1" t="s">`;
  column letter → index: `c = c*26 + ord(ch)-64`.

## Replacing Google QUERY with native Excel formulas

QUERY does not run in Excel/LibreOffice. Same idea, portable formulas that
recompute on open:

- per-state counts: `=COUNTIF('Listado'!$H$3:$H$502,A5)` (state label in A5)
- two-condition cross-tabs: `=COUNTIFS(...rng,A5,...rng,"SI")`
- totals: `=COUNTA(...)` over names; `=COUNTBLANK(...)` for unfilled cells
- age from birth date (Excel serial): `=INT((TODAY()-F3)/365)`

openpyxl does not compute values — verify formulas by re-reading with
`xlsx_read.py --formulas`; the office app fills the numbers on open.

## Query tabs that LIST rows (not just count): INDEX/SMALL/IF arrays

COUNTIF/COUNTIFS only aggregate. When the original tab *lists* the
matching patients (the query tabs of Sagunto-style workbooks), generate a
classic array formula per output cell instead of Google QUERY:

```
=IFERROR(INDEX('Listado pacientes'!$B$3:$B$302,
  SMALL(IF(<cond>, ROW('Listado pacientes'!$B$3:$B$302)-2),
  ROWS($A$5:A5))),"")
```

- `-2` = DR0-1: maps sheet row → position in the data range (data starts
  at row 3). `ROWS($A$5:A5)` is the k-th counter (anchor = the section's
  first data cell; the row number grows as the formula is written down).
- Conditions are boolean arrays: `*` = AND, `+` = OR, e.g.
  `(col="Por solicitar")+(col="Pendiente de resultados")`;
  text-match via `ISNUMBER(SEARCH("word", col1&" "&col2))` (case-
  insensitive; write keywords in the same language/accent the data uses).
- In openpyxl each cell must be marked as an array formula or LibreOffice/
  older Excel refuse it:
  `cell.value = ArrayFormula(f'{col}{row}', formula_text)` from
  `openpyxl.worksheet.formula`; the `ref` must equal the cell itself.
- Reserve ~30 rows per section; wrap in IFERROR so empty matches render
  as blank, not #NUM!.

## openpyxl skeleton-building recipe

Sheet layout: row 1 merged title (write once, then never touch row 1 —
merged cells are read-only), block headings row 2, column headers row 3
(bold fill + borders), data rows from 4. Freeze panes below/right of the
headers, `auto_filter.ref` on the header row, `DataValidation` list
dropdowns (states like "Por solicitar / Pendiente de resultados /
Resultado negativo / Resultado positivo"), `FormulaRule` conditional
formatting (pending = amber, positive = green, negative = grey, "SI" flags
= red/orange/bold).

Pitfalls that cost a cycle:

- **`cell.fill = None` crashes the save** with `TypeError: expected
  <class 'openpyxl.styles.fills.Fill'>` (openpyxl 3.1.5). Never write a
  conditional expression that yields None into a style property; branch
  with `if dv: c.fill = ...` instead.
- **`FORMAT_DATE_DDMMYYYY` does not exist** in `openpyxl.styles.numbers`;
  the constant is `FORMAT_DATE_DDMMYY`. (Import error, not a typo in
  your code — check the constant name before assuming the import failed.)
- **f-strings strip quotes from formula literals**: `f"...{\"SI\"}"`
  renders `SI` unquoted in the formula → #NAME? on open. Embed the
  quotes explicitly with `{chr(34)}SI{chr(34)}` or format with a
  pre-quoted variable (`catq='"%s"'%cat`).
- Sheet titles reject `\ / ? * [ ] :` — sanitize before `create_sheet`.
- `MergedCell` is read-only: writing a second heading into the merged
  title row raises `AttributeError`; keep block headings on row 2.
- Venv: `rm -rf .venv && python3 -m venv .venv && .venv/bin/python -c
  'import openpyxl'` — a venv created after a failed `cd` lands in the
  previous cwd, and a stale base-python symlink fails at execution with
  "No such file or directory" even though `bin/python` lists fine.
- Charts need a `Reference` into formula cells (`BarChart`/`PieChart` with
  `add_data`/`set_categories`); they render when the app opens the file.

## Verifying a formula-heavy workbook before delivery

openpyxl reads back what was written, it does not compute:

- Reload the file with openpyxl and count `ArrayFormula` cells per sheet
  (a 20-tab skeleton is ~5,000+; each query tab should have its share).
- Spot-check one formula of each shape (keyword, state, age-range) for
  paren balance: `t.count('(') == t.count(')')`.
- Grep all formula strings for unquoted `,(SI|NO)` / `,SI)` leftovers —
  the f-string quote pitfall above shows up exactly there.
- `zipfile.ZipFile(out).testzip() is None` confirms the xlsx package is
  intact before sending it.

## Working example

Peset consulta workbook: `/home/arkantu/workspace/consulta-neuropediatria/`
— generator `genera_v2.py` (openpyxl), inputs under `entradas/`
(Peset_original.xlsx, Sagunto_original.xlsx), output
`Casos_Interesantes_Peset_MEJORADO.xlsx` (21 tabs: 40-column master +
15 query sections via INDEX/SMALL/IF + COUNTIFS cross-tabs + charts +
Formulario de alta + Guía). Regenerate anytime by rerunning the script;
the user fills data afterwards.
