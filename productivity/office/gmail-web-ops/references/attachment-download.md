# Bulk attachment download from Gmail (CDP)

Collect every attachment of a sender class (invoices, receipts, statements) into per-sender folders, resumable and verifiable. Pairs with the verified-search rules in SKILL.md («Searching»).

## Setup

- Attach to the signed-in Chrome per `references/chrome-cdp-attach.md`. Keep ONE reusable helper module in scratch (connect / find tab / attach / eval / send) and rebuild it in a single self-contained cell whenever the `execute_code` kernel is reaped.
- `Page.setDownloadBehavior(behavior="allow", downloadPath=<scratch dir>, eventsEnabled=True)` on the Gmail session. Never trust the download event: poll the folder for new files. Chrome writes `<name>.crdownload` while transferring and renames on completion — treat the final filename's appearance as done; if only a `.crdownload` exists, keep waiting.
- Spanish UI: an opened message's attachment buttons are `[aria-label*="escargar el archivo adjunto" i]` (the `i` flag matters — the label starts with capital «Descargar»); the aria-label is `Descargar el archivo adjunto <filename>` → parse the filename from it and filter by extension before clicking. Attachment presence is invisible in list rows — rely on the `has:attachment` operator for inventory and on the opened message for downloading.
- If clicks stop landing, check the SKILL.md visibility gate (window `windowState == "normal"`); `Target.activateTarget` + `Page.bringToFront` restore `Input.dispatchMouseEvent` delivery on background tabs.

## Per-thread flow

1. Run a VERIFIED search for the thread's window (SKILL.md «Searching»: box value intact + all row dates in range). Record which query found the thread — you need it to reopen the thread.
2. Locate the row via its `[data-thread-id]` attribute (the extractor script returns it as `tid`). `scrollIntoView({block:'center'})`, re-read `getBoundingClientRect()` AFTER scrolling, then click: real `Input.dispatchMouseEvent` at the row center (mouseMoved → mousePressed → mouseReleased) or `row.click()` — both work on list rows; the Gmail-toolbar exception (triage step 6) does not apply here. Wait until `.a3s` (message body) appears (~10 s).
3. For each attachment button: scrollIntoView first (buttons outside the viewport never receive dispatched clicks), re-read the rect, click, poll the download folder up to ~20 s for the new file.
4. Return to the list with `history.back()` (the SPA restores the search results); if rows don't come back, re-navigate to the same search URL.
5. Do NOT open threads via `#all/<numeric thread-id>` — it does not navigate. Open from a search that returns the thread (row click), or via `#search/<query>/<FMfcID>` when you hold the message id.

## Resumability and output

- Checkpoint JSON after EVERY thread: `{done: {tid: [files]}, failed: [{...why}], skipped_no_att: [...], no_pdf: [...]}`. Re-runs skip `done` entries; a killed run resumes where it stopped.
- Write a manifest CSV alongside the files (sender/company, date, subject, file, tid). Rename each file `<YYYY-MM-DD>__<original-name>` into per-sender folders; the date comes from the email date — parse BOTH Spanish Gmail formats: «vie, 12 dic 2025, 14:18» and «19/9/25» (month abbreviations: ene feb mar abr may jun jul ago sep oct nov dic).
- Classification gate when the goal is invoices (not every mail from the sender): subject must match an invoice pattern (e.g. `factura|devoluci`) AND NOT a noise pattern (`informe|consumos|contrato|oferta|domiciliaci|tarifa|incidencia|solicitud|...`); threads found via `has:attachment` whose subject fails the gate are recorded as skipped, not downloaded.

## After the run — completeness check

- Reconcile: downloaded count vs. verified search totals per sender/window; investigate every gap (failed opens, timeouts, threads with no PDF).
- For «all months present» goals, parse the billing period out of each PDF (e.g. pymupdf text extraction) and build a month-coverage matrix. Build it PER SUPPLY POINT (CUPS / contract number from the PDF), not per sender: one sender can deliver several contracts and fuel types (a utility ships electricity AND gas from the same address), and emails landing in an electricity gap window can belong to the other stream — sort multi-contract senders into per-stream subfolders (e.g. `Curenergia/GAS/`).
- Map each invoice's period start/end to the months it covers: billing is often bi-monthly, so one PDF covers two months and a missing email month ≠ a missing billing period — a gap is a month no period covers.
- Before declaring a month missing, run a verified search of the expected notification window (plus `in:spam`; Trash is not indexed) and confirm no invoice email exists. Then report the gap list explicitly — a sender can legitimately miss months (plan changes, interactive-only invoices without email attachments); say which gaps are real vs. expected.
- **Portal fallback for real gaps**: this user keeps utility portal credentials in Vaultwarden — download the missing periods from each company's portal into the same folder structure, update the manifest, and re-run coverage. Gate: a headless/WhatsApp session cannot unlock Bitwarden (`unlock_unavailable`); ask the user to unlock it from an interactive session or the desktop app BEFORE attempting any portal login, and never type the master password yourself.
