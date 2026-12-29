# Google Antigravity OAuth Proxy — Use Antigravity Quota in Hermes

> **NOTE:** This is the **fallback/legacy** approach. The preferred method is
> the [native plugin](antigravity-native-plugin.md) which integrates directly
> into Hermes without a proxy process or injected system prompt. Use this
> proxy approach only if the native plugin doesn't work or you need a
> standalone OpenAI-compatible endpoint for multiple tools.

Google Antigravity (the agentic coding IDE) includes an OAuth session that
talks to Google's internal CloudCode endpoint. The
[antigravity-oauth-proxy](https://github.com/dvcrn/antigravity-oauth-proxy)
project exposes that session as a local OpenAI-compatible API, so any tool
(including Hermes) can consume the Antigravity plan quota (Google AI Pro /
Ultra / free tier).

## Architecture

```
Hermes  →  antigravity-oauth-proxy (localhost:9878)  →  Google CloudCode API
         (OpenAI /v1/chat/completions)                 (OAuth credentials)
```

The proxy translates OpenAI-format requests into Antigravity's internal
`streamGenerateContent` format and attaches the OAuth bearer token. It also
**injects its own system prompt** ("You are Antigravity, a powerful agentic
AI coding assistant...") on top of whatever Hermes sends.

## Setup

### 1. Install the proxy

```bash
npm install -g antigravity-oauth-proxy
```

The npm package is a wrapper around a prebuilt Go binary. Verify:

```bash
which antigravity-oauth-proxy
```

### 2. Obtain OAuth credentials

If you already have Antigravity CLI installed and logged in, the credentials
are at `~/.gemini/antigravity-cli/antigravity-oauth-token`. This file has a
**different format** from what the proxy expects:

```json
// ~/.gemini/antigravity-cli/antigravity-oauth-token (Antigravity CLI format)
{
  "token": {
    "access_token": "ya29.a0...",
    "refresh_token": "1//03...",
    "token_type": "Bearer",
    "expiry": "2026-08-16T06:21:07.922282042+02:00"
  },
  "auth_method": "consumer"
}
```

The proxy expects `~/.config/antigravity-oauth-proxy/oauth_creds.json` in this
format (note: no `client_id` / `client_secret` — the proxy binary has
Antigravity's client_id embedded):

```json
{
  "access_token": "ya29.a0...",
  "refresh_token": "1//03...",
  "scope": "https://www.googleapis.com/auth/cloud-platform https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/userinfo.profile openid",
  "token_type": "Bearer",
  "id_token": "",
  "expiry_date": 1786854067922
}
```

**Do NOT use `~/.gemini/oauth_creds.json`** — that's the Gemini CLI's
credentials with a different `client_id`, and the proxy will get
`unauthorized_client` when trying to refresh.

### 3. Convert credentials

```bash
mkdir -p ~/.config/antigravity-oauth-proxy
python3 << 'EOF'
import json
from datetime import datetime

with open('/home/arkantu/.gemini/antigravity-cli/antigravity-oauth-token') as f:
    ag = json.load(f)
t = ag['token']

creds = {
    "access_token": t.get("access_token", ""),
    "refresh_token": t.get("refresh_token", ""),
    "scope": "https://www.googleapis.com/auth/cloud-platform https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/userinfo.profile openid",
    "token_type": t.get("token_type", "Bearer"),
    "id_token": "",
    "expiry_date": 0,
}
try:
    dt = datetime.fromisoformat(t["expiry"].replace("Z", "+00:00"))
    creds["expiry_date"] = int(dt.timestamp() * 1000)
except Exception:
    pass  # expired — proxy will refresh on startup

with open('/home/arkantu/.config/antigravity-oauth-proxy/oauth_creds.json', 'w') as f:
    json.dump(creds, f, indent=2)
print("Done")
EOF
```

### 4. Start the proxy

```bash
# Generate an admin API key (the proxy requires it for /v1/* endpoints)
AG_PROXY_KEY="hermes-antigravity-$(openssl rand -hex 16)"
echo "$AG_PROXY_KEY"  # SAVE THIS

ADMIN_API_KEY="$AG_PROXY_KEY" PORT=9878 antigravity-oauth-proxy &
```

Verify:

```bash
curl -s http://localhost:9878/v1/models \
  -H "Authorization: Bearer $AG_PROXY_KEY" | python3 -m json.tool
```

You should see ~20 models including `gemini-3.1-pro-high`,
`gemini-2.5-flash`, `claude-sonnet-4-6`, `claude-opus-4-6-thinking`, etc.

### 5. Configure Hermes

Add the proxy key to `.env`:

```bash
echo "ANTIGRAVITY_PROXY_API_KEY=$AG_PROXY_KEY" >> ~/.hermes/.env
```

Create a user-defined provider in config.yaml:

```bash
hermes config set providers.antigravity.name "Antigravity"
hermes config set providers.antigravity.api "http://localhost:9878/v1"
hermes config set providers.antigravity.key_env "ANTIGRAVITY_PROXY_API_KEY"
hermes config set providers.antigravity.transport "openai_chat"
```

Create model aliases:

```bash
hermes config set model.aliases.antigravity       "antigravity/gemini-2.5-flash"
hermes config set model.aliases.antigravity-pro   "antigravity/gemini-3.1-pro-high"
hermes config set model.aliases.antigravity-sonnet "antigravity/claude-sonnet-4-6"
hermes config set model.aliases.antigravity-opus   "antigravity/claude-opus-4-6-thinking"
```

Use in a session:

```
/model antigravity
/model antigravity-pro
/model antigravity-sonnet
/model antigravity-opus
```

## Available Models (as of Aug 2026)

| Model ID | Description |
|----------|-------------|
| gemini-2.5-flash | Gemini 3.1 Flash Lite |
| gemini-2.5-flash-lite | Gemini 3.1 Flash Lite |
| gemini-2.5-pro | Gemini 2.5 Pro |
| gemini-3-flash | Gemini 3 Flash |
| gemini-3.1-pro-high | Gemini 3.1 Pro (High) |
| gemini-3.1-pro-low | Gemini 3.1 Pro (Low) |
| gemini-3.5-flash-extra-low | Gemini 3.5 Flash (Low) |
| gemini-3.5-flash-low | Gemini 3.5 Flash (Medium) |
| gemini-3.6-flash-high | Gemini 3.6 Flash (High) |
| gemini-3.6-flash-medium | Gemini 3.6 Flash (Medium) |
| gemini-3.6-flash-low | Gemini 3.6 Flash (Low) |
| claude-sonnet-4-6 | Claude Sonnet 4.6 (Thinking) |
| claude-opus-4-6-thinking | Claude Opus 4.6 (Thinking) |

## Critical Pitfall: Quota Exhaustion

Antigravity's CloudCode endpoint enforces **daily quota**. Hermes sends
~104KB request bodies (system prompt + 22 tool definitions), which consumes
enormous quota per request. In testing, just 2-3 Hermes requests exhausted
the daily quota, returning:

```
429 RESOURCE_EXHAUSTED: "Resource has been exhausted (e.g. check quota)."
```

Simple curl requests with small prompts (1-7K tokens) work fine — the quota
issue is specifically with Hermes' full system prompt + tool definitions.

**Mitigations:**
- Use Antigravity models for short sessions or as a fallback, not as the
  primary continuous model.
- Use `-t ""` to disable toolsets when you just need a quick text response.
- The quota resets every 24h.
- Flash models tend to have more quota headroom than Pro models.

## Claude Models via Antigravity

Claude models (sonnet-4-6, opus-4-6-thinking) are available through
Antigravity's CloudCode proxy. Note:
- `max_tokens` must be greater than `thinking.budget_tokens` (the proxy sets
  thinking_budget=10001 by default). Small `max_tokens` values will fail with
  a 400 error.
- Claude responses include a `reasoning` field in the delta (thinking tokens)
  before the actual content.

## Making the Proxy Persistent (systemd)

The proxy is a foreground process. To survive reboots:

```bash
cat > ~/.config/systemd/user/antigravity-proxy.service << 'EOF'
[Unit]
Description=Antigravity OAuth Proxy
After=network.target

[Service]
Environment=ADMIN_API_KEY=your-key-here
Environment=PORT=9878
ExecStart=/home/arkantu/.npm-global/bin/antigravity-oauth-proxy
Restart=on-failure

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now antigravity-proxy.service
```