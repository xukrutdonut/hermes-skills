# 2f. Coding/testing packages: what they cost, and the compaction trap

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


A pi package is discovered from npm (`pi install npm:<pkg>`) or declared in the
spec's `settings.packages` and materialised by `pi-profile apply`. Only a handful
in the `keywords:pi-package` namespace do real work, and they differ a lot in what
they register — check before installing:

- **`@wengine-ai/pi-quality-gates`** — hooks (not tools): runs `<repo>/.pi/verify.sh`
  at settle time, injects failures and forces a rework round; plus lint injection
  after edits. **0 tokens** of prompt cost. Debug with `PI_QUALITY_GATES_DEBUG=1`.
  Prove it by putting a `verify.sh` that fails until the file contains a fixed
  token, then asking a cheap model to write something else: the first settle must
  fail, the rework must pass. `.pi/verify.sh` is the whole contract — make it exit
  non-zero on failure and print the reason (that text is fed back to the model).
- **`pi-simplify`** — registers `/simplify` (reviews the recent git diff). ~0 cost.
- **`@barlevalon/tdd-skill`** — a skill, so it lands in the system prompt: ~100 tok.
- **`pi-debug-mode`** — registers `/debug`, `/debug-feedback`, `/debug-stop`,
  `/debug-telemetry`; the most expensive of the four at ~280 tok.

**The packages, not the MCP, are the cost.** Attribution measured with the target
model's own tokenizer (`r480-rpi5`/`qwen3-4b-instruct-2507`, `usage.input`, two
stable runs each): 11 packages + MCP (3 tools `direct`) = **18,165**; the same 11
packages without `mcp.json` = **16,283**; the four coding packages alone = **2,110**;
zero packages = **~0.9k**. So MCP ≈ +1.9k (`codemode` for all 11 tools 18,524,
one `direct` tool 18,664 — fewer direct tools is *not* automatically cheaper) and
the **package catalogue is ~14k**. Per-package deltas, measured on top of the four
coding packages (base 2,264 tok with the cloud tokenizer, which is 100× faster to
probe than a 4B prefill): `billion-context` **+4,946**, `@henryqw/pi-pr` +1,921,
`pi-web-access` +1,302, `@ff-labs/pi-fff` +1,118, `pi-github` +935, `pi-goal-x` +360,

`pi-web-access` gives `web_search` **keyless out of the box** (DuckDuckGo fallback;
Exa MCP if signed into Pi). No `<agentdir>/web-search.json` is needed for basic
search; that file only configures paid/local backends (e.g. `searxngBaseUrl` for a
self-hosted SearXNG — which must be a *raw* SearXNG `/search?format=json`, not an
MCP wrapper). Verified 2026-10-30 on r480 (granite-4.0-h-tiny): auto-fetched 211
packages at startup and returned a real result on the first `web_search` call.
`cc-safety-net` **−768** (i.e. it never loaded — a delta below baseline is a failed
load, not a saving). Therefore "drop the MCP and it fits" is false: removing
`mcp.json` still leaves 16,283 against a 16384 window. Fitting a 16k model means
cutting packages down to the ones that register hooks or a skill (hooks ≈ 0 tokens).

**The trap:** compaction triggers at `contextWindow − reserveTokens`. Adding a few
thousand tokens of extensions or MCP to a 32k local model that already carries
~16k of prompt can push the prompt itself past that threshold — then pi compacts
on every single turn from the first message, silently, and the session looks
amnesiac. Always re-check the arithmetic after adding packages:
prompt < `ctx − reserve`, with room left for history. For a 32768 window carrying
an 18k prompt, `reserveTokens 8192` (threshold 24576) is the sane landing point;
keep `keepRecentTokens` under it too.

**Same trap, terminal form:** select a 16k model inside an 18k-prompt agent dir and
pi emits `compaction_start reason=overflow` and then `aborted: true` with no answer
at all — it looks like the model/server is dead and `usage.input` is never sent
(don't chase the server: `curl` to it answers fine). No compaction setting fixes an
18k prompt in a 16384 window; that model needs its own lean agent dir. Prove both
sides before changing anything: run the model through the heavy dir (expect the
overflow abort) and through the lean one (expect ~900 input tokens and a real tool
call) with `--mode json --no-session -p ... < /dev/null`.

**Case verified (agent dir with ctx 65536, reserve 16384, keep 8192): "auto-compaction no "funciona" was NOT a config bug.** The compaction knobs were correct and pi *was*
compacting (sessions dripped from ~50-58k input back to ~1.4k) — it just did it too
late to be useful because the base prompt was ~29.6k: the trigger sat at
`65536−16384=49152`, leaving only ~19k of real history, and
`keepRecentTokens` (20k default) was *larger* than that margin, so every compact
wiped nearly all recent messages. Diagnosis trick: never sum `usage.input` across a
session (each turn accumulates); look at input *per turn* in the `.jsonl` — a
session that compacts shows drops to ~1.4k at ~50k, one that doesn't stays pinned
near the limit. The fix was **cutting packages**, not tuning compaction: removed
10/19 (goal-x, cc-safety-net, pi-fff, pi-pr, billion-context, context-mode,
plannotator, piolium, pi-lens, pi-farm) leaving 9. Base prompt 29.6k → **8.5k**
(−71%), which buys ~40k of history before the trigger and lets keepRecentTokens
fit. billion-context + context-mode also competed with pi's native compaction (the
startup banner even disabled billion-context's acp_delegate to avoid overlapping
pi-subagents) — dropping them left a single compression system.

**Costs of the 3 packages added back (measured, attr by subtraction on the same
agent dir, Qwen3.6-35B): hermes-memory +5.0k (11431→16424), goal-x +2.0k
(14387→16424), background-task +0.9k (15536→16424).** pi-hermes-memory uses
`memoryMode: policy-only` by default (short policy in the prompt, memory fetched
on demand with memory_search) — its +5k is the tool schemas, not memory content.
pi-goal-x: settings file is `~/.pi/agent/pi-goal-x-settings.json` or
`<project>/.pi/pi-goal-x-settings.json`; set `hideUnfocusedPrompt: true` to stop
the `[PI GOAL UNFOCUSED]` reminder on every request when open goals exist but none
is focused (default false = injects that reminder every request, a hidden prompt
tax). `auditorMaxToolCalls: 0` means UNLIMITED (0 or unset = no limit), NOT off —
don't use it to "disable" the auditor; the auditor defaults to the current session
model (one local model auditing itself = wasted tokens), pick "no auditor" in the
goal proposal dialog or `Ctrl+Shift+A` per goal instead. pi-background-task =
tmux-backed background task tools. Net after adding all 3: 16.4k base prompt (was
8.5k trimmed); trigger balance is with ctx 262144.


**Measure in the real agent dir, never in a copy.** A `cp -a ~/.pi/agent /tmp/pX`
probe is not equivalent: a `packages` entry whose module is missing from
`npm/node_modules` (a name typo, or a stale entry left after removing a plugin) is
resolved/fetched at startup, so identical copies flip between the full prompt and
the empty one (observed 14,977 and 1,399 tok in two consecutive runs, and a third
run that never finished because the fetch + 15k prefill blew a 300 s timeout). The
same phantom entry also inflates the real dir: deleting `billion-context` from
`packages` took the real profile from 18,165 to **11,786** tok (2× identical, MCP
connected), which is the difference between overflowing a 16384 window and fitting
it. After dropping a package, confirm three things: `pi-profile verify` PASS,
the module really gone from `npm/node_modules`, and the re-measured prompt.

