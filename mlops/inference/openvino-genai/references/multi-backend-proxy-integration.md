# Multi-Backend Proxy Integration — LM Studio + OpenVINO GenAI

Session-specific details from configuring lm-chat to route chat requests
to two backends simultaneously: LM Studio (AMD RX480, port 1235) and
OpenVINO GenAI (Intel Arc iGPU, port 8006).

## The problem

lm-chat (server.py, ~5700 lines) was built for a single LM Studio endpoint.
It uses LM Studio's **native API** (`/api/v1/chat`), not the OpenAI-compatible
one. The OpenVINO GenAI server exposes an **OpenAI-compatible API**
(`/v1/chat/completions`). To serve models from both backends in one frontend,
lm-chat must:

1. Merge model lists from both endpoints
2. Route each chat request to the correct backend by model name
3. Translate payloads (LM Studio native ↔ OpenAI)
4. Translate SSE streaming formats (LM Studio events ↔ OpenAI data chunks)
5. Reconstruct conversation history for OpenVINO (no server-side response store)

## API format differences (critical)

| Aspect | LM Studio native (port 1235) | OpenVINO GenAI (port 8006) |
|---|---|---|
| Models endpoint | `GET /api/v1/models` → `{models:[{key,type}]}` | `GET /v1/models` → `{data:[{id}]}` |
| Chat endpoint | `POST /api/v1/chat` | `POST /v1/chat/completions` |
| Payload | `{input, system_prompt, params}` | `{model, messages:[{role,content}]}` |
| Streaming SSE | `event: message.delta\ndata: {text}` | `data: {choices:[{delta:{content}}]}` |
| Stream end | `event: chat.end\ndata: {response_id}` | `data: [DONE]` |
| Reasoning SSE | `event: reasoning.delta\ndata: {text}` | (not supported) |
| History | `previous_response_id` (server-side store) | None — must send full `messages[]` |

## Model routing strategy

Detect OpenVINO models by suffix `-int4-ov` in the model name. Everything
else routes to the LM Studio endpoint. This is robust because OpenVINO IR
models are exported with that naming convention.

```python
def _is_openvino_model(model_name):
    return model_name and model_name.endswith("-int4-ov")

def _get_endpoint_for_model(model_name):
    if _is_openvino_model(model_name):
        return OPENVINO_URL  # e.g. http://localhost:8006
    return LMSTUDIO         # e.g. http://localhost:1235
```

## Merging model lists (_get_models)

Fetch from both endpoints, normalize to a common format:

```python
# LM Studio: filter type == "llm", use .key as model id
# OpenVINO: use .id from data[] array
# Deduplicate by model name; tag each with which endpoint serves it
```

The frontend already receives a flat list of model names from `/api/models`,
so no frontend changes are needed — the merge is transparent.

## Payload translation: LM Studio → OpenAI

LM Studio payload uses `input` (string) + `system_prompt` (string).
OpenVINO needs `messages[]` array with role/content pairs.

```python
def _build_openvino_payload(body, system_prompt, chat_id, stream=False):
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    # Reconstruct history from DB (OpenVINO has no response_id store)
    # _get_messages(chat_id) returns rows: (role, content, ...)
    # Must strip <think>...</think> blocks from assistant messages
    # because OpenVINO can't process them
    history = self._get_messages(chat_id)
    for row in history:
        role, content = row[0], row[1]
        if role == "assistant" and "<think>" in content:
            idx = content.find("</think>")
            if idx >= 0:
                content = content[idx + len("</think>"):].strip()
            else:
                continue  # malformed thinking block, skip
        if content:
            messages.append({"role": role, "content": content})

    # Current user input
    user_input = body.get("input", "")
    messages.append({"role": "user", "content": user_input})

    return {
        "model": body["model"],
        "messages": messages,
        "stream": stream,
        "temperature": body.get("params", {}).get("temperature", 0.7),
        "max_tokens": body.get("params", {}).get("max_tokens", -1),
    }
```

## SSE translation: OpenAI → LM Studio events

The frontend parses LM Studio-style SSE events. When proxying an OpenVINO
stream, translate each OpenAI chunk into LM Studio event format before
re-emitting to the frontend:

```
OpenVINO sends:                    Re-emit as:
data: {"choices":[{"delta":        event: message.delta
  {"content":"Hello"}}]}           data: {"text":"Hello"}

data: [DONE]                       event: chat.end
                                   data: {"response_id":"openvino-<uuid>"}
```

Key implementation details:
- Parse `data:` lines from the OpenVINO SSE stream
- For each chunk, extract `choices[0].delta.content` and emit as `message.delta`
- On `data: [DONE]`, emit `chat.end` with a synthetic response_id (e.g.
  `openvino-<uuid>`) so the existing history persistence logic works
- OpenVINO chunks may contain `content: null` (first chunk has role only) — skip those
- No `reasoning.delta` equivalent — thinking/reasoning is not streamed separately

## Conversation history reconstruction

LM Studio uses `previous_response_id` to maintain context server-side (46
references in server.py). OpenVINO GenAI has no equivalent — each request
must include the full conversation as `messages[]`.

Source the history from lm-chat's SQLite database via `_get_messages(chat_id)`,
which returns rows of (role, content). Convert each row to a `messages[]`
entry, stripping thinking blocks from assistant messages.

## Non-streaming chat translation

For `_handle_chat` (non-streaming path), the response format also differs:

```
LM Studio response:                OpenVINO response:
{                                  {
  "response_id": "...",              "id": "...",
  "content": "Hello world",          "choices": [{
  ...                                  "message": {"content": "Hello world"}
}                                    }]
                                     ...
                                   }
```

Extract `choices[0].message.content` from the OpenVINO response and wrap it
in the LM Studio format that `_extract_content` expects.

## Docker-compose changes

```yaml
lm-chat:
  environment:
    - LMSTUDIO_URL=http://localhost:1235    # AMD RX480 LM Studio
    - OPENVINO_URL=http://localhost:8006    # Intel Arc OpenVINO GenAI
    # LMSTUDIO_TOKEN=[REDACTED]
```

lm-chat uses `network_mode: host`, so both endpoints are reachable via
localhost on their mapped ports.

## Models available per endpoint (this host)

**AMD RX480 LM Studio (port 1235):**
qwen1.5-moe-a2.7b-chat, qwen2.5-coder-7b-instruct, qwen2.5-3b-instruct,
ministral-8b-instruct-2410, meta-llama-3.1-8b-instruct, llama-3.2-3b-instruct,
llama-3.2-1b-instruct, gemma-4-e4b-it

**Intel OpenVINO GenAI (port 8006):**
qwen1.5-moe-a2.7b-chat-int4-ov, qwen2.5-3b-instruct-int4-ov,
qwen2.5-7b-instruct-int4-ov, qwen2.5-coder-7b-instruct-int4-ov

## Pitfalls

1. **OpenVINO first SSE chunk has `content: null`** — the first chunk in an
   OpenAI streaming response often contains only the role (`delta: {role: "assistant"}`)
   with no content. Must skip these or the frontend will render `null` text.

2. **Thinking blocks in DB history break OpenVINO** — lm-chat persists
   assistant responses including `<think>...</think>` reasoning blocks.
   OpenVINO GenAI cannot process these as message content. Must strip them
   when building `messages[]` from DB history.

3. **`response_id` is required by lm-chat's persistence layer** — even though
   OpenVINO doesn't return one, the frontend and DB logic expect it. Generate
   a synthetic `response_id` (e.g. `openvino-<uuid>`) in the `chat.end` event.

4. **`max_tokens: -1`** — LM Studio uses `-1` to mean "unlimited". OpenVINO
   GenAI may interpret this differently. Pass it through but verify behavior.

5. **Model name overlap** — some base models exist on both backends with
   different names (e.g. `qwen2.5-3b-instruct` on LM Studio vs
   `qwen2.5-3b-instruct-int4-ov` on OpenVINO). The `-int4-ov` suffix
   disambiguates them. Do NOT strip the suffix — it's the routing key.

6. **`docker compose start` does not propagate env changes** — changing
   `LMSTUDIO_URL` or adding `OPENVINO_URL` requires `docker compose up -d
   --force-recreate lm-chat`, not just restart.