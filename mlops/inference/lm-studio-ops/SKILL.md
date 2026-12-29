---
name: lm-studio-ops
description: Use when administering LM Studio or an arm64 GPU node.
category: mlops
---

# LM Studio operations

## MCP server configuration

LM Studio reads MCP servers from `~/.lmstudio/mcp.json` (schema `{"mcpServers": {<name>: {"url": ...}}}`). Write it, then LM Studio syncs automatically without an app restart — verify via `~/.lmstudio/.internal/last-synced-mcp-state.json` and the app's MCP status, not by trusting the write alone.

Before writing any config, probe each endpoint with a JSON-RPC `initialize` POST so the transport in the config is the one the server actually speaks:
- Streamable HTTP servers answer on `/mcp`.
- SSE-bridge servers answer on `/sse`.

Reusing an already-deployed server beats standing up a parallel one. If a container duplicates an endpoint already served another way (e.g. an SSE mirror of a server reachable directly), leave the duplicate out of the config.

## "The model doesn't execute": audit the chat's tool list before blaming the model

When a chat model prints a script to copy-paste (or claims "I have no bash tool") instead of running the command, the cause is the **per-chat plugin selection**, not the model, its thinking mode, or the MCP transport. Prove it from disk before touching anything:

1. Open the newest `~/.lmstudio/conversations/<id>.conversation.json` (by mtime). `plugins` is the list of MCP servers enabled **for that chat** (`["mcp/searxng", "mcp/nano-fs-tools"]`) and `disabledPluginTools` the per-tool opt-outs. There is no global enable: `chat.pinnedPlugins` in `~/.lmstudio/settings.json` is only the default for new chats.
2. Walk `messages[].versions[].steps[]`. `contentBlock` steps hold the model's reasoning and it enumerates the tools it actually received — a CoT line naming the tool it lacks is direct evidence, not a guess. `requestConfirmToolCall` / `toolStatus` steps show the calls that did run and whether the user denied them.
3. Confirm what the server really serves with `scripts/mcp_probe.py <url>` (tools/list) and `scripts/mcp_probe.py <url> <tool> '<json args>'` (tools/call) instead of trusting mcp.json.

Inventory rule — know which server owns the tool before promising it:

| Server | Kind | Tools |
|---|---|---|
| `nano-fs-tools` `:8096/sse` | Docker | plan_*/audit_plan, subagent_task, read/write/edit_file, list_dir, create_dir, delete_file, delete_dir, move_file, file_info — **no shell at all** |
| `openterminal` `:8004/sse` | systemd **user** on the host | `execute_command` + `terminal_*` file ops |
| `searxng` `:8092/sse` | SSE bridge | `search_web` |

The model that "only gives me the output" is being handed a file-and-plan toolkit and nothing else. Enable `openterminal` in that chat (chat → plugin/tools selector) and disable `nano-fs-tools` there.

Do **not** add a shell tool to nano-fs-tools to fix this: it is a container with only Python and `~/workspace` mounted (no bash, no nvidia-smi, `WORKSPACE_DIR=/workspace` remapping `/home/<user>/workspace`), so a shell inside it is a different machine from the host the user means. Execution belongs in `openterminal`, which runs as the host user (verified: `uname -a` returns the real host). If one MCP should do everything, move the file tools next to `execute_command` rather than duplicating shell.

Prompt budget: searxng + nano-fs-tools + openterminal is 26 tools with duplicate file operations (`read_file` vs `terminal_read_file`). A 30B-A3B then answers in prose instead of calling, so enable only the server the task needs. Tool confirmations are `chat.neverAskForToolConfirmation` and `chat.skipToolConfirmationPatterns` (e.g. `"mcp/openterminal:execute_command"`) in `~/.lmstudio/settings.json` — edit with the app closed, it rewrites the file on exit. A chat that already ran with the old tool list stays poisoned; start a new one.

## External / remote OpenAI-compatible providers

Do not claim LM Studio's Developer tab can register arbitrary external OpenAI-compatible services. Official docs describe Developer as a server that exposes LM Studio's local models and APIs, and OpenAI compatibility is for clients calling LM Studio. LM Link is specifically for accessing models on another linked LM Studio device, not a generic OVMS endpoint. Current official docs do not document adding arbitrary OpenAI-compatible providers to the desktop app. If the user cannot find such an option, acknowledge this rather than sending them to a nonexistent dialog. For OVMS, configure an OpenAI-compatible client that supports a custom base URL; verify OVMS's endpoint and model id first.

## LM Link on a headless node (lmlink)

**LM Link (`lms link`, framework extension `lmlink-connector-<os>-<arch>-<ver>`) only starts once the node is logged into the user's lmstudio.ai account, so a hea**
Detalle completo en `references/lmlink-headless-node.md`.

## Display names with benchmark speeds

The GUI and `lms ls` derive display names from the **GGUF FILE NAME**, not from the `general.name` metadata and not from the cache. Editing `general.name` in the GGUF or `displayName` in `~/.lmstudio/.internal/model-index-cache.json` does not change what is shown — the GUI derives names from the file names (e.g. `rx480-Ministral-8B...gguf` shows as "Rx480 Ministral 8B...").

To label models with measured throughput:

1. Quit LM Studio completely (check `pgrep -f 'lm-stud''io'` — see the process-kill pitfall below) so no process rewrites the cache or holds files.
2. `os.replace()` each `.gguf` to `<Base>-<Quant>_Vulkan-<short>-<long>tps.gguf` (no spaces in file names; the GUI renders hyphens as spaces). Renaming FILES changes nothing for API clients: `modelKey` comes from the directory, so short keys like `qwen3-30b-a3b-instruct-2507` stay valid.
3. Relaunch the app; the index rescans and the new names appear in GUI and `lms ls --json` (displayName now carries the speeds). If names do not refresh, quit the app, rewrite the cache file, and relaunch.
4. Back up first (`cp -a` the cache; model directories are the models — never `rm`, only rename). Cleaning `*.tmp-rename` leftovers: delete only when the source file exists, never unconditionally.

Use the bundled script: `scripts/rename-gguf-files.py` (edit the RENAMES table: dir -> base name + tok/s pair).

Speed attribution rule: only quote tok/s from the backend the user will actually run. Benchmark numbers measured on one backend (Vulkan iGPU, OpenVINO OVMS, llama.cpp SYCL) must never be pasted into a model name or report attributed to a different backend.

## Generator plugins (custom OpenAI-compatible endpoints)

Plugins live in `~/.lmstudio/extensions/plugins/<owner>/<name>/` (`manifest.json` with `owner`/`name`, `package.json`, `.lmstudio/production.js`). The model-selector entry is the identifier `<owner>/<name>` built from manifest + directory.

The directory name must be a valid npm-style slug: lowercase, no spaces, no uppercase, and **no `/`**. A folder like `OPENVINO/Qwen3-30B-... - 26.6 tok/s` is silently ignored — the plugin never shows under "Your Generators", the log stays empty, and only `rmdir`/`shutil.move` fixes it (`mv` fails because `/` splits the path). Slugify to `openvino/qwen3-30b-a3b-instruct-2507-int4-ov` first and confirm it appears before touching anything else.

Renaming the folder or editing `manifest.json` (`displayName` included) can never yield a free-form label such as `OPENVINO - <model> - 26.6 tok/s`. To show that exact text, patch the presentation strings in the renderer bundle `/opt/LM-Studio/resources/app/.webpack/renderer/main_window.js` (sudo): every `children:<var>.identifier}` becomes a conditional that maps this one identifier to the label and falls through to `<var>.identifier`, and the sidebar selector site `void 0!==z?z.identifier:B?.identifier??k("chat:modelLoaderPlaceholder")` gets the same conditional. Run `scripts/label-generator-plugin.py --id <owner>/<name> --label "<text>"` (idempotent, keeps `main_window.js.orig.bak`).

Rules: never change the model id the plugin sends upstream (`value`/`modelKey`) — only display text; back up the bundle before the first patch; the patch is lost on every LM Studio update and must be re-run (the folder slug survives); after relaunch verify the label in both the selector list and the chat header/sidebar, not just one.

## NVIDIA host: "the CUDA runtime is not compatible with your GPU"

**Three different failures are reported under that headline. Rule them out cheapest-first, and never rewrite drivers or runtimes before step 0 comes back clean.**
Detalle completo en `references/cuda-runtime-incompatible.md`.

## Passive Tesla cards: clocks pinned by thermal slowdown

A V100 that answers slowly is usually not misconfigured — it is hot.

- `nvidia-smi --query-gpu=clocks.sm,temperature.gpu,power.draw` read **between** requests reports the idle floor (135 MHz on a V100). That is not the working clock; never quote it as the card's capability.
- Read history instead: `nvidia-smi -q -d CLOCK` → `SM Clock Samples` (avg/max over the last ~3 s), and `nvidia-smi -q -d PERFORMANCE` → `SW Thermal Slowdown` / `SW Power Cap`. A card holding `SW Thermal Slowdown: Active` with 135–950 MHz against a 1380 MHz boost ceiling is thermally capped, not idle.
- Signature on a passive Tesla (no fan header, `fan.speed N/A`): it sits at `GPU Max Operating Temp` (83 °C on a V100 PCIe; slowdown 87 °C, shutdown 90 °C) even at ~40–50 W, delivers CPU-class throughput (0.5B Q4: ~57 tok/s with `-ngl 99` vs ~50 tok/s on CPU, GPU util 97%), and `nvidia-smi -pl <lower>` or `nvidia-smi -lgc <mhz>` do **not** lift the clock — the fix is physical airflow through the card, so say that instead of tuning power limits.
- Benchmark with clocks/temperature sampled *during* generation: `scripts/llama-server-bench.py --runtime <backend dir> --model <gguf>` runs the runtime's own `llama-server` at several `-ngl` values and prints tok/s next to the sampled clocks, so a throttled card and a genuine CPU fallback are distinguishable.

### Proving a cooling fix: soak at 100% load, judge on telemetry

A short bench cannot prove a thermal fix — the pre-fix throttle needed ~43 s of load to saturate, and LM Studio runs finish before that. Soak the card instead:

1. Idle check: `nvidia-smi -q -d PERFORMANCE` must show every throttle reason `Not Active` with counters at `0 us`; non-zero at idle means the card already throttled this boot.
2. `nvcc -O3 -arch=sm_70 -o stress scripts/gpu-max-load-stress.cu -lcublas`, then launch `scripts/gpu-telemetry-sample.sh soak.csv 620 &` followed by `./stress 4096 600 fp64`, both detached (10 minutes in the foreground wastes the turn). Nothing else on the card meanwhile; `llama-bench` runs after, alone.
3. Verdict criteria, all four: 100% of samples at the boost clock, throttle reasons `Not Active`/`0 us` for the whole soak, temperature plateaued well below `GPU Max Operating Temp`, and throughput at the card's known peak (V100 PCIe FP64: 6930-6937 GFLOPS = ~99% of 7.0 TF). GPU util 100% on its own proves nothing.
4. `fp64` DGEMM only reaches ~155 W of the 250 W cap: it validates clocks and die temperature, never the power ceiling. Add `fp32` (TF32 tensor cores) or `mixed` to test TDP, and read `sw_power_cap` / `hw_power_brake_slowdown` in the CSV — a card that holds 1380 MHz at 155 W but drops under tensor-core load is power/VRM-limited, not thermally limited.
5. Sanity-check any throughput collapse against the run average before reporting a clock problem: a per-window rate computed as `flops / window_s` instead of `flops * iters_in_window / window_s` prints ~13 GFLOPS on a healthy 6900 GFLOPS card.

Measured before/after table, the load-mode decision table and the rest of the pitfalls: `references/gpu-thermal-load-validation.md`.

## Two models that must coexist: `unloadPreviousJITModelOnLoad`

Two models loaded side by side (e.g. a 35B for text plus a small VLM for image
work, both served from `:1234`) can silently destroy each other. Symptom: `/v1/models`
lists one model or none, `lms ps` shows nothing while `nvidia-smi` shows 20+ GiB
held by an orphan `llama-server`, `chat` completions come back with the *other*
model's `system_fingerprint`, and the caller loops without progressing.

Root cause lives in `~/.lmstudio/settings.json` under **`developer`** (not at the
top level): `"unloadPreviousJITModelOnLoad": true` plus `"jitModelTTL": {"enabled": true}`.
Any request for a model that is not currently loaded makes LM Studio JIT-load it
and **unload the previous one**, so a client that alternates `chat`/`vision`
throws both out on every request: 15-20 s reload, KV rebuilt, GPU oscillating,
and eventually an engine that is loaded but unregistered (ghost VRAM, all
requests 400/"No models loaded").

Fix (no GUI restart needed, but do restart the server so it rereads the file):

```python
# backup first: cp settings.json settings.json.bak.$(date +%H%M%S)
dev = json.load(open('/home/arkantu/.lmstudio/settings.json'))['developer']
dev['unloadPreviousJITModelOnLoad'] = False
dev['jitModelTTL']['enabled'] = False
```

Then `lms server stop`, kill any orphan (`for p in $(nvidia-smi --query-compute-apps=pid --format=csv,noheader); do kill -9 $p; done`),
`LMS_SERVER_HOST=0.0.0.0 lms server start --port 1234`, and load both models
explicitly **without `--ttl`**. Verify: `lms ps` lists both, `/v1/models` returns
both ids, and one completion per alias returns the expected distinct
`system_fingerprint` — that last check is the only one that proves the routing
is right, because LM Studio happily answers with whichever model is loaded.

A ghost engine (loaded, not listed) keeps working for direct requests by model
name while `lms ps` reports "No models loaded"; `nvidia-smi --query-compute-apps`
is the tell. Never trust `lms ps` alone here.

## Process-kill pitfall

Never `pkill -f <pattern>` from a shell whose own command line contains that pattern — pgrep matches the invoking shell and kills it, and the job dies with `exit -15` (SIGTERM) looking exactly like the target was at fault. Long, specific patterns are the trap: `pkill -f 'prefill-test.py 5000'` issued inside a script that names the same file, or `pkill -f 'lm-studio'` from a command that mentions it. Split the pattern (`pat='lm-stud''io'; pkill -f "$pat"`), or list matches with `pgrep -f` first and kill each PID after confirming with `ps`. The cheapest form is a bracket class, which the shell passes through literally so your own command line can never match it: `pkill -f '/opt/LM[-]Studio/lm-studio'`.

## Model lifecycle and RAM

The desktop hangs on RAM pressure. Before downloading, deleting, or benchmark-loading a model check `lms ps` and `free -h`, confirm swap is active, and abort if free RAM ≤ model size + 6 GiB.

It also hangs on I/O saturation, not just RAM: a kernel panic on this box traced to the root SSD holding `jbd2/sda2-8` in journal commit with processes stuck in D, while `smartctl -H -A` stayed clean — healthy `free`/`df` is not proof. Treat a freeze as an I/O stall until SMART and dmesg say otherwise, and do not run generation while a multi-GB download writes to the same physical disk; the panic's own evidence is in `journalctl -b -1 -k | grep -E 'Show Blocked State|jbd2| D '`.

`lms ls --json` gives machine-readable keys (`modelKey`) — script against that, not the human table.

`lms ps` is the only view of in-flight work: STATUS flips to `PROCESSINGPROMPT` /
`PROCESSING` while a request is running and back to `IDLE` when it finishes. Read it
**before** stopping anything — `lms unload --all` cancels the in-flight generation and the
client gets an error — and quote it, because "nothing was running" and "I killed your
prompt mid-prefill" are different reports. After the unload,
`nvidia-smi --query-gpu=memory.used` should read a few MiB and `lms ps` answer
`No models are currently loaded.` If a model comes back on its own, something reloads it
on a timer (cron/autoreload script) — pause that first or the unload is undone within
minutes.

## Launchers that call model endpoints

When a serving stack's catalog changes (models pruned/renamed), any local launcher script hardcoding model ids goes stale immediately. After pruning grep the launcher for every removed id, container name, and retired-hardware reference; replace dead-echo error hints with a pointer to the live catalog (`curl localhost:<port>/v1/models`); back up the launcher before editing (`cp -a` with a suffix) and re-verify with `bash -n` plus one deliberate bad-model invocation that must exit non-zero with the clean message.

## Conversation-length plugins (compaction, memory, skills)

LM Studio desktop has NO native context compaction, persistent memory, or agent-skills system for the local chat; cover these with Hub plugins (`lmstudio.ai/<owner>/<name>`), installed via the Hub links:
- Compaction: `alexandreaxell/context-compactor` (summarizes older turns into a consolidated state, keeps recent turns); `rootmonster/context-compressor` (threshold-driven compaction, tool-result capping). Summarization is lossy — not a context-length increase.
- Persistent memory: `khtsly/persistent-memory` (facts/preferences/projects/notes in local SQLite); `attitudejacket/simplememory` (plain markdown file).
- Skills: `khtsly/skills` (scans a skills dir of SKILL.md-style files and injects an available-skills list via a prompt preprocessor). `SKILL.md` skills are only native in Bionic (Settings → Skills), which is a separate product from the local app.

These are third-party prompt-preprocessor plugins: review their code/permissions before installing — they can rewrite prompts and access local data.

### Installing a Hub plugin from source (verified procedure)

1. `lms clone <owner>/<name> <dest>` — clones the plugin source. The Hub page has no install API reachable from search results; the CLI clone is the reliable path.
2. In the clone: `npm install --ignore-scripts` then `npm run build` (plain `tsc`). Some repos instead ship an `install-plugin` npm script that wraps step 3 — either path works.
3. `lms dev --install -y` — installs the built plugin to `~/.lmstudio/extensions/plugins/<owner>/<name>/` and registers it. LM Studio desktop must be running for this step (it is the one requirement; verify the manifest landed under `extensions/plugins/` afterward).
4. Restart LM Studio, then enable the plugin **per chat** in the chat's plugin menu — plugins are not enabled globally and existing chats don't get them.

Khtsly's `skills` plugin specifics: default skills dir is `~/.lmstudio/skills/<skill-name>/SKILL.md` (create it; optional `skill.json` for name/description/tags), settings persist in `~/.lmstudio/plugin-data/lms-skills/settings.json`, and it exposes `run_command`/file-edit tools to the model — only run it with trusted models, and keep tool confirmations on "ask".

`context-compactor` specifics: replaces the prediction loop (relies on experimental `startToolUseSession()` APIs, may break on app updates); disable it for bulk-data analysis chats (summarizing dumps compacts endlessly); compaction is lossy and attachments in the summarized range are dropped.

Pitfall: hub page content is not fetchable directly — the Hub SPA renders only the nav chrome in a headless browser (including `/files/README.md` routes), and the SearXNG web_search backend cannot extract URLs. Gather plugin facts from search-result snippets, the bug tracker mirror, or community indexes instead; do not burn turns re-fetching hub pages.

## Downloading GGUF for LM Studio: aria2c, not `hf download`

**Measured on Khazad-dum (2026-11): `hf download` (huggingface_hub, no hf_transfer) sustains **~0.8 MB/s** and can stall to 0 KB/s mid-file; `lms get <hf-file-url**
Detalle completo en `references/download-gguf-aria2c.md`.

## Modelos en disco externo: flatpak sandbox + symlinks NO indexa

En Khazad-dum LM Studio corre como FLATPAK (`ai.lmstudio.lm-studio`): su home real es
`~/.var/app/ai.lmstudio.lm-studio/.lmstudio/`, y el sandbox NO ve `/mnt/data` por defecto.
Para probar un GGUF que vive en el disco grande:

1. `flatpak override --user ai.lmstudio.lm-studio --filesystem=/mnt/data` — SIN esto el sandbox no
   accede al disco (error silencioso: el modelo simplemente no aparece). El override se aplica al
   relanzar la app (`flatpak kill` + `flatpak run`), no en caliente.
2. **LM Studio NO indexa symlinks**: un `ln -s` del GGUF dentro de
   `~/.var/app/ai.lmstudio.lm-studio/.lmstudio/models/` no aparece en el catálogo — el índice
   (`~/.lmstudio/.internal/model-index-cache.json`) solo registra ficheros reales. Hay que COPIAR el
   fichero (o moverlo) dentro de la carpeta de modelos; para un GGUF de 35 GB cuenta como ~15 min de
   USB→NVMe.
3. El índice se refresca al arrancar; si tras copiar el modelo no aparece, reinicia la app y verifica
   `model-index-cache.json` (busca el id) antes de seguir.

El backend CUDA del flatpak vive en `~/.var/app/ai.lmstudio.lm-studio/.lmstudio/extensions/backends/
llama.cpp-linux-x86_64-nvidia-cuda-avx2-<ver>/` — es la ruta a parchear con el `llama-server` sm_70
propio (sección "Motor CUDA sm_70"). El servidor OpenAI-compatible interno escucha en el puerto de
`~/.lmstudio/.internal/local-inference.json` con `Bearer <token>` (NO en :1234, que es el servidor
externo clásico); el endpoint `/v1` interno responde `Upgrade Required` si no se usa el token/protocolo
correcto.

## GPUs on non-x86 nodes: read the engine catalog before promising offload

**LM Studio only offloads to hardware a shipped engine supports. Before planning GPU work on any host, read `~/.lmstudio/.internal/internal-engine-index.json` (in**
Detalle completo en `references/gpus-non-x86-nodes.md`.

## The Pi 5 kernel ships NO amdgpu — check that before blaming Vulkan or the build

On Raspberry Pi OS the stock kernel has `# CONFIG_DRM_AMDGPU is not set` and no `amdgpu.ko` in `linux-image-<ver>` (`dpkg-deb -c` on the .deb: zero amdgpu/ttm files). A Radeon on the PCIe lane then sits with no driver, Vulkan falls back to the VideoCore **V3D** (`vulkaninfo` lists `V3D 7.1.7.0` and `llvmpipe`, never `RADV POLARIS10`), `lspci` shows the card with no `Kernel driver in use`, and `/sys/class/drm/card*/device/mem_info_vram_used` is missing/empty **even as root**.

Consequences that mislead debugging:
- `llama-server` dies on the first token with `srv update_slots: decode() failed: vk::CommandBuffer::end: ErrorOutOfHostMemory` → `vk::OutOfHostMemoryError` abort. That is an allocation against the VideoCore heap, **not** a KV-cache/context-size problem, not `--parallel`, not the static-vs-shared build, and not out-of-tree ttm/amdgpu modules.
- A CPU-only fallback still answers `/v1/models` 200 and decodes at ~3-4 tok/s, so the endpoint looks "up" while nothing is offloaded.

Fix (Jeff Geerling / Coreforge recipe, verified on 6.18.x with a 16K-page kernel): build the **rpt** kernel from source matching the running `/boot/config-<release>`, then `./scripts/config --module DRM_AMDGPU`, keep `CONFIG_ARM64_16K_PAGES=y` (it replaces Coreforge's `memcpy.so` alignment preload), `make -j4 Image modules`, `modules_install`, back up the current kernel and drop the new `Image` at `/boot/firmware/kernel_2712.img`, reboot. Install `firmware-amd-graphics` (`/lib/firmware/amdgpu/polaris11_*.bin` for a Polaris card). Building Image *and* modules from that same tree keeps `CONFIG_MODVERSIONS` CRCs consistent; modules built from a different tree fail to load with `ttm: disagrees about version of symbol drm_dev_enter` / `Unknown symbol`.

Verify in this order after reboot: `lspci -k` shows `amdgpu` in use → `vulkaninfo --summary` lists `RADV POLARIS10` → `gpu_busy_percent`/`mem_info_vram_used` move during a request. `dtparam=pciex1_gen=3` is optional and can be unstable on the FFC cable; a working card on `gen=2` still decodes at RX 480 speeds because decode is not PCIe-bound.

## External card (eGPU/OCuLink) stability and triage

Full taxonomy, power-cycle ritual and probe recipes: `references/rx480-egpu-stability.md`. Rules that apply every time:

- The card is external and PERST# is not propagated, so **no software reboot, driver unbind or PCI rescan resets it**. Recovery is: cut Pi 5 + adapter supply, 60 s, adapter first, 5 s, then the Pi.
- Two failure modes, and only one is recoverable: `PCI CONFIG reset` → `GPU posting now...` → `Initialized amdgpu` (host up, retry OK) versus the card leaving the bus (`/sys/class/drm/card*/device` empty, VRAM frozen, blank sclk, no second reset) — the second one is power-cycle-only, so don't burn turns on API unloads or service restarts.
- **One measurement per boot.** After the first device lost in a boot the card is degraded and every later number is noise (a healthy prompt failing at 45 s "failing" at 208 s is a slow card, not a threshold). Fresh boot → control run → one escalation step → reboot.
- `/health`, `/v1/models` and `role: router` in `/props` prove the **router** is alive, never that the model is: the Vulkan child can be dead for minutes while they answer 200, and `/models/unload` returns `{"success":true}` without fixing anything. The only valid liveness probe is a real completion returning JSON.
- "I capped the clock" is not a fact: in `low` DPM rejects the mask write, and even in `manual` the Polaris SMU reverts sclk to the top state within seconds. Read `pp_dpm_sclk` back after the test instead of building a power theory on the write.
- A sclk cap that *is* holding shows a specific signature: **prompt throughput collapses while generation stays normal** (~47 tok/s pp / ~13 tok/s tg on a 4B Q4, versus ~160 tok/s pp uncapped), because prefill is compute-bound and decode is bandwidth-bound. Read `pp_dpm_sclk` before blaming the PCIe link, the build, or the model. On this node the cap is held by a `--watch` guard unit re-applying it every 10 s, not by the mask write alone.
- `LnkSta` read on the **card's endpoint** (`lspci -vv -s <card BDF>`) reports `2.5GT/s x1 (downgraded)` even on a fully healthy link. Read `LnkSta` on the bridge/root port above the card instead (5 GT/s x4 with `dtparam=pciex1_gen=2`). A "downgraded" line from the endpoint alone is never a reason to power-cycle.
- LAN RTT of tens-to-hundreds of ms plus a TCP 22 that accepts but never sends a banner means a CPU-starved SoC, not a dead host — and the first suspect is your own per-line-`fsync` dmesg capturer writing to the SD card. Stop it and re-measure before blaming anything else.
- Prefill is good to ~3800 tokens per request (~160 tok/s, VRAM flat ~3.7 GiB); beyond that the hang is uncharacterised. Don't quote a ceiling measured on a boot that already had a fault.

## Serving local models to OpenAI-compatible agents (pi, Zotero Agent)

The API server listens only on `127.0.0.1:1234` and is NOT started by the GUI unless configured. Two settings in `~/.lmstudio/.internal/http-server-config.json` decide whether agents work at all — edit the file, then `lms server stop && lms server start` (the running server does not pick them up live):
- `"autoStartOnLaunch": true` — survives reboots.
- `"justInTimeModelLoading": true` — without it `/v1/models` returns `{"data": []}` until something is explicitly loaded and requests fail with `No models loaded. Please load a model...`. With it the whole downloaded catalog is listed and a first request auto-loads the model (~7 s for a 30B A3B), so no `lms load` babysitting.

The request `model` string must equal the **downloaded model key** (`lms ls --json` → `modelKey`, e.g. `qwen3-30b-a3b-instruct-2507`). A short alias (`qwen3-30b-a3b`) fails even with JIT enabled; you can still serve an alias with `lms load <key> --identifier <alias> --gpu max -c <ctx> --ttl <s> -y`, but that load is temporary. Prefer declaring real keys in the client config.

Client side (pi / `@earendil-works/pi-coding-agent`, which is what the Zotero Agent plugin's `pi-acp` bridge drives): providers live in `~/.pi/agent/models.json` under `providers.<name>` with `baseUrl`, `api: "openai-completions"`, `apiKey` (anything for local), and `models: [{"id": ...}]`. Verify the agent really sees them through the ACP bridge rather than assuming — spawn `node <plugin>/bridges/node_modules/pi-acp/dist/index.js`, send `initialize` (protocolVersion 1) then `session/new` `{cwd, mcpServers:[]}`, and read `result.configOptions[0].options[].value` (values look like `lm-studio/<model-id>`). Reopen the plugin panel afterwards: it caches the model list at session start.

### The server can be down while the port still answers nothing

`lms ps` shows a loaded model even when nothing serves HTTP: a model can sit resident while `lms server status` prints `The server is not running`. A LAN forward (socat `192.168.x.x:1234 → 127.0.0.1:1234`) keeps the port *bound*, so `ss -ltnp | grep :1234` looks healthy while `curl` returns `HTTP 000` in 0.000 s. Client-side this reads as an instant connection error, or as an agent that retries for minutes and then reports `Connection error`. Check `lms server status` first and `lms server start --port 1234` — `lms unload --all` neither stops nor starts the server.

Also: another session sharing the machine can unload your model between two requests. `nvidia-smi --query-gpu=memory.used` dropping to ~1.7 GiB mid-benchmark means the model is gone, not that the request was slow; re-launch the benchmark before drawing conclusions.

### What a completion from the /v1 endpoint actually returns

- **No `timings` block** (unlike llama.cpp's own server), so throughput must be measured client-side from the stream. It does return `stats` with `total_draft_tokens_count` / `accepted_draft_tokens_count` / `rejected_draft_tokens_count`; speculative decoding can be on for MTP-capable models without asking for it.
- `usage.completion_tokens_details.reasoning_tokens` tells how much of the budget went to thinking. A reasoning model can spend all of `max_tokens` thinking and return `content: ""` — keep `max_tokens` at 1,024 or more (or set reasoning off) and never read an empty content as a broken endpoint.
- In a stream the thinking arrives as `delta.reasoning_content`, not `delta.content`, so a TTFT computed on `content` alone never triggers. `scripts/bench-openai-stream.py` counts both and prints prefill/decode tok/s for any OpenAI-compatible endpoint (LM Studio, vLLM, OVMS, llama.cpp).
- `chat_template_kwargs: {"enable_thinking": false}` is ignored on this endpoint; it does not turn thinking off.

## Dropping LM Studio from an ARM64 node (keep only llama-server)

When the node is only used as a GPU endpoint, LM Studio can be deleted entirely — the Vulkan build does not depend on it:

1. **Move the GGUF out of `~/.lmstudio/models` first** (`mv ~/.lmstudio/models ~/models`). The service reads that path; deleting the tree with the process still running hides the breakage until the next restart.
2. Point the unit at the new path, `systemctl daemon-reload && restart`, then confirm the log says `model loaded` / `listening on`.
3. Only then `rm -rf` the LM Studio state. Plugin/backend files are root-owned: plain `rm -rf` fails with `Permission denied`.
4. Remove the containers and images (`docker rm -f`, `docker rmi -f`); a leftover duplicate server on another port (e.g. `:1234`) keeps half the VRAM and inflates the offload reading — after cleanup re-measure, don't trust a number taken while both ran.

Pitfalls:
- Don't put `set -e` around a cleanup block whose `rm -rf` can hit root-owned files: the script aborts before the `sed`/`daemon-reload`/`restart` steps and you end up with a unit pointing at a deleted model that still "works" because the old process has the file open.
- DRM card numbering shifts (`card2` → `card3`) once containers holding `/dev/dri` go away. Never hardcode the card index: enumerate `/sys/class/drm/card*/device/mem_info_vram_used`.
- Proof of GPU use is `gpu_busy_percent` = 100 during a request plus generation speed (~35-40 tok/s for a 4B Q4 on an RX 480): CPU fallback on a Pi 5 is ~5 tok/s.

## JSON-RPC probe recipe

`scripts/mcp_probe.py <sse-or-mcp-url> [tool '{"arg":val}']` does tools/list and tools/call end to end. See `references/mcp-probe.md` for the raw initialize request to distinguish `/mcp` vs `/sse` transports, and the per-server tool inventory.

## Compactación de contexto de chat (plugins, LM Studio 0.4.x)

LM Studio 0.4.x no trae compactación nativa: solo políticas de desborde (`stopAtLimit` / `truncateMiddle` / `rollingWindow`), que recortan duro. Issue upstream: lmstudio-ai/lmstudio-bug-tracker#1677.

La compactación llega por **plugin** (solo chat UI; los plugins NO afectan al servidor OpenAI-compatible de :1234 — un cliente API compacta por su cuenta o pon un proxy tipo `headroomlabs-ai/headroom` delante). Los plugins reales sustituyen el bucle de predicción (`setPredictionLoopHandler`); opt-in por chat, así que desactívalo en chats de datos masivos donde el historial ES el dato.

Opciones del Hub (2026-11):
- `rootmonster/context-compressor` — el mejor: umbral con histéresis, compactación a mitad de tarea en tool loops, conteo de tokens con plantilla exacta, `/compact` + `/usage`, capping de tool-results, chunk cache content-addressable, crecimiento de resumen acotado.
- `alexandreaxell/context-compactor` — más simple: disparador 0.6, cola literal 6000 tok, archivado opcional a Obsidian, resúmenes sin acotar.
- `kosmix/compact` — solo `/compact` manual (parte de lmstudio-suite).

El anillo de contexto integrado sigue contando el transcripto visible y se mantiene alto: fiarse del medidor de prompt del plugin. Instalación y verificación: `lms clone <owner>/<plugin>` (intenta de nuevo si da "Network connection failed"), `npm ci`, `lms dev --install -y`; confirmar `[PredictionLoopHandler] Register` en el server-log, y habilitarlo en el menú de plugins del chat.

## Motor CUDA sm_70 propio para LM Studio (V100/Volta)

LM Studio marca "Non Compatible" los runtimes CUDA porque su catálogo declara `gpu.targets = [7.5, 8.0, 8.9, 9.0, 10.0, 12.0]`: Volta (7.0) queda fuera y el fatbin no trae kernels sm_70 (el driver JIT-compila el PTX más antiguo, se desactiva Flash Attention). Sustituir el `llama-server` del pack por uno compilado para la arquitectura real funciona y no rompe LM Studio 0.4.x (lo lanza como subproceso: `engine_protocol_server.runtime_kind = llama-server`).

Toolkit: CUDA 12.x, NO 13 (CUDA 13 elimina Volta; usar el toolkit de los repos de la distro, `gcc-13`/`g++-13`, y `-allow-unsupported-compiler` porque nvcc 12.4 no admite gcc 15). Compilar el MISMO commit que el pack (los args que pasa LM Studio deben existir: `--lazy-mode --kv-unified --load-mode --ctx-checkpoints --spec-type`):

```bash
cmake -B build-sm70 -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=ON \
  -DCMAKE_CUDA_ARCHITECTURES=70 -DCMAKE_CUDA_COMPILER=/usr/bin/nvcc \
  -DCMAKE_CUDA_HOST_COMPILER=/usr/bin/g++-13 \
  -DCMAKE_CUDA_FLAGS="-allow-unsupported-compiler" \
  -DGGML_NATIVE=ON -DGGML_CUDA_FA=ON -DGGML_CUDA_GRAPHS=ON \
  -DBUILD_SHARED_LIBS=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_CURL=OFF
cmake --build build-sm70 -j 10 --target llama-server llama-cli llama-bench
```

Comprobar kernels: `cuobjdump --list-elf build-sm70/bin/llama-server | grep -c sm_70` debe dar >100 (el pack oficial daba 0). `strings | grep '\.target sm_'` NO sirve: muestra el PTX, no los cubins.

Instalar en el pack: backup completo la primera vez (`cp -a <pack> <pack>.bak-orig`), guardar el original como `llama-server-lmstudio.bin` y poner el nuestro como `llama-server`. Los `.so` del pack se quedan; el binario estático no los necesita, pero el original sí (además necesita `LD_LIBRARY_PATH` al dir `vendor/linux-llama-cuda-vendor-v1` para libcudart 11). No tocar `backend-manifest.json`. Anotar el pin `~/.lmstudio/.internal/backend-preferences-v2.json` para saber qué pack re-parchear si LM Studio actualiza el runtime.

Medir antes de creer: `llama-bench -m modelo -ngl 99 -fa 0,1 -p 512 -n 128 -r 3`. **El signo de FA depende del tamaño**: en un MoE 35B-A3B no cambia nada (99,6 vs 99,2 tok/s), en un denso 27B Q6 lo hunde. Por API, el `pp` con prompts cortos es basura (overhead): usar >=1000 tokens para comparar prefill. Con throttling térmico el reloj oscila: repetir y quedarse con el máximo; los benches de GPU los hace `scripts/gpu-max-load-stress.cu` + `scripts/gpu-telemetry-sample.sh` y se juzgan con la tabla de `references/gpu-thermal-load-validation.md`.

Ecosistema V100 (nov-2026): llama.cpp upstream ya trae kernels Volta (tabla MMVQ sm_70, rutas `VOLTA_MMA_AVAILABLE`); Ninfer es el motor de producción de la V100 y `ninfer-inference-ops` es la referencia actual. Compilar/deployar ninfer V100 dockerizado: `references/ninfer-v100-docker-build.md`.

## Pitfalls LM Studio
