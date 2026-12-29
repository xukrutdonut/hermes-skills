# Google Antigravity Native Plugin — First-Class Provider in Hermes

The [hermes-google-antigravity-plugin](https://github.com/Meapri/hermes-google-antigravity-plugin)
by Meapri is a **native `oauth_external` provider** that integrates Antigravity's
CloudCode endpoint directly into Hermes — no proxy process, no extra system prompt,
no API key management. This is the **recommended approach** over the
[antigravity-oauth-proxy](antigravity-oauth-proxy.md) (which remains as a fallback).

## Architecture

```
Hermes  →  antigravity_native_adapter (in-process shim)  →  cloudcode-pa.googleapis.com
           chat.completions.create() over v1internal:generateContent
```

Key advantage: the shim speaks OpenAI `chat.completions` directly to Google's
CloudCode API. No intermediate HTTP proxy, no injected Antigravity system prompt
(the proxy added "You are Antigravity, a powerful agentic AI coding assistant..."
on top of Hermes' own prompt, doubling token consumption).

## Installation

### 1. Clone the plugin repo

```bash
git clone https://github.com/Meapri/hermes-google-antigravity-plugin.git /tmp/hermes-google-antigravity-plugin
```

### 2. Apply the core patch

The patch touches 9 Hermes core files. It may fail on 2 files due to version
drift — apply what works, then patch the rest manually.

```bash
AGENT=~/.hermes/hermes-agent

# Apply all except the files that commonly drift
git -C "$AGENT" apply --exclude=agent/auxiliary_client.py --exclude=hermes_cli/models.py \
  /tmp/hermes-google-antigravity-plugin/patches/hermes-agent-antigravity-core.patch
```

If `--check` shows only `auxiliary_client.py` and `models.py` failing, the
remaining 7 files applied cleanly. Patch the two drift files manually:

**auxiliary_client.py** — insert the Antigravity provider block before the
`# ── Auto: try all providers in priority order` section in `resolve_provider_client()`:

```python
    # ── Google Antigravity (Cloud Code OAuth) ────────────────────────
    if provider in ("google-antigravity", "antigravity"):
        try:
            from agent.antigravity_oauth import resolve_antigravity_runtime_credentials
            from agent.antigravity_native_adapter import AntigravityChatClient
            creds = resolve_antigravity_runtime_credentials()
        except Exception as exc:
            logger.debug("Antigravity credential resolution failed: %s", exc)
            return None, None
        if not (creds and creds.get("api_key")):
            return None, None
        _ag_client = AntigravityChatClient(api_key=creds["api_key"], base_url=creds["base_url"])
        _ag_model = model or "gemini-3.5-flash-high"
        return (_to_async_client(_ag_client, _ag_model, is_vision=is_vision) if async_mode
                else (_ag_client, _ag_model))
```

**models.py** — add the provider entry to `CANONICAL_PROVIDERS` and the model
list to `_PROVIDER_MODELS`:

```python
    ProviderEntry("google-antigravity", "Google Antigravity",
                  "Google Antigravity (Cloud Code: Gemini/Claude/GPT-OSS via Google account OAuth login)"),
```

```python
    "google-antigravity": [
        "gemini-3.1-pro-high", "gemini-3.1-pro-low",
        "gemini-3.5-flash-high", "gemini-3.5-flash-medium", "gemini-3.5-flash-low",
        "gemini-3-flash-high", "gemini-3-flash-low",
        "claude-opus-4-6-thinking", "claude-sonnet-4-6-thinking",
        "gpt-oss-120b",
    ],
```

### 3. Copy agent modules and plugin

```bash
# Agent modules (vendored CloudCode client + OAuth + native adapter)
cp /tmp/hermes-google-antigravity-plugin/agent/antigravity_*.py "$AGENT/agent/"

# Model provider plugin (survives hermes update — lives outside the repo)
mkdir -p ~/.hermes/plugins/model-providers/google-antigravity
cp /tmp/hermes-google-antigravity-plugin/plugins/model-providers/google-antigravity/* \
   ~/.hermes/plugins/model-providers/google-antigravity/

# Optional: image generation and web search grounding plugins
cp -r /tmp/hermes-google-antigravity-plugin/plugins/image_gen ~/.hermes/plugins/
cp -r /tmp/hermes-google-antigravity-plugin/plugins/web ~/.hermes/plugins/
```

### 4. Create credential files

The plugin needs two files in `~/.hermes/auth/`:

**`google_antigravity_client.json`** — OAuth client ID/secret (extracted from
the Antigravity CLI binary `~/.local/bin/agy`):

```bash
# Extract from the agy binary
strings ~/.local/bin/agy | grep "googleusercontent.com"  # → client_id
strings ~/.local/bin/agy | grep "GOCSPX-"                # → client_secret
```

```json
{
  "client_id": "<GOOGLE_OAUTH_CLIENT_ID>",
  "client_secret": "<GOOGLE_OAUTH_CLIENT_SECRET>"
}
```

**`google_antigravity.json`** — OAuth token (converted from Antigravity CLI
format at `~/.gemini/antigravity-cli/antigravity-oauth-token`):

```python
import json
from datetime import datetime
from pathlib import Path

with open('/home/arkantu/.gemini/antigravity-cli/antigravity-oauth-token') as f:
    ag = json.load(f)
t = ag['token']

# The project_id is visible in proxy logs or Antigravity settings
# Look for "proverbial-core-*" in ~/.gemini/ or run the proxy once to see it
expiry_dt = datetime.fromisoformat(t['expiry'])
expires_ms = int(expiry_dt.timestamp() * 1000)

cred = {
    "access": t['access_token'],
    "refresh": t['refresh_token'],
    "expires": expires_ms,
    "project_id": "proverbial-core-mdxfk"  # ← replace with your project
}
Path('~/.hermes/auth/google_antigravity.json').expanduser().write_text(json.dumps(cred, indent=2))
```

The plugin **auto-refreshes** the token when it expires (hourly). No manual
intervention needed after initial setup.

### 5. Verify

```bash
cd ~/.hermes/hermes-agent && source venv/bin/activate
python3 -c "
from agent.antigravity_oauth import resolve_antigravity_runtime_credentials
creds = resolve_antigravity_runtime_credentials()
print('OK' if creds else 'FAIL', creds.get('base_url','') if creds else '')
"
# Expected: OK https://cloudcode-pa.googleapis.com
```

### 6. Configure aliases

```bash
hermes config set model.aliases.antigravity       "google-antigravity/gemini-3.5-flash-low"
hermes config set model.aliases.antigravity-pro   "google-antigravity/gemini-3.1-pro-high"
hermes config set model.aliases.antigravity-sonnet "google-antigravity/claude-sonnet-4-6-thinking"
hermes config set model.aliases.antigravity-opus   "google-antigravity/claude-opus-4-6-thinking"
```

Use: `/model antigravity-pro` or `hermes --provider google-antigravity --model gemini-3.1-pro-high`.

## Available Models (as of Aug 2026)

| Model ID | Description |
|----------|-------------|
| gemini-3.1-pro-high | Gemini 3.1 Pro (High) |
| gemini-3.1-pro-low | Gemini 3.1 Pro (Low) |
| gemini-3.5-flash-high | Gemini 3.5 Flash (High) |
| gemini-3.5-flash-medium | Gemini 3.5 Flash (Medium) |
| gemini-3.5-flash-low | Gemini 3.5 Flash (Low) |
| gemini-3-flash-high | Gemini 3 Flash (High) |
| gemini-3-flash-low | Gemini 3 Flash (Low) |
| claude-opus-4-6-thinking | Claude Opus 4.6 (Thinking) |
| claude-sonnet-4-6-thinking | Claude Sonnet 4.6 (Thinking) |
| gpt-oss-120b | GPT-OSS 120B |

## Persistence Across `hermes update`

`hermes update` does `git reset` + venv rebuild, which **wipes the core patch**.
The plugin in `~/.hermes/plugins/` survives, but the agent modules and 9-file
patch are lost. To re-apply after an update:

```bash
AGENT=~/.hermes/hermes-agent
git -C "$AGENT" apply --exclude=agent/auxiliary_client.py --exclude=hermes_cli/models.py \
  /tmp/hermes-google-antigravity-plugin/patches/hermes-agent-antigravity-core.patch
cp /tmp/hermes-google-antigravity-plugin/agent/antigravity_*.py "$AGENT/agent/"
# Re-patch auxiliary_client.py and models.py manually (see step 2 above)
```

Keep the cloned repo in a permanent location (not `/tmp`) to avoid re-cloning.
The [hermes-patch-manager](https://github.com/Meapri/hermes-patch-manager) tool
automates this re-application with LLM-assisted merge for upstream drift.

## Pitfalls

1. **Patch drift on 2 files** — `auxiliary_client.py` and `models.py` frequently
   fail to apply due to Hermes version changes. The other 7 files apply cleanly.
   Always run `git apply --check` first to identify which files need manual work.

2. **Project ID required** — The plugin needs `project_id` in the credentials
   file. Find it in proxy logs ("proverbial-core-*"), or run the proxy once and
   check its log output. It's the CloudAI Companion project Google assigns to
   your account.

3. **Client ID/secret extraction** — These are embedded in the `agy` binary.
   Use `strings ~/.local/bin/agy | grep -E "googleusercontent|GOCSPX"`. They are
   public OAuth client credentials, not secrets per se.

4. **Quota still applies** — Even without the proxy's extra system prompt, the
   daily Antigravity quota (429 RESOURCE_EXHAUSTED) can still be hit with heavy
   Hermes usage. The native plugin is more token-efficient (no injected prompt)
   but Antigravity's quota is designed for interactive IDE use, not agentic
   loops with 22 tools.

5. **`hermes auth add google-antigravity`** — The plugin supports interactive
   OAuth login via PKCE (local callback on port 51121). On headless machines,
   you can paste the redirect URL manually. But if you already have Antigravity
   CLI installed, extracting existing credentials (steps 4 above) is faster.

6. **Token format differs from proxy** — The plugin expects `access`/`refresh`/
   `expires` (ms)/`project_id` keys, while the proxy expected `access_token`/
   `refresh_token`/`expiry_date`. Don't mix the two credential files.