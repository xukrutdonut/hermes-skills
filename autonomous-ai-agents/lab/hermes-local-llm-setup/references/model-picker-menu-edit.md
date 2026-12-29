# Pruning the /model menu and changing the default provider

Goal shape: the picker lists only the endpoints the user still runs, and the default model
lives on the intended provider (often a cloud one) with no stale local `base_url` behind it.

## What generates each row

| Row source | Appears because | Disappears when |
|---|---|---|
| `providers.<name>` | the map entry (its `base_url` gets probed) | the key is deleted |
| `custom_providers: [{name, base_url, model}]` | the list entry; an entry with `model` keeps its row even with the server stopped | the entry is removed |
| built-ins (`ollama-cloud`, `openrouter`, `copilot`, `lmstudio`, …) | a credential in `~/.hermes/auth.json` → `credential_pool` / an env key | only hidden from the picker with `model_catalog.excluded_providers: [nous, openrouter]`; it shows `n=0` when unreachable |

When the user wants the picker to show ONLY their local models, also set
`model_catalog.excluded_providers` to every credential-backed built-in that still rows up
(`nous`, `openrouter`, …): removing `providers.<name>` entries cannot drop those rows.
A local server that loads one model per process (ninfer on `:8090`) reports only the loaded
id in `/v1/models`, so with `discover_models: true` the picker hides the switchable models:
set `discover_models: false` and an explicit `models: [id1, id2]` list on the provider entry.
Each switchable model is its own systemd user unit on the same port (`Conflicts=`), so the
alias's `context_length` (and `model_overrides.custom.<id>.context_window`) must be >= 65536
to clear Hermes' gate even when the engine loads it with a smaller `--max-context`.

`model.aliases` and `model_aliases` are a **separate registry**: they make `/model <name>` and
`-m <name>` resolvable and never add a picker row.

## Procedure

1. **Back up** (the config is mode-600 and hand-formatted):
   ```bash
   cd ~/.hermes && cp -a config.yaml config.yaml.bak-pre$(date +%Y%m%d-%H%M%S)
   ```
2. **Snapshot the current menu** so the before/after is measurable:
   ```bash
   python3 <skill>/scripts/picker-rows.py
   # another profile (default only reads HERMES_HOME from ~/.hermes):
   HERMES_HOME=~/.hermes/profiles/<name> HERMES_REPO=~/.hermes/hermes-agent \
     python3 <skill>/scripts/picker-rows.py
   ```
   Without `HERMES_REPO` the script derives the repo from `<HERMES_HOME>/hermes-agent`, which
does not exist under a profile dir, and fails on `import hermes_bootstrap`.
3. **Edit with ruamel, not with `patch`/`sed`/`yaml.dump`.** Run the bundled interpreter
   (`~/.hermes/tools/python-*/bin/python3 -I`) — system python lacks `ruamel`, and `-I`
   ignores site-packages, so `import hermes_bootstrap` must precede `hermes_yaml`
   (`hermes_bootstrap` is what puts the bundled `ruamel` on `sys.path`):
   ```python
   import os, sys
   sys.path.insert(0, '/home/<user>/.hermes/hermes-agent')
   os.environ.setdefault('HERMES_HOME', '/home/<user>/.hermes')
   import hermes_bootstrap  # noqa: must precede hermes_cli imports
   import hermes_yaml as yaml
   from pathlib import Path

   p = Path(os.environ['HERMES_HOME']) / 'config.yaml'
   y = yaml.YAML(); y.preserve_quotes = True
   cfg = y.load(p.read_text())

   cfg['model']['default']  = '<model-id>'
   cfg['model']['provider'] = '<provider>'
   cfg['model'].pop('base_url', None)          # never carry a local base_url across providers
   cfg['providers'].pop('ollama', None)        # drops the local-ollama row
   cfg['custom_providers'] = [e for e in cfg.get('custom_providers', []) if e.get('name') in {'lms27'}]

   buf = __import__('io').StringIO(); y.dump(cfg, buf); p.write_text(buf.getvalue())
   ```
4. **Normalise aliases of a surviving server** to its canonical provider name (e.g. every
   `:1234`/`:1235` LM Studio alias gets `provider: lmstudio`) so the menu and `/model <alias>`
   agree; delete the aliases of endpoints you removed (`intel8`, `openvino*`, rpi5, OVMS …).
5. **Verify** in this order:
   ```bash
   hermes config get model            # parses, and shows the new default/provider
   python3 <skill>/scripts/picker-rows.py   # row set matches intent
   ```
   Then prove the default answers, not just that it is configured. `auth.json` keeps only a
   `secret_fingerprint`; the value lives in `~/.hermes/.env` under the var named by the pool
   entry's `source: env:VAR`:
   ```bash
   # key = value of OLLAMA_API_KEY from ~/.hermes/.env
   curl -s https://ollama.com/v1/chat/completions -H "Authorization: Bearer $KEY" \
     -H 'Content-Type: application/json' \
     -d '{"model":"<model-id>","messages":[{"role":"user","content":"Say only: ok"}],"max_tokens":30}'
   ```
   A 200 with `ok` is the only evidence that counts; model listing returns 200 on a broken key.

## Notes

- Do not stop or uninstall the local server to "remove it from the menu" — removing the config
  entry (or credential) is what changes the menu; the service is independent.
- Removing `providers.ollama` does not stop `hermes_cli` from having a default localhost:11434
  resolution path, but no row is emitted for it once the entry is gone — verify with the script
  rather than reasoning about the code.
- Per-process caches are irrelevant here: each `hermes` start re-reads `config.yaml`. Do not
  bother with `hermes model --refresh` (it is an interactive picker flag that re-probes live lists).
