# Ollama Cloud Setup

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Ollama Cloud (https://ollama.com/v1) provides hosted inference for models like
`glm-5.2`. Configuration is similar to local Ollama but uses the cloud endpoint
and an API key instead of a local server.

### Configuration

```bash
hermes config set model.provider ollama-cloud
hermes config set model.default "glm-5.2"     # exact catalog id, see below
hermes config set model.context_length 65536
# leave model.base_url UNSET: this provider bakes in https://ollama.com/v1, and a stale
# local base_url (127.0.0.1:11434/v1) survives the provider change and points the cloud
# provider at the old local server
```

Live ids come from `~/.hermes/ollama_cloud_models_cache.json` (`{"models": [...]}`). Tagged
variants sit next to the base id (`deepseek-v4.1-flash` **and** `deepseek-v4.1-flash:1017`) —
copy the exact string you mean to run, never normalise it to the bare name.

The API key goes in `~/.hermes/.env` (not config.yaml):

```
OLLAMA_API_KEY=<prefix>.<suffix>
OLLAMA_BASE_URL=https://ollama.com/v1
```

### Key Format -- CRITICAL

Ollama Cloud API keys have the format `prefix.suffix` (e.g.
`6b5b2e4fbf184f4a9d0474d0c98b3170.r3bmJVGr7rBbqMBxVCS3sjgq`). Both parts are
required for inference.

**Gotcha**: The prefix alone (without `.suffix`) returns **200 OK** on
`GET /v1/models` but **401 Unauthorized** on `POST /v1/chat/completions`. This
means listing models appears to work, misleading you into thinking the key is
valid, while Hermes fails on every actual prompt. Always verify inference
(not just model listing) with a curl chat completion when troubleshooting.

```bash
# Correct verification -- tests actual inference, not just model listing
curl -s -w '\n%{http_code}' -X POST https://ollama.com/v1/chat/completions \
  -H "Authorization: Bearer <prefix>.<suffix>" \
  -H 'Content-Type: application/json' \
  -d '{"model":"glm-5.2","messages":[{"role":"user","content":"hi"}],"max_tokens":5}'
```

### Remote Configuration via SSH

When configuring Hermes on a remote machine (e.g. homelab node):

1. SSH in and check existing state: `cat ~/.hermes/.env`, `hermes config get model.default`
2. Fix the API key in `.env` with `sed -i` if incomplete (only the prefix was stored)
3. Set provider/model/base_url via `hermes config set` -- needs `export PATH=$HOME/.local/bin:$PATH` first if hermes is in `~/.local/bin`
4. Verify inference from the remote host with curl (not just from your local machine)
5. Test Hermes non-interactively: `hermes -z 'Responde solo: OK'`

### Non-Interactive Testing

```bash
# Correct -- -z flag for one-shot prompt
hermes -z 'Responde solo: OK'

# Also works
hermes chat -q "Responde solo: OK"

# WRONG -- 'run' is not a valid subcommand
hermes run --no-interactive --prompt '...'  # ERROR: invalid choice
```

