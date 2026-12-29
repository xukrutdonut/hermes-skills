# Providers & Model Aliases

Set via `hermes model` (picker) or `hermes setup`. 35+ provider profiles ship as
plugins under `plugins/model-providers/`; user plugins of the same name override.
Full docs: https://hermes-agent.nousresearch.com/docs/integrations/providers

### Providers

| Provider | Auth | Key env var(s) |
|----------|------|----------------|
| openrouter | API key | `OPENROUTER_API_KEY` |
| anthropic | API key | `ANTHROPIC_API_KEY` (also `CLAUDE_CODE_OAUTH_TOKEN`) |
| nous | OAuth device code | `hermes auth add nous` (or `NOUS_API_KEY`) |
| openai-codex | OAuth | `hermes auth add openai-codex` |
| qwen-oauth | OAuth | `hermes auth add qwen-oauth` |
| minimax-oauth | OAuth | `hermes auth add minimax-oauth` |
| gemini | API key | `GOOGLE_API_KEY` or `GEMINI_API_KEY` |
| xai | API key | `XAI_API_KEY` (SuperGrok OAuth also supported) |
| deepseek | API key | `DEEPSEEK_API_KEY` |
| zai (GLM) | API key | `GLM_API_KEY` / `ZAI_API_KEY` |
| minimax / minimax-cn | API key | `MINIMAX_API_KEY` / `MINIMAX_CN_API_KEY` |
| kimi-coding / -cn | API key | `KIMI_API_KEY` / `KIMI_CN_API_KEY` |
| alibaba (+coding-plan) | API key | `DASHSCOPE_API_KEY` / `ALIBABA_CODING_PLAN_API_KEY` |
| xiaomi | API key | `XIAOMI_API_KEY` |
| huggingface | Token | `HF_TOKEN` |
| fireworks / novita / nvidia / deepinfra / gmi / arcee / stepfun / upstage / kilocode / ai-gateway / opencode-zen / opencode-go / ollama-cloud | API key | `<NAME>_API_KEY` |
| bedrock / vertex / azure-foundry | Cloud SDK / key | AWS SDK creds / Vertex ADC / `AZURE_FOUNDRY_API_KEY` |
| custom | Config | `model.base_url` + `model.api_key` in config.yaml |

GitHub Copilot (`copilot`, `copilot-acp`) is a labs plugin, not core: `hermes plugins install github-copilot`, then `hermes auth add copilot` (https://github.com/NousResearch/hermes-labs-plugins/tree/main/github-copilot).

Multiple credentials per provider pool and rotate automatically (`hermes auth`).
Fallback chain when the primary fails: `hermes fallback add|remove|list`.

### User-defined model aliases

Work with `/model <name>` in CLI and every gateway platform. Resolved by
`hermes_cli/model_switch.py::resolve_alias()`; user aliases are checked BEFORE
the built-in table, so a user `sonnet`/`grok` shadows the built-in.

```yaml
# Full form
model_aliases:
  fav:
    model: claude-sonnet-4.6
    provider: anthropic
  local-qwen:
    model: qwen3.5:397b
    provider: custom
    base_url: "https://ollama.com/v1"
  theta:
    model: theta-1
    provider: custom
    base_url: "https://theta.example.com/v1"
    key_env: THETA_API_KEY        # or: api_key: "${THETA_API_KEY}"

# Short form ("provider/model"), also via CLI:
#   hermes config set model.aliases.fav openrouter/anthropic/claude-sonnet-4.6
model:
  aliases:
    fav: openrouter/anthropic/claude-sonnet-4.6
```

`/model fav` — session-scoped; add `--global` to persist as default. On a
gateway platform this pin is stored per chat route in the session store, so it
survives `/new` and a gateway restart *for that chat only*; a change to
`model.default` instead reaches gateway sessions at the next NEW session.

### Adding a whole endpoint as a provider (`providers.<name>`)

An OpenAI-compatible gateway (LiteLLM mesh, vLLM, proxy) is better added as a
named provider than as N aliases: every model it serves becomes selectable, and
`model.provider: <name>` / alias `provider: <name>` routes to it.

```yaml
providers:
  mesh:
    api: http://127.0.0.1:4000/v1     # also accepted: url / base_url
    key_env: LITELLM_MASTER_KEY       # or api_key_env; keeps the secret in .env
    models: [chat, deep, fast, vision]  # menu entries when the listing is noisy
    discover_models: true             # false = use only `models`, skip /v1/models
```

- `key_env`/`api_key_env` name a variable in `~/.hermes/.env` — put the
  credential there and never inline `api_key` in `config.yaml`.
- Runtime ids for a configured name are both the bare name and `custom:<name>`.
- The endpoint's own model ids stay as-is: a LiteLLM alias `chat` is
  `providers.mesh` + `model: chat`, not `mesh/chat`.
- Disabling = `disabled: true` on the block; it also masks any legacy
  `custom_providers` entry of the same name.
- Wire it with `hermes config set`, never by rewriting the YAML: one call per key
  (`hermes config set providers.ninfer.api http://127.0.0.1:8090/v1`, then
  `... providers.ninfer.discover_models true`, then the alias keys). A full
  `yaml.safe_load` + `safe_dump` round-trip drops every comment and re-quotes the
  file, and a dump that dies midway leaves the profile unable to start.

### Local engine: the >= 64k context gate

Hermes refuses to run against a model whose window is under 64,000 tokens:
the agent aborts at init with `Model <name> has a context window of 32,768
tokens, which is below the minimum 64,000 required by Hermes Agent`. The error
names the local-server flags to fix (`--max-context 65536`, `--max-model-len`,
`OLLAMA_CONTEXT_LENGTH`), and an alias carrying `context_length: 32768`
triggers it even when the endpoint advertises more. Start the engine at 64k and
declare the same number on the alias; a mismatch surfaces only on the first
turn, not in `hermes model` or `hermes config get`.

### Removing a model from the menu — check BOTH places

`hermes model` (the interactive picker) writes a `custom_providers:` **list**
entry as well as/ instead of a `model.aliases` name. Unsetting
`model.aliases.<name>` alone leaves the entry still listed:

```bash
hermes config unset model.aliases.<name>
grep -n '<name>' ~/.hermes/config.yaml      # find leftover custom_providers entries
hermes config unset custom_providers        # only when <name> is its sole entry
```

Read the raw block before unsetting a list — `custom_providers` has no
key-path form, so `hermes config unset custom_providers` drops every entry.

### Verify with real traffic, not with `hermes config get`

A written alias proves nothing about routing, credentials, or the endpoint:

```bash
hermes -m <alias> -z "Reply only: OK" -t ""     # -z is the one-shot prompt flag
```

`hermes -m <alias> "prompt"` is rejected (`not a hermes command`) — the prompt
needs `-z`, or `hermes chat -q "prompt"`. `-t ""` keeps the probe cheap by
loading no toolsets. This catches the three usual failures in one shot: alias
not resolved, `key_env` not found in `.env`, endpoint down.

An alias with its own `base_url` authenticates with its own credential
(`api_key`, which also accepts a `"${VAR}"` reference, or `key_env`). With
neither set the key is resolved from the alias HOST, never carried over from
the provider that was active before the switch.

Built-in aliases (catalog-resolved against the active provider): `sonnet`,
`opus`, `haiku`, `claude`, `gpt5`, `gpt`, `codex`, `o3`, `o4`, `gemini`,
`deepseek`, `grok`, `llama`, `qwen`, `minimax`, `nemotron`, `kimi`, `glm`,
`step`, `mimo`, `trinity`.
