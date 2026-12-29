# Prompt cost and fast profiles

Every turn pays a fixed prompt bill before the model produces a token: system
prompt, tool schemas, skills index, memory files. On cloud models that is
invisible; on a local model with slow prefill it is the whole user experience.
A 35B MoE doing ~284 tok/s prefill turns a 20k-token prompt into ~70 s before
the first token. Never estimate this — measure it, then trim.

## Measure before and after (the only reliable method)

`--usage-file` records the real `input_tokens` the provider billed, so one
trivial query exposes the entire fixed overhead:

```bash
hermes -p <profile> -z 'Responde solo: ok' --usage-file /tmp/base.json
python3 -c "import json;print(json.load(open('/tmp/base.json'))['input_tokens'])"
```

- Add `-m <alias>` to smoke-test a profile whose default model is currently
down (local engine off); use the same alias for every A/B run so the tokenizer
is constant.
- The query must be trivial and one-shot so no tool results or history inflate
the count.
- To attribute cost per toolset, disable everything, then enable one set at a
time and re-measure. `hermes tools disable a b c` writes all of them at once;
disabling the others never enables the one you keep — call
`hermes tools enable <name>` explicitly or you measure the same floor twice.

Measured on a stock CLI profile (base with zero toolsets = 1,624 tokens):

| toolset | input_tokens alone | delta |
|---|---|---|
| (none) | 1,624 | — |
| clarify / context_engine | 1,624 | 0 |
| todo | 3,333 | +1,709 |
| code_execution / web | 3,458 | +1,834 |
| browser | 3,439 | +1,815 |
| kanban | 3,884 | +2,260 |
| delegation | 3,746 | +2,122 |
| session_search | 4,016 | +2,392 |
| terminal | 4,135 | +2,511 |
| file | 4,299 | +2,675 |
| connections | 4,630 | +3,006 |
| cronjob | 4,997 | +3,373 |
| memory | 5,989 | +4,365 |
| skills | 6,153 | +4,529 |

Deltas are not perfectly additive (shared preamble), but they rank the cuts.
`memory` and `skills` are the two most expensive and least needed on a
throwaway operational profile; `terminal`+`file`+`code_execution`+`web` together
land around 6.6k.

Same alias, same trivial query, measured at each stage of the build-up:

| step | input_tokens |
|---|---:|
| `profile create --clone` | 20,154 |
| toolsets cut to terminal/file/code_execution/web | 6,629 |
| + `skills` toolset with an empty index | 7,938 |
| + 6 relevant skills kept in the index (shipping config) | 8,059 |

That is the ~60 % cut, and the last row is the one to run with: the index rows
for a handful of relevant skills cost ~1.4k but are what makes on-demand
loading discoverable. Re-measure after every config change — and pass
`-m <cloud alias>` for the probe, because a profile whose `model.default` is a
stopped local engine just hangs instead of answering.

## Building a minimal profile for a slow local model

```bash
hermes profile create <name> --clone --description '<what it is for>'
```

`--clone` copies config.yaml, .env, SOUL.md, skills and installed plugins but no
messaging channels (two profiles on one bot token collide), and creates a
wrapper script `~/.local/bin/<name>`. Then, per profile:

```bash
hermes -p <name> tools disable browser skills memory session_search todo kanban \
  delegation cronjob context_engine connections clarify
hermes -p <name> config set model.default <alias>
hermes -p <name> config set model.aliases.<alias>.context_length 32768
```

## Tools and skills: what actually governs the prompt

- **A top-level `toolsets:` list in config.yaml does NOT control what is
exposed.** Setting it to `[]` changed the measured prompt by 0 tokens. Use
`hermes tools enable|disable <set>`; verify with `hermes tools list | grep ✓`.
- **`skills.disabled` (a YAML/JSON list of names) is what shrinks the skills
index.** Setting it to every skill name except the ones you want drops the
index from ~8.6k chars (~2.4k tokens) to ~1.3k chars. `hermes config set`
accepts a JSON array for it even though it warns "not a recognized config key"
— the code path (`agent/skill_utils.get_disabled_skill_names`) does read it.
- Keep 4-8 genuinely relevant skills enabled rather than zero: the index rows
are cheap (~55 tokens each) and are the only way the agent discovers names.
`hermes-agent` is an essential skill and can never be disabled.
- `skill_view` resolves names ignoring the disabled/platform gates, so a
skill can still be loaded on demand once the user names it. But `--skills
<name>` refuses a disabled skill (`unknown_skill`) — do not promise preload
for names you disabled.
- Turning the `skills` toolset off removes the index *and* the skill tools
  (+4,529 → 0). That is the fastest option, at the cost of no in-session skill
  loading.
- Disabling the `memory` toolset also drops `MEMORY.md`/`USER.md` from the
  prompt — the measured +4,365 is the tool schema *plus* the injected memory
  files, so such a profile starts amnesiac by design. Say so when handing it
  over; to get the notes back without the toolset, copy them into
  `~/.hermes/profiles/<name>/memories/` and expect the tokens to return.

## Two knobs that look like prompt savings but are not

- `model.aliases.<x>.context_length` does not change the prompt; it changes how
much history is kept before compression. Set it to what the engine actually
serves (`--max-context`) so Hermes never sends more than the server accepts.
- Reducing `agent.max_turns`, `terminal.timeout` or the skin is cosmetic for
  latency.

## Close the loop on the server side

The trim only pays off if the engine is launched to match: same context window
as `context_length` (`--max-context` and friends), a single concurrent slot when
one client is talking to it — a speculative decoder serves one stream, so extra
slots only split bandwidth — and a warm-up request against the engine's model
endpoint after start, so cold artifact load is not mistaken for prompt cost.

