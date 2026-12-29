# Downloading GGUF for LM Studio: aria2c, not `hf download`

Measured on Khazad-dum (2026-11): `hf download` (huggingface_hub, no hf_transfer) sustains **~0.8 MB/s** and can stall to 0 KB/s mid-file; `lms get <hf-file-url>` is ~11 MB/s; `aria2c -x16 -s16 -k5M --file-allocation=none --continue=true` on the same `/resolve/main/...` URL gives **~9-10 MB/s aggregate**, resumable and scriptable — use it for anything above a couple of GB:

```bash
cd ~/.lmstudio/models/<owner>/<repo>
aria2c -x16 -s16 -k5M --file-allocation=none --continue=true \
  -o model.gguf "https://huggingface.co/<owner>/<repo>/resolve/main/model.gguf"
```

- Write straight into `~/.lmstudio/models/<owner>/<repo>/<file>.gguf`: LM Studio indexes a bare GGUF dropped there (`lms ls` then lists it), no `lms import` needed.
- `lms get <owner>/<repo>@<QUANT>` only resolves **LM Studio Hub artifact names**, not HF repos — `unsloth/qwen3.5-4b-gguf@Q4_K_M` fails with "artifact does not exist". Use `lms get` for Hub artifacts and for **gated** repos (Gemma and friends), which HF refuses without a token; for everything else use the aria2c form above.
- A killed `lms get` leaves `downloading_<file>.part` and may also pull a useless `mmproj-F32.gguf`; delete the directory and re-download with aria2c rather than trusting the .part to resume.
- `hf auth whoami` → `Not logged in` is enough to know public repos work and gated ones will not; check before promising a Gemma/Llama download.
- **Fallback when aria2c is not installed: resumable single-stream curl.**
  `curl -L -C - --retry 20 --retry-all-errors --retry-delay 5 -o <file>.part "https://huggingface.co/<owner>/<repo>/resolve/main/<file>"`
  reattaches to whatever `.part` already exists, survives 429s/connection drops, and
  prints a transfer table every interval you can parse for MB/s. Rename to `.gguf`
  only when `stat -c%s` equals the size the repo API reports.
- **Size the pull from the API, not from blogs or model cards.**
  `curl -s "https://huggingface.co/api/models/<owner>/<repo>?blobs=true"` lists every
  file with its real `size`. Third-party tables are wrong often enough to matter
  (one 35B-A3B advertised as 18.4 GB is 21.2 GB in the repo), and the difference is
  the whole point of the comparison you are making.
- **A vision GGUF is two files:** `*-<quant>.gguf` plus `mmproj-*.gguf` (~0.9 GB).
  Downloaders that pull "the model" (installer scripts, some GUIs) skip the
  projector and leave an image model that cannot see.
- **Concurrent pulls share ONE uplink — per-file ETAs are fiction.** Sum the bytes
  gained across all `.part` files over a fixed interval to get the aggregate, divide
  the total remaining bytes by it, and quote one ETA for the set. Three 20 GB files at
  "5 MB/s each" is a saturated line, not three independent transfers; measuring one
  file alone makes you promise times you cannot keep.
- **Do not babysit a multi-hour pull in the foreground.** Launch it detached
  (`setsid nohup curl ... > ~/dl.log 2>&1 &` or a background job with notify) and
  pair it with a watcher loop that samples `stat -c%s` on each `.part`, prints
  bytes / MB-per-s / ETA, exits when every file reaches its expected byte count, and
  otherwise prints a TIMEOUT line — the turn ends and the completion arrives as a
  notification instead of a poll every few minutes.
- **Check the engine knows the GGUF architecture before pulling 20+ GB.**
  `strings <engine>/libllama.so | grep -oE 'llama_model_[a-z0-9_]+' | sort -u` in the
  runtime you will actually serve with (pack backend dir, or your self-built
  `build-sm70/bin`). A brand-new arch often needs the newest official pack, not the
  older commit your custom engine was built from; a 25 GB download the engine cannot
  load is pure waste.

