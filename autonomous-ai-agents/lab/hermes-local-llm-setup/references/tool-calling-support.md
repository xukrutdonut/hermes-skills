# Tool Calling Support

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Hermes requires OpenAI-format `tool_calls` in the response. Many small models generate text or XML instead. Test before configuring — see `references/tool-calling-and-sycl.md` for a test script and results table.

### Known results (LM Studio IPEX/SYCL, Q4_K_M quants, Intel Arc iGPU)

| Model | Tool Calling (curl) | tok/s | Native ctx | Good for delegation? |
|-------|---------------------|-------|------------|---------------------|
| ministral-8b-instruct-2410 | YES | 11.4 | 128K | **NO** — hallucinates results without calling tools as real subagent |
| qwen2.5-7b-instruct | YES | 12.1 | 32K (capped) | **NO** — llama.cpp caps ctx to 32K, Hermes requires 64K |
| qwen2.5-3b-instruct | YES | 20.9 | 32K (capped) | **NO** — same 32K cap |
| llama-3.1-8b-instruct | YES | 11.9 | 128K | **YES** — best option: native 128K, no cap, tool calling works in real subagent |
| hermes-3-llama-3.2-3b | YES | 21.0 | 128K | Maybe — needs 500 max_tokens, less capable |
| llama-3.2-1b-instruct | YES | 47.1 | 128K | Maybe — fast but less capable, needs 500 max_tokens |
| qwen2.5-coder-7b-instruct | YES | 11.9 | 32K (capped) | **NO** — same 32K cap |

All models tested with `lms load --gpu max -c 8192` (curl test) and on llama-sycl
SYCL container (real subagent test). Results may differ on Vulkan or CPU backends.

**CRITICAL — curl tool-calling test != real subagent tool use**: A model can pass
a basic curl tool-calling test (one tool, simple prompt) yet completely fail as a
Hermes subagent. Ministral-8b passed the curl test (returned `tool_calls` correctly)
but when used as a `delegate_task` subagent, it produced zero tool calls — going
straight from system prompt to final JSON, hallucinating all results (fake uname,
fake date, fake memory stats). The transcript showed only `start -> think -> final`
with no tool execution. **Always test with a real `delegate_task` call and verify
results against ground truth before trusting a delegation model.**

**CRITICAL — llama.cpp n_ctx_train cap**: Models trained with 32K context (e.g.
Qwen2.5-7B/3B) get capped by llama.cpp to 32768 even with `--ctx-size 65536` AND
`--rope-scaling yarn --yarn-orig-ctx 32768`. The server logs show
`"the slot context (65536) exceeds the training context of the model (32768) - capping"`.
This is a hard cap — YaRN RoPE scaling does NOT bypass it in current llama.cpp.
Hermes requires 64K minimum, so only models with native 64K+ training context
(Llama-3.1-8B: 128K, Llama-3.2: 128K) work for delegation.

