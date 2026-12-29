# Recovering a scanned / broken-text-layer PDF merit table

Symptom: `pymupdf get_text()` returns control characters / garbage on some pages, or the document is a poor-quality scan. The page still renders fine. The visual content IS recoverable by OCR; the crypto/subset font encoding is only hiding the text layer.

## Rules that cost time
- **Do not conclude 'unreadable' from a broken text layer.** Every pixel is fine; the PDF just has no usable ToUnicode map. Skip get_text, go straight to raster+OCR.
- **200 DPI is not enough for dense number columns** (names merge, digits misread). Render at 300-400 DPI.
- **Isolate the target row.** OCR the whole page gives mixed columns. Find the row band first (search rendered-page OCR for the name/DNI), then crop that band for per-cell work.
- **Use the page's own vertical grid lines as column boundaries.** Detect dark-column x positions (numpy: `arr.min(axis=0) < threshold` across the table region, cluster contiguous runs), then OCR each cell between consecutive lines.
- **Cropping too tight can drop the grid** and OCR returns empty. If so, OCR a wider band around the row, or use tesseract TSV (`tsv` config, `--psm 6`) to get per-word coordinates and locate the row by text.
- **Numeric cells**: whitelist chars (`-c tessedit_char_whitelist=0123456789.,`) and try several `--psm` (6, 7, 11) — they disagree, so cross-check totals by column-sum vs. the printed total.
- Embedded images on the page may be just the logo (check size); the table is usually drawn vector text, so rasterize the page, not the embedded images.

## Working command sequence
```bash
# 1. scan text layer, test if it's actually broken
python3 -c "import pymupdf; d=pymupdf.open('f.pdf'); print([p.get_text()[:80] for p in d])"

# 2. rasterize the page(s) that hold the table at high DPI
pdftoppm -png -r 400 -f 7 -l 14 f.pdf pg

# 3. OCR per column cell inside Python (pymupdf render + PIL + tesseract), guided by detected grid lines
```

Cross-check every digit: the final total and the per-apartado columns must agree once; if only OCR can be trusted, state the numbers with the caveat that they come from a scanned document.
