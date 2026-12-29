# Small local model + one tool: measured behaviour

Notes behind SKILL.md section 7, for a pi profile that exposes a single domain
tool to a 4B-24B local model (OVMS / LM Studio / llama.cpp).

## Classes of failure and what each points at

| Symptom | Where it comes from | Fix |
|---|---|---|
| Answer rephrases a title with a letter changed (Kolevzon to Kolevton, 22q13.3 to 22q13) | Model re-emitting long/rare strings from the tool result | Truncate titles (~90 chars), cap result lines (3), drop authors |
| Argument carries a mangled query (rolandica to rolawica / roleica / roladica) | Model *writing* a string, not copying one - happens at prompt >= ~2300 tokens | Shorter brief, fewer result lines, temperature 0; log the query to prove it |
| Invented identifier (11-char key where real keys are 8) | Identifier has to travel through the model | Replace with an ordinal index resolved in code |
| Invented tool name (zotero.cli get metadata ..., zoteroi) | Host-app brief promising a shell / a CLI | Rewrite the brief to name exactly one registered tool |
| Whole answer about page ranges | Pseudo-syntax injected into the tool result (a `// abrir: {"action":"read","n":1..3}` line) quoted back as domain content | Remove it; put literal call examples in the system prompt |

Prompt-size thresholds measured with LFM2-24B-A2B-int4-ov on OVMS: a ~1.5k-char
brief plus one tool schema is ~2.0k input tokens and gives a clean single tool
call with titles copied verbatim. Around 8k chars it still answers; at ~12k
chars it returns empty arguments and invented tool names. Corruption of copied
strings starts near 2300 tokens, before the tool-call decision itself breaks.

## Deterministic sampling

Set it per model in the profile spec, not in the host app:

```json
"models": [{"id": "LFM2-24B-A2B-int4-ov", "contextWindow": 16384, "maxTokens": 1024,
  "samplingParams": {"temperature": 0, "top_p": 1}}]
```

Prove it took effect by running the same prompt twice and diffing the final
assistant text; identical output is the observable signal.

## Instrument the arguments, do not eyeball them

Inside the tool implementation, append the raw argument before using it:

```typescript
import { appendFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

function logQuery(query: string, action: string) {
  try {
    appendFileSync(join(homedir(), ".pi", "zotero", "queries.log"),
      `${new Date().toISOString()}\t${action}\t${JSON.stringify(query)}\n`);
  } catch {}
}
```

Then `cat ~/.pi/<profile>/queries.log` after a probe: the query verbatim is
proof the argument survived; three variants of the same word is proof it did
not. This is the file to hand the user who says the model "invents words" - it
separates argument corruption from answer corruption.

## Reading pi session files

Session JSONL under `<agentdir>/sessions/<slug>/` does not use one message row
type across modes. Print `set(r['type'] for r in rows)` first; rows are
`type: "message"` on some paths and `type: "message_end"` on others. A parser
hardcoded to the other name returns zero rows and looks like "the session is
empty". Content blocks carry `type` (`text`, `toolCall`, `toolResult`) and
assistant rows carry `usage.input` / `usage.output` - the table (role, in/out,
stopReason, first 90 chars of text) is the fastest way to see where a run went
wrong.

## Multi-turn probes: `-p --session-id` is not the panel

`pi -p --session-id <id> "second turn"` continues the transcript but emits no
tool calls at all - even a plain search prompt comes back as prose and the
argument log stays empty. Do not read that as "the model will not chain tool
calls". Validate multi-turn tool behaviour through the real embedding (app
panel / `pi-acp` bridge) or against the HTTP API directly, and use the session
JSONL for evidence.

## Host-app brief

When the app ships its own system brief it overrides everything in the profile.
Find it by unpacking the extension bundle and grepping for the marker string the
panel uses (`unzip -o <app>.xpi -d /tmp/xpi && grep -rn <marker> /tmp/xpi`), then
replace it with a short one. A `pi.on("input", ...)` hook in an extension is the
structural place for that replacement; the shorter brief alone is usually what
removes the invented tool names.
