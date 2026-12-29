# Coding agents (pi / Zotero Agent) against OVMS

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


OVMS speaks OpenAI-compatible chat on `http://127.0.0.1:8006/v1` (host port; `8000` inside the container), so a coding agent needs no plugin/bridge — just a provider block. In `~/.pi/agent/models.json`:

```json
"openvino-arc": {
  "baseUrl": "http://127.0.0.1:8006/v1",
  "api": "openai-completions",
  "apiKey": "ovms",
  "models": [{"id": "Qwen3-30B-A3B-Instruct-2507-int4-ov"}, {"id": "LFM2-24B-A2B-int4-ov"}]
}
```

### Hermes Agent wiring: `model.default` must be the exact OVMS model id

Two separate misconfigs produce the two classic errors, and both look like "context"
problems from the client side:

- `base_url: https://…:8006/v1` on an OVMS container published as plain HTTP →
  `APIConnectionError: Connection error.` retried five times, then "Provider unavailable".
  OVMS has no TLS of its own; the scheme must be `http://` unless a proxy terminates TLS
  in front. Test with `curl -sk https://host:8006/v1/models` (code 000 = nothing listening
  on TLS) versus `curl -s http://…` (200).
- A friendly model name (`openvino-qwen3-30b`) sent as the model id →
  `HTTP 404: {"error":"Mediapipe graph definition with requested name is not found"}`.
  OVMS matches the graph name, so the id must be `Qwen3-30B-A3B-Instruct-2507-int4-ov`
  (exactly as in `/v1/models`).

In Hermes, `-m <alias>` resolves `model.aliases.<alias>` (base_url/model/provider), but
`model.default` is used **as the model id itself** and only borrows `model.base_url` — an
alias key in `default` does not resolve. So set `model.default` to the real OVMS id and keep
the friendly alias only for `-m`. `custom_providers[].model` has the same rule.
Config is security-sensitive: `patch`/`write_file` refuse it, use
`hermes config set <key> <value>` (lists such as `custom_providers` need a direct edit).

Verify end-to-end, not just `/v1/models`: `hermes -z "Responde solo: OK"` (default model)
and a tool-using one-shot (`hermes -z "usa la herramienta terminal para ejecutar 'uname -r'"`)
must both answer. The 404 on `Mediapipe graph … not found` is the signature of a name
mismatch; `Connection error` is always the scheme/port.

- Model ids must match `/v1/models` exactly, including the `-int4-ov` suffix; a friendly alias is not accepted by OVMS.
- The embedding model (`nomic-embed-text-v1.5-ov`) must NOT be listed as a chat model.
- Verify end-to-end, not just the HTTP call: `pi -p "..." --model openvino-arc/<id>` should answer, and a tool-using prompt ("lee /tmp/f con tus herramientas") must return the file contents — Qwen3-30B int4-ov does emit usable tool calls through OVMS.
- The pi-acp bridge (Zotero Agent plugin) picks providers up automatically; confirm via `session/new` → `result.configOptions[0].options[].value` (`openvino-arc/<id>`).
- First token is slow when the MCP tool payload is big (see prompt-budget section): a 43-tool schema set costs ~95 s prefill on this iGPU.

### Validate tool calling before wiring a model into pi / zotero-agent

A chat template that merely mentions `tools` proves nothing. Run
`scripts/tool-call-probe.py <model_dir> [GPU]`: it renders the model's OWN template with a
real tool schema, generates with `apply_chat_template=False`, and prints the raw output.

- **Judge on the raw text, never on a regex for argument names.** A model that fabricates
  tool *results* also emits `"q": ...` inside them, so a JSON-args heuristic scores a pass.
  MiniCPM5-1B-int4 passes by that heuristic and is unusable in practice (malformed
  `name="..."` tags with no closing tag, invented results).
- **Each family emits its own syntax; OVMS only surfaces OpenAI `tool_calls` when a
  matching parser is configured.** LFM/MiniCPM emit Liquid-style
  `<|tool_call_start|>[fn(q="x", limit=5)]<|tool_call_end|>` with correct arguments —
  invisible to a JSON/Qwen parser. A model that reasons correctly and never emits the call
  (LFM3-1.7B at 512 tokens) is also a fail.
- Only after the probe emits a parsable call do you register the model in the OVMS config
  and add it to `~/.pi/*/models.json`.

See the architecture-screen and conversion-host sections above, plus `scripts/bench-ov-genai.py` for the tok/s calibration by active-parameter class.

