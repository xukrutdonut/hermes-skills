# Multi-Instance Setup (Parallel GPUs)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


When the user has two or more LLM servers on different ports (e.g., one per GPU), configure:
- **Instance 1** (port 1234) as the main model
- **Instance 2** (port 1235) for delegation/subagents

This lets the main conversation and delegated subtasks run on separate GPUs in parallel.

### Step 1: Main model on Instance 1

```bash
hermes config set model.provider custom
hermes config set model.base_url "http://127.0.0.1:1234/v1"
hermes config set model.api_key "lm-studio"
hermes config set model.default "hermes-3-llama-3.2-3b"
hermes config set model.context_length 65536
```

### Step 2: Delegation to Instance 2

```bash
hermes config set delegation.provider custom
hermes config set delegation.base_url "http://127.0.0.1:1235/v1"
hermes config set delegation.api_key "lm-studio"
hermes config set delegation.model "hermes-3-llama-3.2-3b"
hermes config set delegation.max_concurrent_children 2
# CRITICAL: override context if the server reports <64K (see pitfall #18)
hermes config set delegation.context_length 131072
```

When `delegate_task` is used, subagents route to Instance 2 automatically. The main conversation stays on Instance 1. Both GPUs work in parallel without competing.

### Step 3: Per-instance model aliases

Aliases carry their own `base_url`, so one config can front several servers. `hermes config set` writes the nested keys for you — no YAML surgery needed:

```bash
hermes config set model.aliases.local27.base_url http://127.0.0.1:8200/v1
hermes config set model.aliases.local27.model    qwen3.8-27b
hermes config set model.aliases.local27.provider custom
hermes config set model.aliases.local27.context_length 32768
hermes config get model.aliases.local27     # verify what landed
```

A short-form alias (just a model id) inherits `model.base_url`; give every alias its own `base_url` when it points at another port. To rewrite the whole aliases mapping at once, plain Python (`yaml.safe_load` / `yaml.dump`) still works — only the `patch` tool refuses config.yaml.

```python
import yaml
with open('/home/arkantu/.hermes/config.yaml', 'r') as f:
    config = yaml.safe_load(f)

config['model']['aliases'] = {
    # Instance 1 — GPU 1 (port 1234) — main model
    'arc3': {
        'model': 'hermes-3-llama-3.2-3b',
        'provider': 'custom',
        'base_url': 'http://127.0.0.1:1234/v1',
    },
    'arc8': {
        'model': 'meta-llama-3.1-8b-instruct',
        'provider': 'custom',
        'base_url': 'http://127.0.0.1:1234/v1',
    },
    # Instance 2 — GPU 2 (port 1235) — delegation
    'amd3': {
        'model': 'hermes-3-llama-3.2-3b',
        'provider': 'custom',
        'base_url': 'http://127.0.0.1:1235/v1',
    },
    'amd8': {
        'model': 'llama-3.1-8b-instruct',
        'provider': 'custom',
        'base_url': 'http://127.0.0.1:1235/v1',
    },
}

with open('/home/arkantu/.hermes/config.yaml', 'w') as f:
    yaml.dump(config, f, default_flow_style=False, allow_unicode=True, sort_keys=True)
```

Use `/model arc8` or `/model amd3` in a session to switch.

### Step 4: Make the endpoint appear in the `/model` picker

`model.aliases` only makes a name resolvable from the command line (`hermes chat -m local27`). The `/model` menu does **not** read it: its rows come from `custom_providers:` (legacy list) or `providers:` (v12+), each probed live against its `base_url`. An alias without a provider entry is usable but invisible in the menu — which reads to the user as "it isn't configured".

```bash
# `config set` coerces the literal to a real list (custom_providers is a known list container)
hermes config set custom_providers '[{"name":"local27","base_url":"http://127.0.0.1:8200/v1","model":"qwen3.8-27b"},{"name":"lms27","base_url":"http://127.0.0.1:1234/v1","model":"qwen/qwen3.8-27b"}]'
```

- Declare `model` in the entry: the row then exists even while the server is stopped. An entry lacking `name` or `base_url` is dropped by the dedupe in `get_compatible_custom_providers`.
- An entry whose `base_url` is LM Studio's own `:1234` merges into the built-in "LM Studio" row — correct, not a bug.
- Verify the menu without opening the TUI (works even with the server down):

```bash
python3 ~/.hermes/skills/autonomous-ai-agents/hermes-local-llm-setup/scripts/picker-rows.py
# current: ollama-cloud | deepseek-v4.1-flash:1017
# ollama-cloud             user=False n= 27 url=-  [...]
# lmstudio                 user=False n=  0 url=-  []
```

The script re-execs itself with Hermes' bundled interpreter (`~/.hermes/tools/python-*/bin/python3`
— what `~/.local/bin/hermes` execs) because the repo imports `ruamel.yaml` and the system
`python3` has no such module (`ModuleNotFoundError: No module named 'ruamel'`). There is no
`~/.hermes/hermes-agent/venv/`; do not go looking for one. The printed rows are exactly the
`providers:` + `custom_providers:` entries plus credential-backed built-ins, so deleting an
entry from config deletes its row — see `references/model-picker-menu-edit.md` for pruning.

- The picker context is cached per process: existing sessions keep the old list — restart `hermes` after editing.

### Step 5: Swap the active engine for A/B testing (keep the old one reversible)

To point the profile at a NEW local backend while keeping the previous one one-edit away, do three
config edits together — the active model block at the TOP of `model:` (the flat `default`/`provider`/
`base_url` keys, not inside `aliases:`) is what actually selects the engine, so an alias or `providers:`
entry alone does not switch reality:

```yaml
model:
  aliases:
    <name>:
      provider: <provider-name>
      base_url: http://127.0.0.1:<PORT>/v1
      model: <served-model-name>
      context_length: 65536
      api_key: <same-key>      # vLLM/OVMS ignore the string; reuse the old one
  default: <served-model-name>
  provider: <provider-name>
  base_url: http://127.0.0.1:<PORT>/v1
  # + api_key, context_length as before
providers:
  <provider-name>:
    api: http://127.0.0.1:<PORT>/v1
    api_key: <same-key>
    discover_models: true
    models: [<served-model-name>]
```

When editing, leave the previous engine's `model.*` values intact in the file (they are the
rollback). Verify with `hermes config check` and a real chat completion — `/v1/models` returning
200 only proves the server is up, not that this exact served-model name answers.

