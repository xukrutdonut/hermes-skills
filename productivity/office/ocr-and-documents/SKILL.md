---
name: ocr-and-documents
description: "Extract text from PDFs/scans (pymupdf, marker-pdf)."
version: 2.3.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [PDF, Documents, Research, Arxiv, Text-Extraction, OCR]
    related_skills: [pdf, docx, powerpoint]
---

# PDF & Document Extraction

For DOCX: see the `docx` skill (create/edit) or use `python-docx` for structured reads.
For PPTX: see the `powerpoint` skill (full create/read/edit support).
For PDF manipulation (merge, split, forms, watermarks, creation): see the `pdf` skill.
This skill covers **text extraction from PDFs and scanned documents**.

> **Coming from a `read_file` EXTRACTION COVERAGE WARNING?** `read_file` auto-converts local PDFs but reads the text layer only; the warning footer lists the pages that yielded no text (scanned images). For a handful of pages, render + vision is fastest: `pdftoppm -jpeg -r 150 -f N -l N file.pdf /tmp/page` then `vision_analyze` each image. For bulk OCR of many pages, use marker-pdf below (Step 2).

## Step 1: Remote URL Available?

If the document has a URL, **always try `web_extract` first**:

```
web_extract(urls=["https://arxiv.org/pdf/2402.03300"])
web_extract(urls=["https://example.com/report.pdf"])
```

This handles PDF-to-markdown conversion via Firecrawl with no local dependencies.

Only use local extraction when: the file is local, web_extract fails, or you need batch processing.

## Step 2: Choose Local Extractor

| Feature | pymupdf (~25MB) | marker-pdf (~3-5GB) |
|---------|-----------------|---------------------|
| **Text-based PDF** | ✅ | ✅ |
| **Scanned PDF (OCR)** | ❌ | ✅ (90+ languages) |
| **Tables** | ✅ (basic) | ✅ (high accuracy) |
| **Equations / LaTeX** | ❌ | ✅ |
| **Code blocks** | ❌ | ✅ |
| **Forms** | ❌ | ✅ |
| **Headers/footers removal** | ❌ | ✅ |
| **Reading order detection** | ❌ | ✅ |
| **Images extraction** | ✅ (embedded) | ✅ (with context) |
| **Images → text (OCR)** | ❌ | ✅ |
| **EPUB** | ✅ | ✅ |
| **Markdown output** | ✅ (via pymupdf4llm) | ✅ (native, higher quality) |
| **Install size** | ~25MB | ~3-5GB (PyTorch + models) |
| **Speed** | Instant | ~1-14s/page (CPU), ~0.2s/page (GPU) |

**Decision**: Use pymupdf unless you need OCR, equations, forms, or complex layout analysis.

If the user needs marker capabilities but the system lacks ~5GB free disk:
> "This document needs OCR/advanced extraction (marker-pdf), which requires ~5GB for PyTorch and models. Your system has [X]GB free. Options: free up space, provide a URL so I can use web_extract, or I can try pymupdf which works for text-based PDFs but not scanned documents or equations."

---

## pymupdf (lightweight)

```bash
pip install pymupdf pymupdf4llm
```

**Via helper script**:
```bash
python scripts/extract_pymupdf.py document.pdf              # Plain text
python scripts/extract_pymupdf.py document.pdf --markdown    # Markdown
python scripts/extract_pymupdf.py document.pdf --tables      # Tables
python scripts/extract_pymupdf.py document.pdf --images out/ # Extract images
python scripts/extract_pymupdf.py document.pdf --metadata    # Title, author, pages
python scripts/extract_pymupdf.py document.pdf --pages 0-4   # Specific pages
```

**Inline**:
```bash
python -c "
import pymupdf
doc = pymupdf.open('document.pdf')
for page in doc:
    print(page.get_text())
"
```

---

## marker-pdf (high-quality OCR)

```bash
# Check disk space first
python scripts/extract_marker.py --check

pip install marker-pdf
```

**Via helper script**:
```bash
python scripts/extract_marker.py document.pdf                # Markdown
python scripts/extract_marker.py document.pdf --json         # JSON with metadata
python scripts/extract_marker.py document.pdf --output_dir out/  # Save images
python scripts/extract_marker.py scanned.pdf                 # Scanned PDF (OCR)
python scripts/extract_marker.py document.pdf --use_llm      # LLM-boosted accuracy
```

**CLI** (installed with marker-pdf):
```bash
marker_single document.pdf --output_dir ./output
marker /path/to/folder --workers 4    # Batch
```

---

## Arxiv Papers

```
# Abstract only (fast)
web_extract(urls=["https://arxiv.org/abs/2402.03300"])

# Full paper
web_extract(urls=["https://arxiv.org/pdf/2402.03300"])

# Search
web_search(query="arxiv GRPO reinforcement learning 2026")
```

## Journal articles: full-text tables and supplements (Europe PMC)

Don't scrape the publisher page or the PMC "download supplementary" link for numbers — PMC/Oxford return a Cloudflare "Preparing to download" HTML page or 403 to curl, and `europepmc/webservices/rest/<PMCID>/supplementaryFiles` can return 500. Do this instead:

1. Pull the full-text XML from Europe PMC, which carries every table as `<table-wrap>` with `<tr>/<td>` cells:
   ```bash
   curl -sL "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC12408908/fullTextXML" -o paper.xml
   ```
   Parse `re.findall(r"<table-wrap.*?</table-wrap>", xml, re.S)` and strip tags per cell.
2. If the XML table header looks ambiguous or short (merged header cells get flattened), fetch the PMC HTML with a browser UA and read the `<thead>` structure:
   `curl -sL -A "Mozilla/5.0 ... Chrome/126" https://pmc.ncbi.nlm.nih.gov/articles/PMCxxxxxxx/` — the rendered table shows rowspan/colspan so you can map columns to values.
3. Echo headers against data cells: a row with fewer cells than headers (or vice versa) is a sign a column was merged or dropped in the XML → verify by index count before trusting any float.
4. Check the caption text in the XML (`Table N. …`) — it defines each metric (e.g. "Coverage uniformity is the Fold-80 Base Penalty") and tells you what a column actually means.

## Split, Merge & Search

pymupdf handles these natively — use `execute_code` or inline Python:

```python
# Split: extract pages 1-5 to a new PDF
import pymupdf
doc = pymupdf.open("report.pdf")
new = pymupdf.open()
for i in range(5):
    new.insert_pdf(doc, from_page=i, to_page=i)
new.save("pages_1-5.pdf")
```

```python
# Merge multiple PDFs
import pymupdf
result = pymupdf.open()
for path in ["a.pdf", "b.pdf", "c.pdf"]:
    result.insert_pdf(pymupdf.open(path))
result.save("merged.pdf")
```

```python
# Search for text across all pages
import pymupdf
doc = pymupdf.open("report.pdf")
for i, page in enumerate(doc):
    results = page.search_for("revenue")
    if results:
        print(f"Page {i+1}: {len(results)} match(es)")
        print(page.get_text("text"))
```

No extra dependencies needed — pymupdf covers split, merge, search, and text extraction in one package.

---

## Semantic paragraphs in reference apps

- Treat PDF visual lines as layout, not paragraph breaks; use text blocks, font metadata and column/page continuity instead of newline-to-HTML-break conversion.
- Preserve body text on the same line as a bold section heading, and join wrapped heading lines before assigning semantic heading levels.
- Exclude front matter and the final alphabetical index using verified document boundaries; a last article must not absorb everything to EOF.
- Check paragraph continuation across intervening figure captions. Keep a direct source-PDF link for figures and tables whose layout cannot be reconstructed reliably.
- Test actual source examples and keep backups before replacing imported text; never generate clinical wording to make broken extraction read smoothly.

## Pitfall: text layer decodes to garbage (custom-encoded font)

A PDF can have a text layer yet still yield unusable extraction it if uses a custom/symbolic font whose ToUnicode CMap is missing or broken — common in Spanish public-administration listings (resoluciones de productividad, nóminas, boletines). Both `pymupdf` and `pdftotext` will silently return control characters (`\x01–\x1f` runs) or empty/look-alike text, so the normal "text-based PDF → pymupdf" decision is wrong for these.

**Detect**: after extraction, grep for control-char runs (`\x01\x01\x01...`) or for the string you actually need (a name, a code) — it won't be there even though the pages look like normal tables.

**Fix — go straight to render + OCR, don't keep swapping extractors**:
```python
import pymupdf
doc = pymupdf.open('file.pdf')
pix = doc[i].get_pixmap(dpi=200); pix.save(f'/tmp/p{i}.png')   # 200 dpi is enough for tables
```
```bash
tesseract /tmp/p{i}.png out -l spa --psm 6   # -l <lang>; --psm 6 for tabular/row listings
```
Only OCR the pages you need (e.g. search the readable preamble first to find which pages hold the table). For names sorted alphabetically, the person you want is on a predictable early page — inspect a sample page to confirm column layout before batch-OCRing everything.

## Pitfall: regex-parsing extracted text (amounts, units)

- pymupdf's text layer can drop glyphs the generator embedded oddly —
  e.g. the € symbol missing from some invoice PDFs (`\t/kWh` where
  `€/kWh` was printed). Anchor amount regexes on the unit (`/kWh`,
  `kWh`) with the currency symbol OPTIONAL, and sanity-check parsed
  values against a plausible range before trusting them.
- `re.findall` with exactly ONE group returns a list of strings, not
  tuples: `v[0]` then takes the first CHARACTER of the match and
  silently corrupts numbers (`'27,93'` → `'2'`). Use the string
  directly, or add a second group.
- Recurring line items across sub-periods or mid-item price changes
  (multi-period bills, tiered tariffs): `findall` and sum ALL matches —
  `search`-ing for the first occurrence silently undercounts.

## Notes

- `web_extract` is always first choice for URLs
- pymupdf is the safe default — instant, no models, works everywhere
- marker-pdf is for OCR, scanned docs, equations, complex layouts — install only when needed
- Both helper scripts accept `--help` for full usage
- marker-pdf downloads ~2.5GB of models to `~/.cache/huggingface/` on first use
- For Word docs: `pip install python-docx` (better than OCR — parses actual structure)
- For PowerPoint: see the `powerpoint` skill (uses python-pptx)
