# Delegation Model Selection (Deep Dive)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Choosing the right local model for `delegate_task` subagents requires meeting three
independent criteria simultaneously. See `references/delegation-local-llm.md` for
the full troubleshooting guide and verification procedure.

### OVMS single-container delegation (shared iGPU)

When delegating to a small local model on an Intel Arc iGPU via OVMS, **run one OVMS container**, not two:

- **One OVMS container (`--max_num_seqs 2`) beats two containers sharing the iGPU.** Splitting 2 concurrent requests across two OVMS processes prevents continuous batching across the process boundary, duplicates weights and KV cache, and was ~27% slower cold (14.01s vs 17.73s) and ~60% slower warm (6.70s vs 10.75s) on `Qwen3B-4B-int4-ov`. Raising `--max_num_seqs` to `4` gave no win and slightly regressed warm `n=4` (7.60s vs 8.67s).
- **Use `delegation.backend: default` with a named `providers.<name>` entry** when all subagents share one OVMS endpoint:
  ```bash
  hermes -p <profile> config set --force providers.ovms-subagent '{"api":"http://127.0.0.1:8006/v1","discover_models":false,"models":["Qwen3B-4B-int4-ov"],"extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}'
  hermes -p <profile> config set delegation.backend default
  hermes -p <profile> config set delegation.provider ovms-subagent
  hermes -p <profile> config set delegation.base_url http://127.0.0.1:8006/v1
  hermes -p <profile> config set delegation.model Qwen3B-4B-int4-ov
  hermes -p <profile> config set delegation.max_concurrent_children 1
  hermes -p <profile> config set delegation.compression_threshold_tokens 20000
  ```
- **One slow 4B model cannot serve 2 concurrent subagents — set `max_concurrent_children 1`.** With OVMS serving a single Qwen3B-4B, dispatching 2 subagents in parallel competes for the one GPU slot: both die with ``Operation interrupted: waiting for model response (~60s elapsed)`` (the ~60s open-response/aux no-progress guard) before prefill of the agent system prompt finishes. A single subagent completes (~58s). `max_concurrent_children 2` buys nothing when there is one model and one GPU — drop it to 1 and have the orchestrator delegate sequentially (wait for each child before launching the next).
- **If using `advanced-delegation` (`delegation.backend: model_map`) across genuinely separate GPUs/servers**: put engine-specific `extra_body` (such as `enable_thinking: false`) on each named `providers.<name>` entry; `model_map` does not inherit global `delegation.request_overrides` into named routes and drops inline option mappings. Enable `delegation` on the profile and test in a fresh session (existing sessions pin their prior schema).
- **Context & overrides**: OVMS `/v1/models` may omit context length, causing Hermes to assume 131K (`qwen` family default). Keep `delegation.compression_threshold_tokens` well below the IR's actual `max_position_embeddings` (e.g. `20000` for a 40960-token IR). If you set `model_overrides`, key it under the *named provider* (`model_overrides.<provider>.<model>.context_window`), not `custom`.
- **Route the profile's context compactor to a dedicated small servable, not the main/delegation model.** The always-on prompt still loads with the conversation length, so on a 64K main model lower `compression.threshold` (0.35) and raise `proactive_prune_tokens`; and route the actual compaction work to a second, cheap servable in the SAME OVMS container so it queue-isolates from delegation (same GPU motor, separate generation state — hardware isolation is impossible on one Arc):
  ```bash
  hermes -p <profile> config set --force auxiliary.compression.provider custom
  hermes -p <profile> config set --force auxiliary.compression.base_url http://127.0.0.1:8006/v1
  hermes -p <profile> config set --force auxiliary.compression.model <small-servable-id>  # e.g. LFM2.5-350M-int8-ov
  hermes -p <profile> config set --force compression.threshold 0.35
  hermes -p <profile> config set --force compression.proactive_prune_tokens 4096
  ```
  A tiny 350M int8 compacta bastante bien y no compite con la delegacion; caveat: es tunel pequeno para resumenes de alta fidelidad (subir a un 8B si la calidad del resumen importa).
- **Small-model subagent reliability**: Keep briefs short and explicit; omit `output_schema` for simple 4B tasks because complex schemas can cause the child to skip tools and invent fields. In a fresh profile session, send one `delegate_task` call with two independently generated files containing distinct codes not present in the task text. Join child `sessions` by `parent_session_id`; check the model/endpoint, overlapping `started_at`/`ended_at` intervals, and the expected reasoning setting. Confirm each child has its own `read_file` result in `messages`; compare the exact codes, ignoring Markdown wrappers only. Report child runtimes separately from total parent wall time.

### Three Required Criteria

1. **Tool calling in real subagent context** — not just a curl test. The full
   Hermes subagent system prompt (much larger than a curl test) can cause models
   to skip tool calls entirely and hallucinate results. Verify by dispatching a
   real `delegate_task` with a task whose result you can check against ground truth.

2. **Native training context >= 64K** — llama.cpp hard-caps to `n_ctx_train`
   regardless of `--ctx-size`, `--rope-scaling`, or YaRN settings. Only
   Llama-3.1/3.2 family (128K native) qualify among common local models.

3. **Server actually loads with >= 64K** — check server logs for
   `n_ctx_slot = 65536` (good) vs `capping` (bad).

### Recommended: Llama-3.1-8B-Instruct

- 128K native training context (no cap)
- Tool calling works in real Hermes subagent (verified)
- ~3.7-11.9 tok/s on Intel Arc SYCL (acceptable for background subtasks)
- Q4_K_M quant ~4.6GB, fits in iGPU shared memory

### Switching Models on llama-sycl Container

When the model filename has spaces (common in LM Studio-downloaded GGUFs),
Docker env vars fail silently. Create a symlink without spaces:

```bash
# In the models directory (host side, mounted as /models in container)
ln -s "Llama-3.1-8B [Intel 3.7tok-s].gguf" "/path/to/models/local/Llama-3.1-8B-Instruct/llama3.1-8b.gguf"
```

Then recreate the container with `MODEL=/models/local/Llama-3.1-8B-Instruct/llama3.1-8b.gguf`.

For flags not supported by the entrypoint env vars (e.g. `--rope-scaling`), override
the entrypoint:

```bash
docker run -d --name llama-sycl [volume/device flags] \
  --entrypoint /bin/bash \
  llama-sycl-llama-sycl:latest \
  -c 'source /opt/intel/oneapi/setvars.sh --force 2>/dev/null && \
      export LD_LIBRARY_PATH="/opt/llama-server:$LD_LIBRARY_PATH" && \
      exec /opt/llama-server/llama-server \
        --model "/models/local/Llama-3.1-8B-Instruct/llama3.1-8b.gguf" \
        --host 0.0.0.0 --port 8080 --ctx-size 65536 --n-gpu-layers 999 \
        --parallel 1 --batch-size 1024 --ubatch-size 512 --flash-attn on \
        --threads 8 --cache-type-k f16 --cache-type-v f16 --jinja --no-webui'
```

