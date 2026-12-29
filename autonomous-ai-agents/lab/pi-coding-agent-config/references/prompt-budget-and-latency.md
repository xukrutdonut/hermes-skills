# prompt budget and latency for a local-model pi profile

Numbers from an Intel Arc iGPU served by OVMS (`Qwen3-30B-A3B-Instruct-2507-int4-ov`, MoE int4, one worker) with a Zotero chat profile. Use them as an order of magnitude, not as constants: re-measure on the current build.

## Where the input tokens go

| Configuration | `usage.input` |
|---|---|
| Nothing trimmed (~all builtins + packages) | ~24,000 |
| Three heavy builtins disabled (`codemode`, `llama.cpp`, `tool-search`) | ~6,400 |
| Also `packages: []` (floor of the pi system prompt + tools) | ~1,410 |
| Minimal 8192 profile (`packages: []`, no extensions, no codemode) + one bash tool call | 1,420 → 1,460 |
| `defaultTools` deny list for the same tools | unchanged (schemas still registered) |

One unused npm package (`pi-hermes-memory`) cost ~4,900 tok — ~78% of what was left after the builtin trim. Tool deny lists are free of charge but also free of effect.

## Measuring a profile whose own server is down

The prompt floor and tool-calling behaviour are properties of the *agent dir*, not
of the endpoint: the same schemas are sent to any OpenAI-compatible server. So a
profile can still be measured and proven while its target host is off — swap the
provider, run the probe, and the numbers transfer (tokenizer differences cost a
few tokens, not hundreds):

```
cp -a ~/.pi/<profile> $TMPDIR/piA
python3 - <<'EOF'
import json, os
d = os.environ['TMPDIR'] + '/piA'
st = json.load(open(d + '/settings.json'))
st['defaultProvider'], st['defaultModel'] = 'probe', '<model-on-a-live-server>'
json.dump(st, open(d + '/settings.json', 'w'), indent=2)
md = json.load(open(d + '/models.json'))
md['providers'] = {'probe': {'baseUrl': 'http://127.0.0.1:8006/v1', 'api': 'openai-completions',
  'apiKey': 'probe', 'models': [{'id': '<model>', 'contextWindow': 32768, 'maxTokens': 1024}]}}
json.dump(md, open(d + '/models.json', 'w'), indent=2)
EOF
PI_CODING_AGENT_DIR=$TMPDIR/piA pi --mode json -p "usa bash para ejecutar uname -m" > $TMPDIR/o.jsonl 2>&1
```

Replace `providers` wholesale, not just `defaultProvider`: `defaultModel` is
resolved *within* the provider (§2 of SKILL.md), so a model id that does not
exist under the swapped-in provider resolves to nothing and the probe exits 0 with
no usage. Read the last `usage` object in the stream — the first one is the
pre-tool-request and the `input` grows by the tool result (~40 tok for
`uname -m`) on the second. What this proves: the trimmed profile's floor, that
the `bash` builtin actually executes, and that the agent loop closes. What it
does not prove: that the intended host serves that window — that still needs
`pi-profile verify` with the host up.


## What prefill costs on this hardware

| Work | Time |
|---|---|
| Cold prefix ~4,000 tok, first token | ~32 s (~110–170 tok/s prefill) |
| Same prefix, different suffix (cache hit) | ~0.6 s |
| Cold prefix 6,343 tok | ~56 s |
| Decode | ~21 tok/s |

Prefix caching is exact-prefix: the moment anything early in the prompt changes, every turn pays full cold prefill again. Practical consequences:

- Per-turn cost is the *new* tokens only, so a chat gets slow when each turn appends a lot — tool results dominate. A single turn that adds ~2,100 tok of tool output makes every later turn pay for it.
- Cap tool output at the source (`--limit` small, compact/`--json`-free text) rather than shortening instructions; the instructions are one-time, tool results are per-turn.
- Latency is prefill, not the model being weak: turns measured 27–94 s for 7.8k–15.7k input tokens with tiny outputs (29–134 tokens).
- A big MCP tool schema set costs the same way for MCP clients (28 tools ≈ 29,800 chars ≈ 7,400 tok) but nothing for an embedded agent that shells out to a CLI instead of calling MCP tools — check which path the app actually uses before trimming MCP.

## Same profile shapes on a small dedicated GPU (Vulkan, 8 GB)

Lean profile, 1 npm package (`pi-web-access`), builtin `read/bash/edit/write`, no
extensions: `usage.input` = **3,094-3,120 tok** on the first turn, and the second
turn reports `cacheRead` ~3,111 with `input` 274-2,785 (only the new tokens are
billed to prefill). Budget the profile against 3.1k, not against the 1.4k floor of
a zero-package dir.

| Work (Radeon RX480, 608 MHz, ctx 16384, 1B-active MoE at 53 tok/s decode) | Time |
|---|---|
| Cold model load (first request after another model was hot) | 57-91 s |
| Turn 1: prefill 3.1k + tool call | 10-12 s |
| Turn 2: cache hit + ~800 tok answer | 20-25 s |
| Whole 2-turn agent run, one `read` + answer | 47 s |
| One tool call + one-line answer | 15.7 s |

Prefill on that card is 300-325 tok/s and decode 50-67 tok/s, i.e. the prompt is
2.2x more expensive per token than the first hardware table above and generation is
cheap by comparison — so the trim order inverts slightly: keep the prompt lean, but
do not spend effort shaving the 2k-token answer budget.

## Order of operations when a profile feels slow

1. Confirm no stale pi is holding the worker (§6 of SKILL.md) — a queued probe looks exactly like a slow model. This cuts both ways: if the diagnosing agent runs on the same single-slot server, its own probes are the queued load.
2. Read `usage.cacheRead` on the session's recent turns: warm = cacheRead ≈ whole context with tiny `input`. A collapse right after a config change or restart is prefix-cache invalidation — every turn pays full prefill until it re-warms (transient; full triage in `pi-slow-vs-hung-triage.md`).
3. Measure `usage.input` on the profile; if it is above a few thousand, find which package or builtin contributes.
4. Remove the package rather than denying its tools.
5. Restart the app/panel so the new profile is actually loaded, then re-probe.
6. Only then look at the server (context size, KV cache pressure, model choice).
