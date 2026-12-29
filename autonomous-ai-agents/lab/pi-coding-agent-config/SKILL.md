---
name: pi-coding-agent-config
description: "pi agents: configure, fix loops, hangs, slowness, prompts."
version: 1.0.0
author: hermes-curator
license: MIT
metadata:
  hermes:
    tags: [pi, agents, models, prompts, flatpak]
    related_skills: [zotero-agent-flatpak-pi]
---

# Configuring the pi coding agent

pi (`@earendil-works/pi-coding-agent`, binary usually `~/.local/bin/pi` or `/usr/bin/pi`) is used both as the general agent (`~/.pi/agent`) and embedded inside other apps. Configuration is plain JSON in the agent dir; the failure mode is always the same — the agent starts on the wrong model, or with a prompt too large for the local server, and the symptom looks like the model is broken.

## When to Use

- The user asks for a graphical interface to pi: there are TWO different things and
  they are not interchangeable — **`pi-gui` (minghinmatthewlam/pi-gui, Electron
  desktop app, pi-gui.com)** vs `npm:pi-gui-extension` (localhost multi-session web
  UI over the pi SDK). Ask which one, or default to the desktop app when the user
  says "gui de escritorio". Install the desktop app without sudo (Khazad-dum has no
  non-interactive sudo) by extracting the .deb with `dpkg-deb -x` into
  `~/Applications/` and writing a user `.desktop` whose `Exec=` points at the
  extracted binary — the packaged `Exec=/opt/pi-gui/pi-gui` is wrong for a
  home-extracted install. The app shares `~/.pi/agent` with the CLI, so it sees
  the same providers/models.

- pi starts on the wrong model, ignores the local one, or "falls back" to a cloud provider.
- A local server (OVMS, llama.cpp, LM Studio) dies during long prefill because the agent's prompt is bigger than its context.
- An app embeds pi (Zotero chat, editor plugins) and needs its own settings without touching `~/.pi/agent`.
- The user runs several pi versions side by side (full agent + a light one for a small local GPU) and each must be reproducible and not drift into the others.
- You need to prove which provider/model a spawned pi process actually resolved, and how many input tokens it sends.
- You just removed or disabled a package and the app now reports `Cannot find module .../npm/node_modules/<pkg>/...` or errors from that package's own review/handler hooks.
- The local server looks slow or serialized even though nothing is visibly running: an idle-looking embedded agent may be holding the single inference worker.
- The user reports pi is slow, hung ("se ha colgado"), or looping: triage from the session jsonl before touching config or restarting anything (§9).

## 1. Know which agent dir a process uses

Default is `~/.pi/agent` (settings, `models.json`, `auth.json`, `sessions/`, `npm/`). Override with the `PI_CODING_AGENT_DIR` environment variable, which pi reads itself — so it works from any launcher as long as the spawned process sees it.

Give each embedding its own dir instead of editing the user's global agent; the global config is the user's general-purpose setup, not a scratch pad. When pi is spawned inside a sandboxed app (flatpak), pass the variable through that app's own env mechanism and restart it — env overrides only apply to new processes:

```
flatpak override --user --env=PI_CODING_AGENT_DIR=$HOME/.pi/<profile> org.example.App
flatpak kill org.example.App   # then relaunch
tr '\0' '\n' < /proc/$(pgrep -f '<app-main-binary>' | head -1)/environ | grep PI_CODING_AGENT_DIR
```

The flatpak `home` filesystem is shared, so anything installed under `$HOME/.local` (node, pi) is reachable inside the sandbox even though `/usr/bin/pi` is not — no `flatpak-spawn --host` wrapper needed.

## 1b. One spec per profile, applied not hand-edited

For a user who runs several pi versions, keep each profile as a JSON *spec* in a
git repo and generate the agent dir from it, instead of editing `~/.pi/<profile>/`
by hand. The shape that works: `profiles/<name>.json` (name, `version`,
`agentDir`, `wrapper`, the provider/models block, the `settings` overlay, a
`prune` list of dirs, and the server host/port/unit/ctx) plus a small CLI:

```
pi-profile list                  # all profiles: ctx, max_out, packages, wrapper
pi-profile plan <name>           # dry-run diff of settings.json/models.json/wrapper/prune
pi-profile apply <name>          # idempotent: merges the spec, rewrites the wrapper, prunes
pi-profile verify <name>         # coherence checks + is the model server answering
pi-profile new <new> --from <old> --ctx 16384   # derive a variant, own wrapper
```

Rules that keep it honest:

- Edit the spec, never `~/.pi/<profile>/settings.json`; `apply` overwrites it.
- **`apply` is UPSERT, never a full rewrite: a provider REMOVED from the spec
  survives in the profile's `models.json`** (`desired_models` starts from the
  current file and only sets/overwrites the spec's provider ids), and the
  stale credential id also survives in `auth.json`. After removing a provider
  from the spec, hand-delete its block from `~/.pi/<profile>/models.json` (and
  its key from `auth.json`) once apply has run — otherwise the dead provider
  keeps appearing in the selector and in `verify` FAILs forever. This is what
  makes the next `apply` idempotent instead of resurrecting it.
- Run `plan` first. `apply` is a merge, so `null` in the spec deletes a key — a
  wrong `null` silently wipes a setting.
- Keep the derived profiles as separate specs (`--ctx 16384` from the 8192 one),
  never by editing the shared one, so the light profile cannot drift.
- A `[FAIL] servidor ... no responde` from `verify` while every coherence check
  passes means the *host is off*, not that the profile is broken: check the host
  with `ping`/`ip neigh` (`INCOMPLETE` = powered off) before touching config.
- **Scope every server assertion to the model in play** — the one the server
  reports as `loaded`, else the spec's `defaultModel`. Picking the first id of the
  provider's model list, or the max `contextWindow` across the list, produces
  permanent false FAILs as soon as the profile carries a second model: on a
  single-slot llama.cpp router only one preset is loaded at a time, so the unloaded
  ones always look broken and a bigger-window alternative (65536 vs 16384) looks
  like an override of the server's `n_ctx`.
- Changing `settings.defaultModel` to a model that belongs to a *different preset*
  on the same server is a two-file change: update the spec's `server.ctx` (and its
  `reason`) in the same commit, or `verify` keeps comparing the new model against
  the old window.

## 2. `defaultModel` alone silently does nothing

`defaultModel` is resolved as a model id **within the current default provider**. With more than one provider configured, setting only `defaultModel` leaves the provider on auto-selection and the agent starts on the first model of whatever provider wins (a cloud one, typically) — it looks like pi ignored your local model entirely.

Always set both, and in `settings.json` write the id **without** the `provider/` prefix (opposite of `--model` on the CLI, which takes `provider/id`):

```json
{"defaultProvider": "ia-gpu-intel-openvino", "defaultModel": "Qwen3-30B-A3B-Instruct-2507-int4-ov"}
```

Do not guess key names: the package ships its own docs and schema — read `docs/settings.md` and `schemas/settings.schema.json` under the install prefix (e.g. `/usr/lib/node_modules/@earendil-works/pi-coding-agent/`) before inventing a key.

## 2b. A local model on ANOTHER host: provider + matching `contextWindow`

> Detalle completo en `references/2b-a-local-model-on-another-host-provider-matching-contextwindow.md` (movido 2026-12-18, aligerado).
>
> Adding an OpenAI-compatible server that lives on a different machine is just a provider entry in `models.json` (`baseUrl`, `api: "openai-completions"`, any dummy `apiKey`, and `con…

## 2c. `contextWindow` and the compaction knobs move together

> Detalle completo en `references/2c-contextwindow-and-the-compaction-knobs-move-together.md` (movido 2026-12-18, aligerado).
>
> `contextWindow` in `models.json`, the server's `--ctx-size`/`-c`, and

## 2d. Cloud providers: the key goes in `auth.json`, never in `models.json`

pi resolves a provider credential from `<agentdir>/auth.json` when `models.json` has
no `apiKey`, so a cloud provider needs only `baseUrl`/`api`/`models` there. Keep it
that way: `models.json` is the file a profile system generates and commits, and a
literal `apiKey` in it lands the secret in git. Two entry shapes coexist in
`auth.json`: `{"type":"api_key","key":"..."}` (Ollama Cloud, from
`https://ollama.com/settings/keys`, used against `https://ollama.com/v1` with
`api: openai-completions`) and `{"type":"oauth","access":...}` (OpenRouter, written
by pi's own login; `refresh` may be empty and `expires` 9007199254740991 — that is
fine, and `GET https://openrouter.ai/api/v1/key` returns the label/usage/limit to
prove the token is live). Prove each end-to-end with `pi -p --provider <p>
--model <m> "Responde solo: OK"` **in the profile's agent dir**, because a green
test in `~/.pi/agent` says nothing about `~/.pi/<profile>`.

In a spec-driven profile system, name the ids in the spec (`"credentials":
["ollama-cloud","openrouter"]`) and have `apply` copy just those entries from the
default agent's `auth.json` into the profile's own (chmod 600), while `plan` prints
only `+ id (type)` — never the value. For remote providers there is no host/port to
poll, so the `check` block takes a `url` (`https://ollama.com/v1/models`) plus an
`auth` id, and `verify` fetches the catalog with that credential and fails when a
declared model id is no longer offered: that is how you learn a `:free` OpenRouter
model was withdrawn. Pick free or cheap models for the alternative-provider slots
(`nvidia/nemotron-3.5-lightning:free` answered fine with tool calling) and declare
`contextWindow` as the profile ceiling you want for compaction, not the model's
maximum.

## 2e. MCP servers: streamable HTTP only, and `sse` is rejected

> Detalle completo en `references/2e-mcp-servers-streamable-http-only-and-sse-is-rejected.md` (movido 2026-12-18, aligerado).
>
> `bash` is a builtin — a pi that "no ejecuta órdenes" is just missing `bash` in

## 2f. Coding/testing packages: what they cost, and the compaction trap

> Detalle completo en `references/2f-codingtesting-packages-what-they-cost-and-the-compaction-trap.md` (movido 2026-12-18, aligerado).
>
> A pi package is discovered from npm (`pi install npm:<pkg>`) or declared in the

## 2g. Subagents: already built in, don't add a second runtime

> Detalle completo en `references/2g-subagents-already-built-in-dont-add-a-second-runtime.md` (movido 2026-12-18, aligerado).
>
> `pi-subagents` (npm, 0.8x) ships as `pi.subagents.bundle` with **13 built-in agents**

## 2h. A tiny model "won't clone / won't write": tool competition, not tools missing

> Detalle completo en `references/2h-a-tiny-model-wont-clone-wont-write-tool-competition-not-tools-missi.md` (movido 2026-12-18, aligerado).
>
> Symptom: the agent prints `git clone ...` inside a fenced code block (or answers

## 2i. A provider's backend died: reconcile models.json against engines that are up

Symptom: the model list shows selections the user can never reach (`[ninfer V100]`
ids) that correspond to files the *live* engine actually serves under a different
(long) id. Usually the dead provider block holds short ids (`gemma-4`,
`qwen3.8-27b`) that only the dead engine (`ninfer :8090`) ever honored, while the
same GGUF answers under the live engine's full id (`gemma-4-26B-A4B-it-UD-IQ4_XS`
served by `rustingstrata :8080`). An id the running engine does not report in its
`/v1/models` is a dead selection — selecting it hits a port that is down.

Reconcile, in order:

- Enumerate live engines first, never trust the config: `ss -tlnp | grep -E
  ':(8080|8006|4000|8090)\b'`, then `curl .../v1/models` on each port that
  answers. A `Restarting` container in `docker ps` is NOT a live engine — check
  the port actually serves.
- Fix a profile whose `defaultProvider` points at a dead port (here `zotero` →
  `ninfer :8090`): it is silently broken regardless of its model list. Repoint it
  at the live engine and pick a model that same engine reports.
- Drop the dead provider block from `models.json`; keep the live provider's models
  under exactly the ids the engine reports (`/v1/models`). For rustingstrata the served id of a
  multi-shard GGUF is the file name WITHOUT the `-00001-of-0000N` suffix — do not copy the `.gguf`
  file name into models.json (`.pi/zotero`, `.pi/zotero-agent`, `agent`, `dbg-lfm` all had the
  shard-suffixed `Qwen4-35B-A3B-Q4_K_M-00001-of-00003` as defaultModel, which is not what the
  engine serves). An id the running engine does not report in its `/v1/models` is a dead selection.
- Re-probe the default (`--mode json -p ... < /dev/null`) and read the resolved
  `provider`/`model`; it must be one the live engine answers with.

Pitfall: **each pi profile has its own `models.json`** — `~/.pi/agent`,
`~/.pi/zotero`, `~/.pi/zotero-agent`, `~/.pi/dbg-lfm` are separate files. A
provider added in one is absent from the others, and auditing dead-provider
cleanup must enumerate every profile (`find ~/.pi -maxdepth 2 -name models.json`),
not just the one in front of you. Do not hand-edit a profile's engine default
without confirming which engine the user wants it pointed at.

## 3. Verify resolution and prompt size in one probe

`--mode json` emits the resolved provider/model and per-request usage; `usage.input` is the real prompt size, which is what must fit the local server's context window:

```
pi --mode json -p "Responde solo: OK" 2>&1 \
  | grep -oE '"(provider|model)":"[^"]*"|"usage":\{[^}]*\}'
```

Model selection flags are long-form only: `--model`, `--provider`, `--print`, and
`--mode` — `-m` dies with `Error: Unknown option: -m` in 0.2 s, which looks like a
wrapper problem when it is just the wrong flag.

**Redirect stdin (`< /dev/null`) or every `-p` probe hangs forever.** `pi -p`
reads stdin for piped input and blocks on an inherited terminal/pipe, writing zero
bytes to stdout *and* stderr: no session line, no error, `strace` shows only
`futex` waits and no `connect()` (the model is never called). It reads exactly
like a profile/extension/network hang and cost an hour of chasing `jiti`
caches and `models.json`. With `< /dev/null` the same command answered in 0.5 s.
Same for background runs launched from an agent's shell: always
`... < /dev/null > out.json 2> err.log`. Do not diagnose silence as slowness
unless the process has a socket open to the model port.

Run the probe **in the same environment the embedding uses** (same agent dir, same sandbox) — a green probe on the host says nothing about the spawned process. A large `usage.input` against a small server window is what kills a local model mid-prefill and reads as an app crash; check the number before blaming the model or the provider. If the probe exits 0 with an empty filtered result, dump the whole JSON to a file and read it rather than concluding there is no model field. When pi runs inside a sandbox, invoke it by absolute path (`flatpak run --command=$HOME/.local/bin/pi org.<app> --mode json -p ...`) — the sandbox PATH rarely contains it.

### Attribute the tokens: floor first, then one component at a time

Measure the floor (no packages, builtins disabled), then add components back and diff `usage.input`. The delta is that component's real schema cost and it is usually far larger than its feature list suggests. Experiment on a *copy* of the whole agent dir — a hand-written `settings.json` in a fresh dir has no `models.json`/`auth.json` and the probe returns nothing:

```
cp -a ~/.pi/<profile> /tmp/piA
python3 -c "import json;p='/tmp/piA/settings.json';d=json.load(open(p));d['packages']=[];d['extensions']=['-builtin:codemode','-builtin:llama.cpp','-builtin:tool-search'];json.dump(d,open(p,'w'),indent=2)"
PI_CODING_AGENT_DIR=/tmp/piA pi --mode json -p "OK" >/tmp/oA.jsonl 2>&1
python3 -c "import re;t=open('/tmp/oA.jsonl').read();m=re.findall(r'\"usage\":\{.{0,80}?\"input\":(\d+).{0,60}?\"output\":(\d+)',t);print(m[-1] if m else t[-400:])"
```

Redirect with `>file 2>&1` in that order: with stderr discarded (`2>/dev/null`) the probe produced an empty file, which reads as "no usage emitted". `--mode json` also emits the resolved `provider`/`model` in the same stream, so one file answers both questions. Expect ±5 tokens of noise between runs; only deltas in the hundreds matter.

## 4. Trim the prompt: packages first, builtins second

Everything enabled contributes its tool schemas to *every* request: `packages`, `extensions` and builtins alike. Packages are the usual culprit because they register a whole tool family a profile never uses. Measure each one before deciding — the cost is not proportional to how often you use it:

```json
{"packages": [],
 "extensions": ["-builtin:codemode", "-builtin:llama.cpp", "-builtin:tool-search"]}
```

Measured effects with the OVMS profile: ~24k input tokens untrimmed; ~6.4k with those three builtins disabled; ~1.41k once `npm:pi-hermes-memory` was also gone — that single unused package was ~4.9k tokens, ~78% of the remaining prompt. A `-builtin:` name is silently accepted even if it no longer exists, so confirm the drop in `usage.input` rather than trusting the config.

Denying individual tools does **not** shrink the schema: `defaultTools: ["-memory_add", "-skill_manage", ...]` measured byte-identical input tokens to the unfiltered profile. Only removing the package/extension deletes the schemas. Remove with `pi remove npm:<pkg>` (honours `PI_CODING_AGENT_DIR`; without it you are editing `~/.pi/agent`, the user's general agent — get an explicit go-ahead for that), then delete the leftovers it does not clean: the package's data dir, its `*.sqlite` locks, and `<agentdir>/npm/` once it holds no other package.

A profile dir copied from the global agent also carries dirs that no setting
mentions and that inflate the dir without ever loading: `extensions/` (an
`extensions: []` profile still has the directory and someone will assume it is
active), `patches/`, `bin/` (e.g. a 3.6 MB `fd` shipped by `pi-fff`), the
package's `fff/` data dir, and `models.json.bak.*`. Delete them and list them in
the spec's `prune` array so `apply` keeps them out. **Never put `npm` in `prune`
once the profile declares packages** — `apply` prunes `<agentDir>/npm/` wholesale
and deletes the installed packages, so pi re-fetches them from npm on every
startup (slow, flaky). Keep `npm` out of `prune` whenever `settings.packages` is
non-empty (r480 hit exactly this when adding `pi-web-access`).

## 5. The embedding app can override the model from its own prefs

> Detalle completo en `references/5-the-embedding-app-can-override-the-model-from-its-own-prefs.md` (movido 2026-12-18, aligerado).
>
> When pi is driven by a host application, that app usually picks the model per conversation from its own settings, and its choice wins over `defaultModel`. Find it in the app's conf…

## 7. Loops of repeated tool calls: enforce, don't prompt

Small local models (35B-A3B class) loop on the same command interleaved with others — observed: one SSH command repeated 218x, four variants ~150x each, in a security-audit session. Prompt-level rules ("don't repeat identical calls") in SYSTEM.md do NOT stop it; the model ignores them mid-loop.

The fix that works is a `tool_call` extension at `~/.pi/agent/extensions/anti-loop/index.ts` (keep it): hash tool+args (whitespace-normalized), block at 3 identical consecutive calls or 5 exact calls per session, return a block reason that teaches the escape (single wait-loop command, different approach, or move on), and `terminate: true` after 3 blocks in one run. Verified end-to-end: the model received the block and stopped the sequence by itself.

Counting must be per-session, not per-streak: the observed loop interleaved repeats with other calls, so consecutive-only detectors miss it.

### The other hang class: bash has NO default timeout — force one

pi's bash tool ships with **no default timeout** ("no default timeout" in its schema): one hanging remote command blocks the turn forever, and the UI reads as "se ha colgado". The classic case is `ssh host "docker service update ..."` — without `--detach` it waits for service stabilization indefinitely, and against a crash-looping service (tasks dying with exit 137, auth 401 in the container logs) that is forever; killing the ssh client does NOT cancel the server-side wait. From an agent, swarm updates go with `--detach` plus a separate state check (`docker service ps <svc>`).

The anti-loop extension carries this guard too: it mutates `event.input` in place (the `tool_call` hook can block or mutate input — documented in extensions.md) and sets the bash tool's native `timeout` parameter (seconds) when the model left it out: ssh → 120 s, `docker service update|rollback|promote` → 300 s. On expiry pi kills the command and returns `Command timed out after N seconds` (isError) — a clean error the model can act on, not an infinite block.

Two API facts that cost time:

- The session jsonl AND the `--mode json` stream record the model's ORIGINAL pre-mutation tool call — a mutation can never be verified from logs; the mutated input is what executes.
- Extension code loads at process start: an edit to the extension file is inert until the running pi/pi-gui restarts (same rule as §6).

Verify the guard end-to-end with a probe, never by reading logs: temporarily drop the limit to ~8 s, run `pi --mode json -p 'Ejecuta este comando bash EXACTAMENTE como está: ssh -o BatchMode=yes nobody@192.0.2.1 echo hola' < /dev/null` (TEST-NET blackhole = guaranteed hang), and confirm the toolResult is `Command timed out after 8 seconds` with `durationMs ≈ 8000` in ~10-15 s total; restore the production value after.

## 8. Skills: `~/.pi/agent/skills/` is NOT auto-discovered

In pi 1.11.0 skills load only via the settings `skills` array (user settings paths resolve from the agent dir): add `"skills": ["skills"]` to `settings.json` to load `~/.pi/agent/skills/*/SKILL.md`. pi-hermes-memory registers its own `pi-hermes-memory/skills/` dir through its extension — that is why its 76 skills appeared without any setting.

Context-minimization pattern that worked (76 → 8 skills, prompt 16.7k → 11.9k tokens, −29%): cluster skills by domain in `~/.pi/agent/skills/<cluster>/SKILL.md`, each a routing index (member | trigger | absolute path to the full SKILL.md), and move the originals to `pi-hermes-memory/skills-archive/` (reversible; the package keeps working for NEW skills). Quote the frontmatter `description` — an unquoted `: ` breaks the YAML. Re-verify with `--mode json` that the cluster names appear in the `<available_skills>` section.

Note: `usage.input` can read 7 with `cacheRead: 16689` — compare `totalTokens`, not `input`, when measuring prompt size across probes.

## 6. A config change is not in effect until every long-lived pi is restarted

pi reads settings, packages and their modules **at session start**. An app-embedded pi (`node <profile>/zotero-chat/bridges/node_modules/pi-acp/dist/index.js` → `pi`, or any long-running panel bridge) keeps the old tool set and old module paths for its whole life. After removing a package, that process keeps invoking the handlers it loaded, and the failure is confusingly self-referential: `auto-review failed in both transports ... Error: Cannot find module '<agentdir>/npm/node_modules/<pkg>/src/handlers/child-process-watchdog.mjs'` — the package is gone from disk but still live in its memory. Never conclude the uninstall failed; kill the process.

The same stuck process also starves the local server: OVMS and llama.cpp serve one request at a time, so a pi waiting on a hung generation holds the worker and everything else queues — a 10-token completion measured 18 s while a 47-minute-old bridge had two established connections to the port. Diagnose the queue, not the model.

The **graphical chat widget inside an app shows yet another cached list**: Zotero's in-app agent panel gets its model catalog through the `zotero-mcp`/`zotero-mcp-http` **systemd user units** (`systemctl --user restart zotero-mcp zotero-mcp-http`), not from the TUI's live `models.json` — after changing the profile, prove the TUI selector via pty probe (see 2c) AND restart those units, and the widget may need its panel closed/reopened once more. "The TUI is right but the panel is wrong" means the panel bridge, not the config: identical lists in both places after the restart.

Identify, then kill parent and child:

```
ss -tnp | grep :<port>                                  # who holds the worker
ps -o pid,ppid,etime,args -p <pid>                      # parent chain (bridge → pi)
tr '\0' '\n' < /proc/<pid>/environ | grep PI_CODING_AGENT_DIR   # which profile it loaded
kill <bridge-pid> <pi-pid>                              # child alone gets respawned
ss -tn | grep -c :<port>                                # must be 0 before re-probing
```

Signs it is stuck rather than thinking: minutes of `etime` against ~0% CPU with ESTAB connections to the model port, or a session `.jsonl` whose last assistant message is empty and hours old. Re-probe the profile afterwards to confirm the new floor.

See `references/prompt-budget-and-latency.md` for the measured prompt/latency table and what to trim when turns get slow.

## 9. "Se colgó" / "va lento": triage from the session file, not the UI

The session `.jsonl` is the source of truth; the GUI is a view that can freeze
while the agent already finished. Full decision tree, tail-reader and jsonl
forensics recipes: `references/pi-slow-vs-hung-triage.md`. Always-on rules:

- Read the tail of the newest session file before restarting or editing config:
  a complete final assistant message means the turn finished and only the GUI
  froze — restart the app; the answer is saved on disk.
- Slow turns → read `usage.cacheRead`: warm turns show cacheRead ≈ whole
  context with tiny `input`. A collapse right after a prompt/config change or
  restart is exact-prefix cache invalidation — transient, not a config bug.
- Hung with GPU idle and server healthy → look for leaked tool children
  (ssh/docker processes outliving their turn); kill the stale child, restart.
  Killing an `ssh host docker service update` client does NOT cancel the
  server-side operation — check the service state before re-running. The
  unblocked agent may immediately re-issue the same hanging command (it reads
  the kill as "task not done"), so guard the command itself (native bash
  timeout per §7, or `--detach`) or expect a re-hang.
- After adding anti-loop (§7), grep the session for its block marker before
  blaming the model — legitimate repeated status checks (deploy waits) can
  trip the per-session counter and read as stalling.
- Session jsonl timestamps are UTC; file mtime is local. Mixing them makes a
  live session look an hour stale.
- If Hermes runs on the SAME single-slot model server as the user's pi
  (`--models-max 1`), your own diagnostic probes queue with the user's turns:
  do not probe-storm while the user is testing — the "sudden slowness" may be
  your load, not their config.
