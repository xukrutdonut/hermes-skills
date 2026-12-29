# NInfer V100 forks — what exists, what is portable

Production build we run: `JimmyMax/ninfer-v100` (`~/produccion/ninfer-v100`, single V100 sm_70,
router mode, NVFP4 loader support, and `--expert-residency host|disk`). Known forks for our
hardware (1x V100 32GB):

| fork | feature | applies to us? |
|---|---|---|
| `JimmyMax/ninfer-v100` (default branch `main`) | **current prod** (`~/produccion/ninfer-v100`); single-V100 sm_70, CUDA 12.8 `-DCMAKE_CUDA_ARCHITECTURES=70`, Volta QPN, flash-attn prefill, NVFP4 support, `--expert-residency host|disk`, `--expert-dma-share`, `--expert-profile`, n-gram table | yes — active production runtime; runs native `.ninfer` artifacts and optional host/disk offload |
| `geoffwatts/ninfer-v100` | upstream reference; MTP/DFlash2, int8 KV, optimized proposal head (`--lm-head-draft`), no expert offload | reference only (superseded in prod by `JimmyMax/ninfer-v100`) |
| `tuxKOH/ninfer-v100xN` | TP2/TP4 packed-batch multi-GPU (2-4 V100 16GB), `--volta-long-attention` / `--volta-fast-decode`, QUASAR v3, hot RAM unload, `--vision-device cpu` | only the sm70 decode-kernel rewrite (+38% claimed decode on 2x V100) is portable to a single 32GB card; TP paths and the volta flags do not exist in our build. Numbers came from a sparse README fetch — re-verify the repo before porting anything |
| `b-iurea/ninfer-v100-turbo` | FP16 activation staging in QPN (~+18% synthetic decode) | portable optimization candidate, needs porting |
| `ashalliants/ninfer-3090` (default branch `master`) | **serves Inkling-2-Mini on the V100** (also Qwen3.8-27B / Flash-Next); prebuilt V100 release, no compile needed | yes — tested working (see below); keep CONTAINER NAME by repo so engine vs build are not confused |
| `drcain1/ninfer-volta` (default branch `volta`) | port nativo Volta (`sm_70`) de upstream `Neroued/ninfer` (sync hasta `06013e64`): kernels NVFP4/HMMA propios para Qwen4-35B-A3B e Inkling-2-Mini, prefill/decode optimizados, `.ninfer` upstream v3 directos; **sin releases, solo tags** → compilar | candidato a evaluar; receta y flags en `references/ninfer-volta-v100.md`. **Sin loop adapter** en ninguna rama |
| `mizuno1982/ninfer-volta` (default branch `main`) | fork **Volta-only de NInfer-all** (sm_70, Qwen4-35B-A3B primero): imagen `ghcr.io/mizuno1982/ninfer-volta:<tag>`, releases `vX.Y.Z`, loop adapter (`docs/looped-qwen4.md`, `configs/looped-*.ini`), monitor `/monitor`, técnicas Volta opt-in de `tuxKOH/ninfer-v100xN` | la vía corta para probar loop en Volta sin portarlo; detalle en `references/qwen4-ninfer-all.md` |

Descubrir forks y soporte de features sin clonar: `gh search repos <nombre> --sort updated`,
`gh api repos/<org>/<repo>/forks?sort=newest` (fecha de push por fork) y
`gh api repos/<org>/<repo>/git/trees/HEAD?recursive=1 --jq '.tree[].path' | grep -i <feature>`.
`gh search prs` solo acepta `--state open|closed`.

### ashalliants/ninfer-3090 = the fork that actually serves Inkling (tested 2026-11-28)

The JimmyMax fork DOES NOT load any Inkling artifact, rebuilt or not (see Inkling pitfalls in
SKILL.md). The working V100 path is `ashalliants/ninfer-3090`: its GitHub release ships a
**prebuilt V100 tarball** (`ninfer-v100-linux-x64-<ver>.tar.gz`, ~343 MB, binaries
`ninfer`/`ninfer-serve`/`ninfer_bench` + `run-v100.sh`), so no compilation. Use its own artifact
`Warlaxz/Inkling-2-Mini-NInfer-V100/inkling2-mini-q8.ninfer` (v3, ~23 GB) — NOT the WaveCut
APEX-v3 (that one fails in THIS fork too with `dspark/fuse`).

```bash
# runtime image: base devel + apt ffmpeg/libcurl RUNTIME libs (same ones the engine links at
# runtime: libavformat.so.60 libavcodec.so.60 libavutil.so.58 libswscale.so.7 libcurl.so.4)
docker commit <cont-with-libs> <tag> && docker run -d --name ninfer-serve-<repo>-v<ver> \
  --device nvidia.com/gpu=all --network host --ipc host \
  -v <tarball-dir>:/asha -v /mnt/data/modelos/ninfer:/models \
  <tag> /asha/ninfer-serve /models/inkling2-mini-q8.ninfer --max-context 4096 --port 8091
```

- **Serve in SERVER mode, not single-shot `--prompt`**: the CLI one-shot form errors with
  `Inkling-2 keeps its context cache on the device: no state slots or host cache options`. The
  server auto-manages device state slots; do NOT pass `--device-state-slots` explicitly (forcing
  it made startup FATAL too). Stock `ninfer-serve <model> --port N` works.
- Home the serve in `--network host`, so bind 127.0.0.1 by default (no `--host 0.0.0.0` needed for
  local-only consumption). `docker commit` freezes the apt libs into an image BEFORE
  `docker run` — recreating from a plain base devel image loses them.
- **It is a thinking model**: `reasoning_content` precedes the answer, so a tight `max_tokens`
  (e.g. 64) exhausts the budget reasoning and returns empty `content`. Budget generously (300-400)
  to let it close the loop; verified finishing `content: 'Tokio'` (1 s, real Spanish).
- Verify by coherence, not just `/v1/models` list: load takes ~2 min (21.3 GiB at ~500-960 MiB/s),
  start with a `/health`/engine-ready wait, then ask a question and read the actual `content`.

The V100 is single-card: `ninfer-serve-ashalliants-v0.21.0` (:8091, 21.3 GiB resident) and the
prod JimmyMax router (:8090) AND MusicGen all compete for the same 32 GiB — only one live at a time.

## Headline numbers vs real text

Fork READMEs (and the author's Reddit posts) headline synthetic deterministic-continuation
corpora: pp2048+tg256 Engine runs, CUDA Graphs, KV int8, `--spec mtp --draft-tokens 1
--lm-head-draft`, ~99% MTP acceptance -> 218-230 decode tok/s. Never treat as a real-text rate;
the author's own honest sweep (varied non-gamed contexts) lands 68-93 tok/s for the 27B nvfp4 on a
single V100 32GB, matching what our CLI reproduces. K (draft tokens) best points on real text:
MTP K=3 (or K=5-6 on repetitive contexts), DFlash2 K=7 a few % behind MTP5.

## Reading Reddit threads (they block curl AND the browser)

Reddit returns 403/blocked to curl, r.jina.ai, redlib mirrors and the automation browser. Working
read-only path — the Arctic-Shift API (no auth):

```bash
# post body
curl -s "https://arctic-shift.photon-reddit.com/api/posts/ids?ids=<id>"
# comments (up to 100 per page)
curl -s "https://arctic-shift.photon-reddit.com/api/comments/search?link_id=<id>&limit=100"
```

Use for tech-post comment threads where the author publishes honest corrections in the comments
(here: the author's own non-gamed context sweep is a top comment, not in the post).

## Building a CUTLASS-based fork from scratch in the CUDA devel image

`nvidia/cuda:12.8.1-devel-ubuntu24.04` ships NO build tooling. Before `cmake`:

```bash
apt-get update -qq && apt-get install -y -qq cmake git make python3 pkg-config
```

(each missing piece fails the configure step in order: git for FetchContent, python3 for CUTLASS,
pkg-config for Dependencies.cmake, then libavformat-dev libavcodec-dev libavutil-dev
libswscale-dev (vision decode) and libcurl4-openssl-dev (>=7.85, product support) — install all
in ONE apt line, not one retry per package); run as `docker run --rm -v <src>:/jimmy <image>
bash -c '...'` and expect the bind-mounted build dir to end up ROOT-owned on the host (clean it
with sudo). Do NOT pass -DCMAKE_MAKE_PROGRAM to force ninja onto a FetchContent subproject
configured with the default Makefile generator - the sub-project spawns the base generator and
dies on "ninja -f Makefile". Write configure+build output to a LOG FILE inside the mount (not
pipe filters) — pipes swallow the real error and the exit code alone never says which dep.

## Flash-Next offload as a Strata replacement — decide by benchmark

Qwen3.8-Flash-Next-GSQ-RCO-Q2_0 (HF `WaveCut/...-Q2_0-NInfer-v3`, 40.7 GiB + shared n-gram table (REQUIRED separate artifact — see below): sha256-verify against the repo's own SHA256SUMS, then bench MTP K=3, 8192 ctx, experts
in pinned host RAM (`--ulimit memlock=-1`) with the SAME real-prompt protocol as the in-VRAM
sweeps, and compare against Strata's measured IQ3_S-offload decode (54.7-81 tok/s, cache
99.5%+). Replace Strata only if the fork wins; otherwise neither runs concurrently — the offload
artifact takes ~38 GiB of pinned RAM, so stop one before starting the other.

The n-gram table is a REQUIRED SEPARATE artifact, not metadata inside the model: load fails with
"the model's n-gram table (sha256 ...) is stored separately; pass its table artifact with
--ngram-table PATH". Download `WaveCut/Qwen3.8-Flash-Next-ngram-table-NInfer-v3` file
`Qwen3.8-Flash-Next-ngram-table-IQ4_NL-ninfer-v3.ninfer` (shared by every Flash-Next release) and
pass `--ngram-table <path>`; `--no-ngram-table` is experimental and badly degrades output.

Working fork setup (local): source `~/produccion/ninfer-v100`, binaries in `build/apps` (ninfer,
ninfer-serve, ninfer-calibrate, ninfer-ngram-profile, ninfer-perplexity). Runtime image
`ninfer-v100:bench` (and registry `ninfer-v100:1.7.2-sm70`) = nvidia/cuda:12.8.1-runtime-ubuntu24.04 + apt ffmpeg/libcurl RUNTIME libs
+ `COPY appbin /build/apps` — copy `build/apps` to `appbin/` first: the repo .dockerignore
excludes `build`, so COPY on it fails with "/build: not found". Bench command:

```bash
docker run --rm --device nvidia.com/gpu=all --ulimit memlock=-1 \
  -v ~/produccion/ninfer-v100/models:/models ninfer-v100:bench \
  bash -c '/build/apps/ninfer /models/<flash-next>.ninfer --ngram-table /models/<ngram-table>.ninfer \
  --prompt "..." --max-context 8192 --max-new 128 --greedy --kv-dtype int8 \
  --spec mtp --draft-tokens 3 --expert-residency host'
```

Comparability check before adopting a fork number: the fork's per-config tables (`docs/performance.md`, "IQ3_S/Q2_0 on one V100") use the code-corpus protocol (512-tok prompt, 128 gen, MTP K=3, int8 KV, 8192 ctx) — comparable to our CLI sweeps, NOT the 218-tok-style gamed ceiling.

## Measured verdict (real Spanish prompt, V100, fork freshly compiled)

Q2_0 `--expert-residency host` int8 KV MTP-3 ctx-8192:

| request | decode |
|---|---:|
| CLI, single shot (cold expert cache, 86.8% hits, 28 GB of miss transfers) | 18.4 tok/s |
| serve mode, request 2 (warm, 92% turn-closure cache, TTFT 109 ms) | 58.8 tok/s |
| serve mode, request 4 (steady) | **65.6 tok/s** (TTFT 42 ms, prefill 122) |

The fork's 69.6 reproduces — but ONLY with a warmed expert cache. A single cold CLI run reports
~1/3 the real steady rate: never quote the first request; use ninfer-serve and ≥2 identical
requests, taking the last. Verdict vs Strata: comparable steady decode to Strata's IQ3_S offload
(54.7 sustained), worse quantization (2.4 vs 3.5 bits) and only 8k ctx in our RAM — do not delete
Strata for it. RAM hosts ONE expert stack at a time (~65 of 91 GB); 35B-in-VRAM + any offloaded
MoE is impossible (29 GB VRAM weights + 25.3 GB expert cache > 24 GB ECC'd V100).

## Pitfalls when benching via fork ninfer-serve in a container

- The engine binds `--host 127.0.0.1` by default and the bench container has NO curl/wget: pass
  `--host 0.0.0.0` AND `-p <p>:<p>` on docker run, then drive requests from the host with python
  or curl. `/dev/tcp` probes fail — the runtime image has bash but this path was not reachable;
  don't burn retries, just publish the port.
- The server starts LISTENING before the model finishes loading and `/health` answers during
  load; requests sent then get `model_loading` errors. Wait for the log line
  `engine ready | ... | total Xm` in the server log, not for a health probe.
- Weights read at ~370 MiB/s from the SATA SSD; engine ready in ~1m45 for Q2_0+table.
- Capture benchmark output by REDIRECTION to a file on the bind mount (`> /models/bench.log`),
  then read it whole: `tail -25` cut off the perf lines and a grep pre-filter returned empty
  (the fork prints metrics in lines the filter didn't match), wasting a full re-load.