---
name: lapilli-v100-ops
description: Deploy and serve Lapilli (Basalt port) on the V100.
---

# Lapilli (Basalt) on V100

Lapilli = [chris83-dev/lapilli-v100](https://github.com/chris83-dev/lapilli-v100), MIT, a port of
[Basalt](https://github.com/jesdga95/basalt) (targets Blackwell sm_120) to Volta **sm_70**. One
`basalt` binary runs several model families on V100; serves OpenAI + Anthropic APIs and a chat
page at `/` with a live monitor. When to use: install/update Lapilli on Khazad-dum, build its
engine, download or verify its `.basalt` model packs, serve a model.

## When to Use

Install or update Lapilli on the V100 host (Khazad-dum); build its engine from source;
download or verify its `.basalt` model packs; serve a model; diagnose a failing start.

## Only Windows in releases -> Linux means building

The GitHub **releases only publish Windows `.zip`** (`lapilli-v100-v<ver>-v100.1-windows-x64.zip`);
no CUDA libs inside, needs driver for CUDA 12.6 + Python 3.10+.
On Linux the community runs it in Docker by **building from source** (CUDA 12.6.3 container),
so there is no prebuilt Linux artifact to grab. Clone the repo and build; there is no
`ninfer-build`-style long-lived container for it.

## Build (Dockerfile in the repo, already V100-ready)

The repo ships its own `Dockerfile` — copy it, do NOT hand-roll one:

- Multi-stage `nvidia/cuda:${CUDA_TAG}-devel-ubuntu24.04` -> `-runtime-ubuntu24.04`.
- Builder runs `cmake -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=all -DCMAKE_CUDA_ARCHITECTURES=70
  && cmake --build build -j"$(nproc)"` then `python3 -m venv .venv && pip install -r requirements.txt`.
  **Compiling needs no GPU** (nothing runs CUDA during build), so it does not contend with the
  V100: a build can run while ninfer serves.
- Final stage: `ENV HOME=/data`, `ENTRYPOINT ["basalt","serve","--config","/data/basalt_config.json","--host","0.0.0.0"]`, `EXPOSE 8080`.
- Mounts (deploy): `/data` = basalt_config.json (v2) + per-model `~/.cache/basalt`; `/models` = the `.basalt` files.
- The image layout mirrors the release tree (bin/, serve/, tools/, data/, .venv/ under one top dir) and
  the venv's scripts name that dir **absolutely**, so the top dir must stay the same path in both stages.

```bash
cd /mnt/data/modelos/lapilli-src   # shallow clone of the repo
# default base is CUDA 12.6.3 defensa; re-use an already-local base image to skip a download:
docker build --build-arg CUDA_TAG=12.8.1 -t lapilli-v100:<version> .
```

Note: `nvidia/cuda:12.8.1-devel-ubuntu24.04` is often already pulled for other builds on this
host — pass `--build-arg CUDA_TAG=12.8.1` to reuse it instead of pulling 12.6.3. The community
built and tested with CUDA 12.8.

## Packs: engine-specific format, one-V100 vs two-V100

**`.ninfer` packs are NOT loadable by Lapilli**, and a `.basalt` pack is not loadable by ninfer —
model artifacts are engine-format specific. Point Lapilli at `.../lapilli-models/` filled with
`.basalt` packs, not at `/mnt/data/modelos/ninfer`.

Models that are **single-file downloads** but do NOT all run on this V100 — packs carrying FP8
matrices fail at load (see Pitfalls: V100 needs IQ-quantized packs):

| model | pack | size | repo path on HF | corre en V100 32G |
|---|---|---|---|---|
| Qwen3.8-27B (dense) | QUASAR-NVFP4 | ~21 GB | `jesdga/Qwen3.8-27B-Basalt` | ❌ (window_gemm FP8) |
| Inkling 2 Mini (MoE) | NVFP4-DQ8 | ~19.7 GB | `jesdga/Inkling-2-Mini-Basalt` | ❌ |
| Gemma 4 26B A4B (MoE) | NVFP4-F8 | ~20 GB | `jesdga/Gemma-4-Basalt` | ❌ |

Flash-Next (MoE, the flagship) **can run on a single 32 GB V100** via expert-offload
community-validated on 1×V100 PCIe with `UD-IQ3_XXS` (~87.6 GB; flags `--kv int8`
`--mmap-experts` `--resident-experts` and ~38 GiB free host RAM — see docs/community/v100-16gb-linux.md).
The **`GSQ-RCO-IQ3_S` v2 pack no longer exists as a single-file download** (it was a local v0.4
conversion from GGUF); the current repo `jesdga/Qwen3.8-Flash-Next-Basalt` ships only `UD-*` v2 packs
(`UD-IQ1_S` 70 GB, `UD-IQ2_XS` 80 GB, `UD-IQ3_XXS` ~87.6 GB, `UD-Q4_K_XL` 115 GB...).
Hy4-flash, DeepSeek Coder, Tinfield-1 still need two V100s.

Fetch the direct `.../<rev>/<name>.basalt` resolve links from the README (or the page's Models
tab) rather than grepping — links include revision hashes. ~65 GB for the three single-card
packs; `hf download`/`wget -c` each in parallel to separate files. This host mounts the model dir
under `/mnt/data/modelos/lapilli-models/` — do not use `/mnt/data/models` (does not exist);
the user's `/models` maps to `/mnt/data/modelos`.

### DaisyRose-27B: convert locally, do not expect a one-file pack

There is **no single `.basalt` download** for DaisyRose-27B — its pack (23,749,973,433 bytes) is
**built locally in ~2 min** with `tools/convert/convert.py` from two HF downloads (checkpoint +
drafter). Needs the repo's `.venv` (created by the build) and the GPU, so run the conversion
after the Docker build finishes:

```bash
cd /mnt/data/modelos/lapilli-models
hf download RadixArk/DaisyRose-27B-NVFP4 --revision d7a485994f1cc0c756efb9f157a9842b2df703fc --local-dir checkpoints/daisyrose-nvfp4
hf download z-lab/Qwen3.8-27B-DFlash2 --revision 50307d4c4cde6860d4eee73e2547cd786fe8e8a4 --local-dir checkpoints/dflash2
# on the build image / .venv: .venv/bin/python tools/convert/convert.py \
#   --checkpoint checkpoints/daisyrose-nvfp4 --drafter checkpoints/dflash2 \
#   --name "DaisyRose-27B NVFP4" --out models/DaisyRose-27B-NVFP4.basalt
```

It uses the 27B's DFlash2 drafter. **On this V100 the converted pack does NOT load** — it is an
FP8/Gated-DeltaNet dense pack, and the dense `f8_to_q8` downgrade does not cover that path, so
`convert.py` succeeds (~22 GiB in ~2 min) but `basalt serve` fails with the same
`window gemm: occupancy: no kernel image` as the other NVFP4 packs. Do not expect DaisyRose to
serve on Volta from the local conversion; treat it like the other NVFP4 single-download packs
discarded at the Pitfalls section.

## Serve on Volta

- Peer-to-peer GPU copies are **off by default on Volta** (returned wrong data on the test rig);
  multi-card copies go through the host. `BASALT_PEER_NO_P2P=0` re-enables peer access at your
  own risk — leave default off.
- Config is `basalt_config.json` v2 in `/data`; `tools/migrations/config_v1_to_v2.py` converts an older file.

  The working `docker-compose.yml` (CDI GPU syntax) and the v2 config, plus the health/bench
  endpoints, are in `references/stack-compose-config.md`.
- Verify with real traffic (OpenAI-compatible `/v1/chat/completions`), not just with the serve page.
- On this host the V100 is shared with ninfer (`:8090`) which keeps ~22 GB resident: check
  `nvidia-smi` VRAM before loading a Lapilli model — a 21 GB pack will not coexist with a loaded ninfer
  model. The build itself is safe to run alongside ninfer (needs no GPU); loading a model is not.

## Rendimiento en este host (V100 + Core Ultra 9 285H móvil)

Flash-Next IQ3_XXS mide, en servicio continuo, **~24-28 tok/s decode** (batería limpia: corto 28,
largo 26, código 24; hit de expertos 94-96%, pcie 0%) — muy por debajo de los 100+ tok/s del README
del repo. Los **40-53 tok/s aislados eran runs singulares en caliente y sobreestiman el servicio real**
(una petición a la vez descarga/reordena expertos entre runs). Thinking medium == off (~no penaliza);
tool-calling nativo OK (emit `{"city":"Valencia"}`). No confundas la causa:
- **NO es la CPU.** El core móvil 285H (powersave, ~2 GHz) se sospechó primero, pero cambiarlo a
  `performance` (4-5 GHz) **empeoró** los números (28-34 vs 40 tok/s) y no hay throttle térmico de
  GPU (1380 MHz, ~127 W, 57 °C tope). ildargiv, con Ryzen 5600G sin AVX-512, sacó 70 tok/s en una
  V100 de 16 GB con el MISMO pack — la CPU móvil no es el factor decisivo.
- **El techo real es el Flash-Next MoE con expertos en RAM** (37.5 GB, pool 14) en una sola V100.
  Los ~40-50 tok/s son el límite de este motor+modelo en tu tarjeta, no un error de config.
- El warmup en frío da cifras ridículas (2-3 tok/s, TTFT 60 s): hacer 2 warmups + 2 mediciones por
  caso y reportar la mediana, no un run aislado (una serie de runs mezcla warm/cold y castiga la
  caché de expertos; el serve log `s1 done pp=... tg=... hit=` es la referencia fiable).
- **Los lookups de expertos a 0 del dashboard en reposo son normales** — solo hay lookups durante
  la generación; la señal correcta es el `hit=`/`tg=` del serve log, no el contador en reposo.

## Publicar resultados (convención v100-benchmarks-<motor>)

Los benchmarks de un motor en la V100 se publican en un repo dedicado
`github.com/xukrutdonut/v100-benchmarks-<motor>` (público): README con hardware/entorno, tabla
de packs que NO cargan (y por qué), resultados con método, veredicto frente a ninfer, y los scripts
reproducibles. Ya existe `...-jimmymax-ashalliants-1catvllm` y `...-lapilli`. Mantener el MISMO
formato de README entre repos (estructura hardware → hallazgo → resultados → veredicto → reproducir).
Al terminar benchmark + ajuste, subir automáticamente (el usuario espera push sin preguntar).

## Conectar Hermes a Lapilli (provider OpenAI-compatible)

Lapilli expone `/v1` OpenAI sin clave (abierto en :8080). Para usarlo como backend de Hermes sin
cambiar el modelo por defecto, añade un provider y un alias con `hermes config set`:
```bash
hermes config set providers.lapilli-v100.api http://127.0.0.1:8080/v1
hermes config set providers.lapilli-v100.models '["Qwen3.8-Fn-IQ3_XXS"]'
hermes config set providers.lapilli-v100.discover_models true
hermes config set model.aliases.lapilli.provider lapilli-v100
hermes config set model.aliases.lapilli.base_url http://127.0.0.1:8080/v1
hermes config set model.aliases.lapilli.model Qwen3.8-Fn-IQ3_XXS
# (api_key vacío: Lapilli no requiere auth)
```
Verifica con `hermes chat -m lapilli -q "..."`. A ~40 tok/s sirve para chats y tool-calling
sencillos, no para agentes de muchas llamadas (Hermes de lado es cuello). El alias no toca el
modelo por defecto (ninfer :8090).

## Pitfalls

- **V100 exige packs cuantizados IQ, no NVFP4-F8 dense — VERIFICADO EMPÍRICAMENTE.** Los packs
  NVFP4/QUASAR-F8 NO cargan (Qwen3.8-27B, Inkling, Gemma y DaisyRose dan todos
  `window gemm: occupancy: no kernel image is available for the device` — la window_gemm FP8 no
  tiene kernel sm_70). Solo el pack IQ3_XXS del Flash-Next cargó. En V100 sirve solo lo cuantizado
  `IQ3_*/IQ*`: más vale bajar la variante IQ de un modelo que la NVFP4 "single-card". Medido
  (2026-12-01): Flash-Next IQ3_XXS ~40-42 tok/s decode con ninfer parado (37.5 GB RAM expertos,
  pool 14).
- **Rendimiento: mide antes de culpar a un componente.** Al ver un log "this CPU has no AVX-512"
  y un decode flojo, NO concluyas que la CPU es el cuello — cambia el governor a `performance` y
  re-mide, o busca en tu propio homelab un dato contrario (misma tarjeta/mismo pack, otra CPU sin
  AVX-512, rinde mejor). El SÍNTOMA "0 lookups expertos/s" en el dashboard puede ser solo reposo.
  El cuello real puede ser la propia arquitectura MoE con expertos en RAM en una sola tarjeta,
  y ninguna config extra lo sube. (Ver sección de rendimiento arriba.)
- **Coexistence VRAM en una tarjeta:** ninfer :8090 mantiene ~22 GiB residentes con su 35B cargado;
  un modelo Lapilli de ~19-21 GiB no coexiste (OOM en planning). El bench debe parar ninfer antes y
  reanudarlo tras medir Lapilli — el orchestrate.sh hace esto con `docker stop/start ninfer-serve-asha`.
- **Do not pipe a long Docker build through `tail`/`head` when you still need progress.**
  `docker build ... | tail -40` buffers all output until the build exits, so mid-build there is
  nothing to read — and the user will ask how long it has left. Run the build plain (or `>` to a
  log) and check progress via `docker stats` / buildkit output instead.
- **RAM readout is a snapshot, not a verdict.** Before concluding "not enough RAM to build" and
  proposing to pause production, look at `MemAvailable` (which counts reclaimable page cache), not
  a single low `free` figure, and re-check — see homelab-inference-mesh. Builds themselves rarely
  need that RAM freed.
- **The image's ENTRYPOINT is `basalt serve`**, so `docker run ... image bash -c ...` will NOT run your
  command — it fails with `cannot open /data/basalt_config.json`. For maintenance (e.g. the DaisyRose
  conversion) pass `--entrypoint bash` and then `-c '<cmd>'`.
- **For the large xet-backed packs (Flash-Next, >70 GB) use `hf download <repo> <file> --local-dir .`
  instead of `wget -c`.** The direct `resolve/main/...` URL for those gives transient `000`/0-byte
  results with wget/curl; `hf download` handles the xet transfer + resume. The smaller `.basalt`
  packs download fine with `wget -c`.
- **Do not run `convert.py` for DaisyRose until the checkpoint downloads are truly done.** While
  `hf download` is mid-transfer it leaves shards as `.incomplete` under `checkpoints/<name>/.cache/huggingface/download/`;
  `du -sh` counts those partials, so a `7.3G` folder can still fail the converter with
  `no model-NNNNN-of-NNNNN.safetensors shards`. Gate the conversion on "no `*.incomplete` newer than
  ~30 min" in both the checkpoint and drafter dirs (that exact guard is in `lapilli-orchestrate.sh`).
