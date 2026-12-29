# 2b. A local model on ANOTHER host: provider + matching `contextWindow`

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Adding an OpenAI-compatible server that lives on a different machine is just a provider entry in `models.json` (`baseUrl`, `api: "openai-completions"`, any dummy `apiKey`, and `contextWindow` set to the server's real `-c`, not a guess). Give it a dedicated agent dir with an empty `packages`/`extensions` list and a wrapper script, because the user's global agent dir carries ~24k tokens of schemas that will never fit an 8k server window:

```json
{"providers": {"r480-rpi5": {"baseUrl": "http://192.168.0.80:1237/v1", "api": "openai-completions",
  "models": [{"id": "qwen3-4b-instruct-2507", "contextWindow": 16384, "maxTokens": 2048}]}}
  ```

  That window is the **server's real limit, measured on the hardware, not read off the
  VRAM**: on the RX480 node a 14,427-token prompt still prefils and answers (175 s,
  ~82 tok/s of prefill) and anything above 16,384 comes back as a clean HTTP 400
  `exceed_context_size_error` — so 16384 is honest, but the prefill is minutes long and
  that is another reason to keep the agent prompt small.

**Every provider needs `apiKey` — even a local one whose server ignores it.** pi spits `No API key found for <provider>. Use /login...` on the CLI, but worse: without `apiKey` the provider is not a valid `defaultProvider`, and setting only `defaultProvider` in `settings.json` makes pi **silently resolve the default to a model from ANOTHER provider's stored catalog** (`<dir>/models-store.json` — e.g. with an `openrouter` oauth entry present, the default landed on `openrouter/moonshotai/kimi-k2.6`, a model never declared in `models.json`). A default probe that returns a provider/model you did not define means a provider is missing its key. For local OpenAI-compatible servers put any dummy `apiKey` in `models.json` (RustingStrata `:8080` answers with no auth; `"apiKey":"rustingstrata"` works) — the key in `auth.json` path applies to cloud providers, and a local server that validates nothing still needs the field present.

Add a new local provider then re-probe the DEFAULT (`--mode json -p ... < /dev/null`, no explicit flags) before trusting it: the explicit `--provider X --model Y` probe passes even when the default silently points elsewhere, so the default probe is the one that catches the missing-key fallback.

**Point the provider at the retry proxy, not at the raw server**, when the hardware
intermittently loses the device (RX480: `decode() failed ... resetFences ErrorUnknown`).
The proxy sits in front of llama-server (`:1237` → `:1235`) and replays the request
while the node recovers; the raw port returns a hard 500 the client shows as a crash.

`~/.local/bin/pi-r480` = `PI_CODING_AGENT_DIR=$HOME/.pi/r480 exec /usr/bin/pi "$@"`, with `defaultProvider`+`defaultModel` in that dir's `settings.json`. Verify with a tool-calling probe, not just a text one (`--mode json -p "usa bash para ejecutar uname -m"`): a trimmed profile measures ~1.1–1.4k input tokens (exact number depends on which builtins remain and on the tokenizer) and a working `bash` tool call, which is the proof the remote server handles tools.

