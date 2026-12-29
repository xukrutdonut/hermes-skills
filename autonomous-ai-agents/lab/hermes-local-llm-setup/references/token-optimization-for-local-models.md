# Token Optimization for Local Models

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Local models are free per-token but slow. Optimize to reduce wasted compute:

### Measure the prompt before touching the model

Measure prefill before blaming the model. For a named profile, back up its `config.yaml` owner-only, scope every edit with `hermes -p <profile>`, and compare fresh sessions in the same workspace:

```bash
hermes -p "$profile" --in "$workdir" prompt-size --json > "$audit_dir/prompt.json"
hermes -p "$profile" tools list
hermes -p "$profile" --in "$workdir" -z 'Responde únicamente OK.' \
  --usage-file "$audit_dir/usage.json"
```

Use `prompt-size` to separate the skills index, system prompt and tool schema sizes. Use the live usage file for `input_tokens`, `cache_read_tokens`, `api_calls` and `completed`. Compare the same workspace, model and prompt: workspace context can change the token count even with identical config. Compare cold against cold and warm against warm before attributing a latency change to the edit.

**Re-enable skills selectively, not whole categories.** Keep the `skills` toolset if skills are needed; adjust the profile's `skills.disabled` JSON array with `hermes -p <profile> config set --force skills.disabled '<json-array>'`, preserving unrelated entries. The always-on cost is the catalog, not the full skill body. Measure the idle cost first, then request a detail available only inside one enabled skill and confirm an actual `skill_view` tool result in the profile's `state.db` (`messages`, filtered by the usage file's `session_id`). A correctly named skill is not evidence that the model opened it.

Reference numbers measured on an Intel Arc iGPU (Qwen3-30B-A3B int4, OVMS):

| Prompt the run sent | Cold turn | Why |
|---|---|---|
| ~24.6k tok (full toolset) | 2m46s-3m49s | ~120 tok/s prefill on iGPU |
| ~19.5k tok (kanban/vault tools deferred) | ~2m46s | still tool-schema bound |
| ~7.6k tok (`-t terminal,file,web`) | 42s cold, 21.6s warm | usable |

Tool schemas are ~70% of the default prompt; the conversation and the skills
catalog are the small part. So shrink the TOOL SURFACE, not the context config.

Levers, in order of payoff:

1. **Defer whole toolsets behind tool_search** (keeps them callable, drops their
   schemas from every turn):
   ```bash
   hermes config set tools.tool_search.defer '["kanban_attach","kanban_complete","browser_vault_fill", ...]'
   ```
   `hermes config set` accepts a JSON-style list here. Deferring the ~20
   `kanban_*` + `browser_vault_*` tools cut 24.6k -> 19.5k. The value is clamped
   to a list; a scalar is ignored with a warning.
2. **Lean toolset** for the local model — `-t terminal,file,web` gives ~7.6k per
   launch. For a dedicated local PROFILE, cut it at the source instead of per
   launch: rewrite `platform_toolsets.cli`, which is the persistent list that daemon
   sessions (desktop, gateway) also read:
   ```bash
   cp -a ~/.hermes/profiles/<p>/config.yaml ~/.hermes/profiles/<p>/config.yaml.bak-$(date +%m%d-%H%M)
   hermes -p <p> config set --force platform_toolsets.cli \
     '["clarify","code_execution","delegation","file","memory","skills","terminal","todo","web"]'
   hermes -p <p> prompt-size --json     # expect tools.count and tools.json_bytes to drop
   hermes -p <p> tools list             # confirm which toolsets are now disabled
   ```
   Keep `file`/`terminal`/`web`/`skills`, `code_execution` and `todo`; drop
   `browser`, `kanban`, `cronjob`, `connections`, `session_search`, `homeassistant`,
   `mobile_device`, `image_gen`, `computer_use` on a 35b-class local profile. MCP tool
   catalogs do NOT cost schemas in the main prompt — Hermes keeps them in the deferred
   catalog behind `tool_search`, so leaving MCP servers configured is fine.
   Measured on a NInfer V100 (35b-A3B): 26->18 tools, 63.5->38.5 KB of schemas,
   21.2k->15.6k `input_tokens`, cold prefill 15.9s->11.7s, warm 1.9s (cache hit).
   A running `hermes gateway` caches the profile config at start and can be shared by
   several profiles (`hermes gateway list` shows one PID on several rows): restarting
   it applies the change, but warn first — other profiles inherit the restart. CLI
   runs (`-z`) pick the new config up immediately.
3. **Keep the prefix byte-identical** so the server's prefix cache stays hot.
   Any change to `model.default`/alias name, the date line, or the tool list
   invalidates the WHOLE prefix (cache hit was 0.24s TTFT vs 92s for the same
   12k prompt). A new session that repeats an old prompt shape is fast; a
   session started after a model rename pays full prefill.
4. Only then tune generation: compression thresholds, `agent.max_turns`,
   `prompt_caching.cache_ttl` (below).

Measure prefill directly with `scripts/prefill-ttft-probe.py` — it sends each
size twice (unique tag = cold, identical = warm) so you can prove whether the
cache is doing anything before blaming the model.

**Declared window x `compression.threshold` is what decides when compaction fires — check that product, not just the threshold.** A served model can announce a 256k window (`/v1/models`), so Hermes declares 262144 and `threshold: 0.3` never triggers until ~78k tokens: on a local model that means minutes of prefill before the first compaction and an apparent overflow. Halve the DECLARED window in the profile and force it past the server's own advertisement, then re-tune the threshold because halving the window doubles compaction frequency:
```bash
hermes -p <p> config set model.context_length 65536
hermes -p <p> config set model.aliases.<alias>.context_length 65536
hermes -p <p> config set model_overrides.custom.<served-model-id>.context_window 65536
hermes -p <p> config set compression.threshold 0.4   # 0.3 on a 64k window compacts every ~4k of conversation
```
The server's real `--ctx-size` is untouched by any of this; it only bounds Hermes' own budget (64k is the supported floor).

```bash
# Aggressive compression — compact context earlier
hermes config set compression.threshold 0.4      # default 0.5
hermes config set compression.target_ratio 0.15  # default 0.2
hermes config set compression.proactive_prune_tokens 2048

# Limit turns to prevent long loops on slow models
hermes config set agent.max_turns 60             # default 90/500

# Limit delegation iterations
hermes config set delegation.max_iterations 50

# Prompt caching — longer TTL means fewer re-computations
hermes config set prompt_caching.cache_ttl 10m

# Show token cost monitoring
hermes config set display.show_cost true
```

