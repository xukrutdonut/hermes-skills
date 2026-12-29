# 2h. A tiny model "won't clone / won't write": tool competition, not tools missing

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Symptom: the agent prints `git clone ...` inside a fenced code block (or answers
"repositorio clonado" while nothing exists on disk) and then reports ENOENT for
paths it guessed. With `pi-web-access` installed, `fetch_content` advertises
"GitHub repos" and clones into an ephemeral per-process dir
(`/tmp/pi-github-repos/runtime-XXXX/...`) that is wiped when pi exits, so the
follow-up `read` fails and the model invents a second path.

Diagnose from the session log, not the model's prose: count tool calls per name in
`<agentdir>/sessions/<cwd-slug>/<session>.jsonl` (`message.role == "assistant"` →
`content[].type == "toolCall"`). A run with `read`+`fetch_content` and **zero**
`bash`/`write` calls is a tool-selection failure; `bash` was in `toolsAdded` all
along, so nothing is misconfigured.

Cause: a small model (granite-4.0-h-tiny, qwen3-4b) drifts to whatever non-shell
tool exists. Removing `fetch_content` alone is not enough — the next test used
`web_search` and then `write` of a shell script; only removing *all four* web tools
(`web_search,source_check,fetch_content,get_search_content` via `--exclude-tools`)
made it call `bash`.

Preferred fix (keeps web search): a short append-system-prompt wired into the
wrapper, ~500 chars is enough and does not break tool calling —
`spec.appendSystemPrompt` in the profile spec renders as
`exec pi --append-system-prompt "<repo>/<file>" "$@"`. Content that works:
clone only with `git clone URL ABSOLUTE_PATH`, never `fetch_content` for repos,
never answer with commands in code blocks, write with `write`/`edit`, and on ENOENT
verify the real path with `bash` first. Verified end-to-end on granite-4.0-h-tiny:
clone into the absolute dest succeeded and `write`+`edit` on an unrelated task still
worked.

### A reasoning model answers an OPEN order with intent text, no tool call

Distinct from the two loop cases above: with thinking off, a reasoning/Distill model
(empero Distill, Flash-Next) given an open-ended order ("completa la configuración",
"continúa", "revisa el estado") replies with a statement of intention — `Voy a
revisar ...` — as a plain assistant `text` message with `finish/stopReason=stop`, never
calling a tool, and pi waits forever. The model reads the vague order as "tell me your
plan" because nothing in its prompt forbids it; a concrete order (`ejecuta X`, `llama
a bash y haz Y`) does get a tool call. Diagnosis: last assistant message is intent
text + stop, ZERO toolCall entries, and the server log shows no further request.

Trigger beyond vagueness: **tool DENSITY flips the same model into intent-text**. Measured on
Flash-Next with the identical open order: 3 tools declared → `finish=tool_calls` with action;
~46 tools declared → intent text + `finish=stop`, no call. A reasoning model with a huge toolset
reads the order and "answers politely" instead of choosing among too many schemas; a concrete order
still gets a tool call but that is not a usable workaround for real tasks. When diagnosing, read
the server log's `tools=N` per request (`docker logs rs-serve | grep request:`) — if N is in the
forties, the first fix is purging packages, not touching the model: trim `settings.packages` to the
5-6 that produce the tools you actually call (measure usage per tool name from the session `.jsonl`),
re-probe with the same order, and confirm `tools=N` dropped before blaming the model family.

**Order of diagnosis: the server log is the judge, and it is cheaper than the model family.** Before
purging packages or swapping models on an "intent text / se corta" complaint, read the engine's log
for the user's request (`docker logs rs-serve | grep -E 'request:|done:'`) and separate the two
patterns — they need opposite fixes: (1) every request ends with a `done:` carrying a `finish=`
(tool_calls or stop) → the engine is fine and the model really is declining tools → density / SYSTEM.md
work applies; (2) the log ends at `sampling:` with NO `done:` ever, process at ~57% CPU, and the client
eventually cancels (`finish=cut 0 tok`) → the ENGINE is hung, caused by a flag baked into the serve CMD
(`--ctx` global), and no model/prompt change will help (rustingstrata-v100-ops: pitfall of `--ctx`
horneado). A user who says "antes funcionaba, algo ha cambiado" after a server re-render is describing
(2): compare the current `docker inspect rs-serve --format '{{.Config.Cmd}}'` against the minimal CMD in
rustingstrata-v100-ops (no `--model/--ctx/--mtp-model` baked) BEFORE touching models or packages.

Fix (all three, since they stack):
- A `SYSTEM.md` in the agent dir that forces action — a short rule list works
  (verified on the general agent): "usa las herramientas para realizar la petición,
  no respondas solo `voy a revisar/hacer X`; ejecuta la primera acción concreta; ante
  una orden abierta elige la herramienta apropiada y llámala YA; el texto va DESPUÉS
de ejecutar". The profile spec has `appendSystemPrompt` for this (`exec pi
--append-system-prompt <file>`), or just drop a `SYSTEM.md` in `~/.pi/<agent>
_agent>/`.
- Tell it to use the `~/.ssh/config` Host aliases (`ssh hostinger`) instead of
  hand-writing `ssh -p <port> user@host '...'` — a nested multi-level shell quote
dies under json-serialized tool args (see the uninformative-result rule below) and
that is what turns the SSH step into a retry loop.
- Keep `--think false` on the serving engine (`rs-serve`) AND `defaultThinkingLevel:
off` in the pi profile; a request can re-enable thinking it ignores otherwise.

A regular, non-reasoning small model with the same symptom (intent text, no
tool call) usually has `bash` missing from `defaultTools` — check both before blaming the
model family.

**The user prefers to run the interactive pi session himself once the state is prepared**
("lo pruebo yo"): diagnose with non-interactive probes (`--mode json ... < /dev/null`) and
server-log reads, prepare the environment (server loaded, defaults set, packages purged), then
hand over the live session instead of driving it. Do not fire repeated interactive probes from
your side after he said he will test it — report state and wait for his verdict.

### A model repeating the SAME tool call is seeing an uninformative result

When the session log shows the identical `bash`/tool call (same args) N times in
row, do NOT blame the model's loop logic — the tool result it gets back is not
letting it see the real failure. OpenSSH's post-quantum banner is the canonical
case: `ssh` prints the WARNING banner to stderr and the harness shows only the
banner + `exit 255` while the true error (auth, timeout, quoting) is swallowed.
The model then retries the exact command. Diagnosis: read the `toolResult`/`tool`
message content in the `.jsonl`, not the tool calls — if it is banner + bare exit
code, the tool output is the bug. Fixes: add `-o LogLevel=ERROR` (kills the
banner, keeps ssh errors) or `-o BatchMode=yes` for non-interactive hosts; and
for nested/shell-quoted commands prefer a helper script or ssh config alias
(`~/.ssh/config` Host entry) over inline multi-level quoting that the JSON
serialization of tool args mangles. Probe the raw command in the harness's own
shell first (`pi --mode json -p "ejecuta: ... ; echo EXIT=$?"`, stdin `< /dev/null`)
— a command that works in your terminal can fail under the harness's quoting.
A separate cause of the same symptom: a reasoning model in a thinking loop (see
rustingstrata-v100-ops: serve `--think false`) — that repeats the same THINKING
text instead of tool calls, so check which one repeats before changing anything.

**`web_search` over an empty SearXNG result is the same loop; two distinct causes.** Check the backend BEFORE blaming the query, because both produce the identical "model repeats one or a few queries forever" session:

1. *Query shape.* When the query carries quotes/mayúsculas/acentos, a self-hosted SearXNG (raw `/search?format=json`) often returns a clean `0 results` object — the result is *informative*, so the model has nothing to fix and retries the IDENTICAL query indefinitely (observed 87× single query in one session; `curl` the same query confirms `results: []`). Non-Latin or quoted queries fail SearXNG's tokenizer matching. Guard it in the agent's SYSTEM.md: never repeat the same query, reformulate ONCE (drop quotes/caps/acentos, plain lowercase keywords), and within 2 failed attempts stop and answer with what you have.
2. *Backend engines dead, not the query.* On `use_default_settings: true`, SearXNG queries every default engine (google, duckduckgo, brave, wikipedia…) and returns a clean `0 results` object when they are all down — even for a plain lowercase query. Diagnose per engine: `curl --get <searxng>/search --data-urlencode 'q=<plain>' --data 'format=json' --data "engines=<name>"` and count `results:`; the engine returning >0 is the live one (bing is a common lone survivor). Fix in `settings.yml`, not the prompt: an explicit top-level `engines:` block with `- name: <live>` + `disabled: false` and `disabled: true` on the rest, then `docker restart searxng`. `use_default_settings.keep_only: {engines: [...]}` does NOT reliably restrict the queried set — use the explicit list. Edit the mounted host `settings.yml`, not inside the container, and re-verify with a plain unparameterised query after restart.

Order for "web_search en bucle" on a self-hosted engine: (a) `curl` one plain query to check the backend answers at all, (b) per-engine probe to find the live engine and restrict to it, (c) only then look at query shape / retry-limit rules — not `toolExposure`.

### Promoting a faster local model: test fidelity, not only decode

A candidate that doubles decode can still be the wrong `defaultModel`. Before
promoting it, run two agent turns that force a tool call **and** an aggregation over
a file (count the lines of a script; average a numeric field of a JSON with ~4
entries) and check the arithmetic yourself. Measured on the same node: a 1B-active
MoE (LFM2.5-8B-A1B, 66 tok/s decode) called `bash`/`read` correctly and was 3x
faster per turn, but dropped a row and returned a wrong mean twice in a row, and
once answered `0` for a `systemctl | wc -l` that printed 6; the 32 tok/s MoE hybrid
(granite-4.0-h-tiny) got both right. Promote only when both probes pass, and keep
the rejected candidate as a second model in the same provider so the user can
switch from the panel instead of you re-editing specs.

Related, and independent of the model: a profile whose `defaultModel` is **not** the
node's warm/probe model pays a full model reload (60-90 s) on its first turn and
again whenever the node's watchdog reloads the other one. The default model of the
profile and the node's `WARM_MODEL`/`WATCH_MODEL` are one setting in two repos —
change them together.

