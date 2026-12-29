# Vetting a new inference engine (container or native) against this hardware

Use before pulling a big image or a 50-100 GB model. Order matters: every gate
below is minutes; skipping one costs hours of download.

## 1. Does the engine's device table list our PCI id?

```sh
for c in /sys/class/drm/card[0-9]*; do [ -e "$c/device/vendor" ] || continue; \
  echo "$(basename $c) vendor=$(cat $c/device/vendor) device=$(cat $c/device/device) driver=$(basename $(readlink -f $c/device/driver))"; done
```

Then grep the repo for that id / codename in the setup and device-select files
(`grep -rn -i -E "<devid>|<codename>" sycl/ scripts/ docs/`). An engine that
tables discrete cards usually ships a `vram = f(device_id)` branch; a card absent
from the table falls into a fallback that reads the PCI aperture instead (step 2).
Upstream docs often say it outright: "Not tested by anyone: ... integrated GPUs,
shared-memory planning does not exist". That sentence is the verdict — quote it.

## 2. Read the VRAM the engine will actually see

```sh
cat /sys/class/drm/card0/device/resource   # one line per BAR, hex start/end
```

The third line (index 2, `BAR2`) is what a `pci_bar`-style probe reads as VRAM.
On a discrete card it is the real VRAM; on an **integrated** GPU it is a small
prefetch aperture (e.g. `0x40000000-0x400fffff` = **256 MB**), so the planner
already believes it has a 0.25 GB card and every fit calculation downstream is
wrong in the pessimistic direction. Do not report "fits" from an iGPU aperture
reading — report the aperture, then the RAM the model would have to live in.

## 3. Learn the model size without downloading it

Engines with a launcher usually expose a dry run that prints the download size —
cheapest possible probe, changes nothing:

```sh
docker run --rm <image> <cli> launch --plan --family <f> --model <m>
# -> "model <name> Q4_K_M, 18 GB ... About 19 GB to download"
```

Also ask the CLI for the catalogue by passing a bogus value: `--model nope` prints
the full model list. Then check every entry, not the first: quantized variants of
the same big MoE are all ~58-68 GB, so "pick the small quant" is not an escape.

## 4. Read the engine's memory-tier rules before sizing

Look for the refusal conditions, not the marketing numbers:
- no SSD/host expert tier on a given driver means every expert must be in VRAM
  **or** in the pinned RAM mirror (`<ENGINE>_MIRROR_MIB`), and the engine refuses
  to start when the two do not cover the model;
- a stated minimum card ("a 32 GB card holds IQ1_M") is the real requirement;
- smaller cards "mirror part of the experts in RAM", i.e. system RAM is the budget,
  not VRAM.

Compare against `free -g` **available**, not total, and against the model + draft
size. If it does not fit, that is the final answer; do not start the download.

## 5. Verify the image itself in four cheap steps

```sh
docker run --rm --device /dev/dri <image> <cli> --help          # binary + entrypoint
docker run --rm --device /dev/dri <image> <cli> doctor          # runtime deps
docker run --rm --device /dev/dri <image> <cli> ... --plan      # planner + catalogue
docker run --rm --device /dev/dri -v $PWD/models:/models:ro -e MODEL_PATH=/models \
  <image> <cli> launch ...                                      # real load
```

A runtime image is usually a *runtime* image: `sycl-ls`, `clinfo`, `nvidia-smi`-style
diagnostics may be absent. Get device facts from the host (`/sys/class/drm`, `lspci -k`)
or from a dev image; absence is not a broken image.

## 6. Container needs prepared artifacts, not just weights

Read the container doc's accelerator section before promising anything: engines
that compile kernels per-card often require a *prepared pack* and a draft/adapter
layer made on the host by the native installer, mounted at fixed paths
(`/data/<Product>-data/packs/<model>`, `.../mtp/rt`). Without them the container
starts and exits naming the missing file. So "install the container" and "can it
serve on this card" are two different deliverables — say which one you verified.

## 7. Don't spend an hour on a build that cannot change the verdict

A dev image that compiles the engine is worth it only if the answer to steps 1-4
is still open. When the hardware gate already failed, kill the build: a 13 GB
image at ~1 MB/s is >45 min of bandwidth for a result you will not act on.
`process_manage` waits are clamped (180 s), so don't plan a turn around a long
blocking wait — background it with notify, or decide without it.

## 8. Doc paths and registry quirks

- If `README.md`-adjacent docs 404, try `docs/` first (`docs/DOCKER.md`,
  `docs/INSTALL.md`, `docs/INTEL*.md`); read them via
  `raw.githubusercontent.com/<owner>/<repo>/main/docs/<file>` instead of the HTML
  page, which extracts to almost nothing.
- Public GHCR tags without credentials:
  `curl -s "https://ghcr.io/token?scope=repository:<owner>/<repo>:pull&service=ghcr.io"`
  then `curl -s -H "Authorization: Bearer $TOKEN" https://ghcr.io/v2/<owner>/<repo>/tags/list`.
  Variant builds are tagged `<version>-<variant>` plus `latest-<variant>`; prefer
  the highest version whose variant matches the accelerator.

## 9. CLI runtimes installed with a `curl | bash` installer (runai/Strata-style)

These wrappers look ideal in their landing page and usually are not the engine you
want. Cheap gates, in order:

1. `runai doctor` / `<cli> doctor`-equivalent first: accelerator detected, backend,
   free disk, models dir, API port. `installed-models: 0` is normal on a fresh
   install and tells you the catalog is separate from the weights.
2. Read the **default context** out of `--help` or the docs (these wrappers often
   default to 4096). A runtime that serves 4k cannot replace a production server
   serving 32k+ for a long-prompt pipeline, whatever its tok/s number.
3. Ask whether it can offload experts to RAM (`--n-cpu-moe`-equivalent) and whether
   it does MTP/speculative decoding. A node-llama-cpp wrapper without either will
   be slower than the engine already in production on a MoE, and it will not tell
   you so.
4. Its model pull often fetches only the main `.gguf`: vision repos need the
   `mmproj-*.gguf` (~0.9 GB) and speculative decoding needs the drafter, both
   fetched separately. Check the downloader's file list before promising a
   multimodal or fast setup.
5. Installers drop their runtime behind shims in `~/.bun/bin` / `~/.local/share/pnpm`,
   which non-interactive shells and systemd units never see (bare `<cli>` then
   fails with "requires Bun" or `command not found`). Write
   `~/.local/bin/<cli>` that exports both onto PATH and `exec`s the CLI, then
   verify by absolute path **and** from a non-interactive shell.

Verdict by the number the pipeline needs — tok/s at production context, and whether
the GGUF architecture is supported at all — never by the model card in the catalog.

## Reporting shape

Give the verdict first (viable / viable-but-useless-here / blocked), then the
four measured facts that produced it: device id + driver, VRAM as the engine reads
it, model size + draft layer, and the engine's own refusal condition. Then the
commands that did work, and the path to a runbook file. Offer the long build as an
option; do not run it silently.
