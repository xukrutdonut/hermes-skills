# Guardrails & Connecting a Local Guard Model

## What Hermes actually does for guardrails (full map)

| Layer | Config / key | Kind | Model-based? |
|---|---|---|---|
| Dangerous-command approval | `approvals.mode` (`smart`/`manual`/`off`) | Prompts/auto-approve/deny | aux LLM classifies shell commands |
| Tool-loop detection | `tool_loop_guardrails` (warnings/hard-stop) | Heuristic (repeated failures, no progress) | no |
| Empty-response guard | `agent.empty_response_guard` | Heuristic | no |
| Secret / PII redaction | `security.redact_secrets`, `privacy.redact_pii` | Regex scanning of tool output + gateway messages | no |
| Command allowlists | `command_allowlist`, shell-hook allowlist | Static gates | no |
| Native guardrails | `providers.bedrock.guardrail` | AWS Guardrails | yes — **but only when provider=`bedrock`, managed in AWS cloud, not your local model** |

**There is NO hook that takes a local/openai-compatible guard model (Llama-Guard, Qwen3-Guard, etc.) straight into the agent loop.** If a user wants a local NPU/OpenVINO guard model to protect Hermes, do not claim there is a "rails" plugin or a built-in "guard model" toggle — there is not. The only model-driven guardrail is Bedrock's, and it is cloud-only, not pointable at a self-hosted endpoint.

## Wiring a local guard model: write a plugin that calls your endpoint

Hermes exposes plugin hooks that fire on the agent path (docs `user-guide/features/hooks.md`, shipped catalog). Use these to make a local guard model actually gate the loop:

- `pre_llm_call` (Directive/control) — fires once per turn before inference. Full user message + conversation history. Return `{"action": "block", "message": ...}` to end the turn **before** any LLM call → the input-moderation point. The guard must be served OpenAI-compatible (e.g. OVMS on `device=NPU`, 1B–1.5B INT4, static shape) at `http://127.0.0.1:<port>/v1`.
- `transform_llm_output` (Transform) — runs before `post_llm_call` and final delivery; first non-empty string replaces the response → the output-moderation point.
- `pre_tool_call` (Directive/control) — fires before a tool executes; any valid `block` wins → block specific dangerous tool invocations. **Fail-closed**: if the callback raises or outlives `plugins.hook_callback_timeout` it blocks the tool.

Register in `register()`: `ctx.register_hook("pre_llm_call", my_guard)`. Python callbacks on timeout-bounded hot-path hooks are abandoned if they exceed `plugins.hook_callback_timeout` (default 30 s, max 600).

## Pitfalls

- **Never recommend a Hermes guardrail/plugin by name from memory** — verify it exists in the shipped plugin catalog (`plugins/`, `plugin-catalog/`) and docs. Recommending a non-existent "rails" plugin under the guardrail umbrella is the failure this skill's Scope & Verification guards against.
- **`pre_llm_call` is fail-open in practice for latency** — a slow guard can be abandoned on timeout and the turn proceeds. Keep local-guard inference < ~1 s (static shape, small 1B model) or accept that it degrades to a best-effort filter rather than a hard gate.
- **`pre_tool_call` is the only hook that blocks hard** (fail-closed on hang/raise). For true enforcement semantics, put the guard here or on `pre_llm_call` and treat output filtering as best-effort via `transform_llm_output`.
