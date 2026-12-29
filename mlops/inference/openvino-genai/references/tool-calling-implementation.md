# Tool / Function-Calling Implementation for OpenVINO GenAI Server

Session-specific details from adding OpenAI-compatible tool/function-calling
support to the OpenVINO GenAI server (server.py v2.1.0).

## Problem

OpenVINO GenAI's `LLMPipeline.generate()` accepts a prompt string and a
`GenerationConfig` — there is no `tools` parameter. The `tools` field in
OpenAI API requests was silently ignored. The LM Studio plugin generator
was sending tools (via `toOpenAITools` in generator.ts) but the server
discarded them.

## Solution: 3-step approach

1. Inject tools into the chat template via `tokenizer.apply_chat_template(..., tools=tools_list)`
2. Parse tool calls from the raw model output text using string-search extraction (NOT regex — see below)
3. Return `tool_calls` array in OpenAI format with `finish_reason: "tool_calls"`

## Tool call output formats by model family

### Qwen2.5 and Qwen3 (dense + MoE: 3b, 7b, coder-7b, 30B-A3B)

The model wraps JSON in XML-style tool_call tags. The format is:

    <TOOL_OPEN_TAG>
    {"name": "get_weather", "arguments": {"city": "Madrid"}}
    <TOOL_CLOSE_TAG>

Where the opening tag is `tool_call` inside angle brackets and the closing
tag is `/tool_call` inside angle brackets. Multiple tool calls appear as
multiple tag blocks.

**IMPORTANT: Use string `find()` extraction, NOT regex.** The original
regex approach `re.escape(TOOL_OPEN) + r"\s*(\{.*?\})\s*" + re.escape(TOOL_CLOSE)`
with `.*?` non-greedy match FAILS on nested JSON (e.g.
`"code": "x = {\n 'a': 1\n}"`) because `.*?` stops at the first `}` it
finds inside the nested object, producing truncated/invalid JSON. Replace
with deterministic string search:

```python
open_tag = "<" + "tool_call" + ">"
close_tag = "<" + "/tool_call" + ">"
search_pos = 0
matches = []
while True:
    opos = text.find(open_tag, search_pos)
    if opos == -1:
        break
    cpos = text.find(close_tag, opos + len(open_tag))
    if cpos == -1:
        # Model forgot closing tag — take rest of text
        raw = text[opos + len(open_tag):].strip()
        if raw:
            matches.append(raw)
        break
    raw = text[opos + len(open_tag):cpos].strip()
    if raw:
        matches.append(raw)
    search_pos = cpos + len(close_tag)
```

This is deterministic and handles nested braces correctly because it
finds the matching close TAG, not the first `}` character.

### gpt-oss-20b (MoE, OpenAI Harmony format)

Channel-based output. The model writes reasoning to an `analysis` channel,
then the tool call to a `commentary` channel:

    analysis{reasoning text}assistantcommentary to=functions.get_weather json{"city":"Madrid"}

The special tokens (`<|channel|>`, `<|message|>`, `<|end|>`, `<|start|>`)
are STRIPPED by the OpenVINO detokenizer, leaving plain text markers.

Regex pattern:

    r"commentary\s+to=functions\.(\S+?)\s+json\s*(\{.*?\})"

Use `re.DOTALL`. Extract function name from `to=functions.NAME` and
arguments from the JSON block.

## gpt-oss reasoning cleanup (non-tool responses)

gpt-oss-20b prepends internal reasoning to every response:

    analysis{reasoning}assistantfinal{actual_answer}

Strip for clean user-facing output:
- If `assistantfinal` in text: split on it, return everything after
- If text starts with `analysis`: strip everything up to `assistant` marker

## Passing tools to apply_chat_template

    tokenizer = pipe.get_tokenizer()
    kwargs = {"add_generation_prompt": True}
    if tools_list:
        kwargs["tools"] = tools_list
    prompt_text = tokenizer.apply_chat_template(messages_dict, **kwargs)

`tools_list` is a list of dicts in OpenAI tool format:
    {"type": "function", "function": {"name": ..., "description": ..., "parameters": {...}}}

## Pydantic models for tool support

    class ChatMessage(BaseModel):
        role: str
        content: Optional[str] = None  # None for assistant tool_calls messages
        tool_calls: Optional[List[ToolCall]] = None
        tool_call_id: Optional[str] = None  # for role="tool" messages
        name: Optional[str] = None

    class ChatCompletionRequest(BaseModel):
        # ... standard fields ...
        tools: Optional[List[ToolDef]] = None
        tool_choice: Optional[Union[str, Dict[str, Any]]] = None

## Multi-turn tool flow

The server accepts assistant messages with `tool_calls` and `tool` role
messages with `tool_call_id` + `content` (the tool result). These are
passed through to `apply_chat_template` as part of the message history.
The model then generates a natural-language response incorporating the
tool result.

Message dict builder must include tool-related fields:

    for m in req.messages:
        md = {"role": m.role, "content": m.content or ""}
        if m.tool_calls:
            md["tool_calls"] = [tc.model_dump() for tc in m.tool_calls]
        if m.tool_call_id:
            md["tool_call_id"] = m.tool_call_id
        if m.name:
            md["name"] = m.name

## OpenAI-compatible response format for tool calls

    {
      "id": "chatcmpl-...",
      "object": "chat.completion",
      "model": "qwen2.5-7b-instruct-int4-ov",
      "choices": [{
        "index": 0,
        "message": {
          "role": "assistant",
          "content": null,
          "tool_calls": [{
            "id": "call_586df09083ee4f2f96d67cd8",
            "type": "function",
            "function": {
              "name": "get_weather",
              "arguments": "{\"city\": \"Madrid\"}"
            }
          }]
        },
        "finish_reason": "tool_calls"
      }],
      "usage": {...}
    }

## Streaming + Tool Calls (Critical Fix)

The original streaming path (server.py `stream_generator`) did passthrough of
raw tokens as `delta.content`. When tools were provided, the model generated
tool_call tags with JSON, but these were sent as plain text content — the
client (Open Interpreter, litellm, etc.) saw the JSON as text instead of
structured `tool_calls`. The non-streaming path already parsed tool calls
correctly, but streaming did not.

**Fix**: When `tools_list` is non-empty, buffer the full response in the
streaming generator, then parse tool calls with `parse_tool_calls()` and emit
them as `delta.tool_calls` chunks (OpenAI streaming format) with
`finish_reason: "tool_calls"`. When no tools are in the request, keep the
original passthrough streaming. Also added a final `finish_reason: "stop"`
chunk for the no-tools path (was missing, only had `[DONE]`).

**Trade-off**: Streaming with tools is no longer true token-by-token streaming
(the full response is buffered first). This is acceptable because tool calls
are typically short and the client needs the complete JSON to execute the
function. Regular chat (no tools) retains true streaming.

**Verified**: Qwen3-30B with `stream=true` + `tools=[execute]` now returns
`finish_reason: tool_calls` with structured `tool_calls` in the delta, matching
the non-streaming behavior.

## Brace-balancing fix (Qwen3-30B-A3B-Instruct-2507)

### Problem

Qwen3-30B-A3B-Instruct-2507-int4-ov sometimes generates tool call JSON
with a MISSING outer closing brace. The model outputs:

    {"name": "execute", "arguments": {"language": "python", "code": "..."}}

instead of:

    {"name": "execute", "arguments": {"language": "python", "code": "..."}}

The `json.loads()` parser fails with `Expecting ',' delimiter` at the
position past the end of the string, because it's still inside the
outer object when EOF is reached.

### Fix

After extracting the JSON from the tool_call tags, try `json.loads()`.
If it fails with `JSONDecodeError`, append `}` characters one at a time
(up to 5) and retry. This "brace balancing" handles the common case
where the model omits one or more closing braces.

```python
for extra_braces in range(5):
    try:
        parsed = json.loads(match + "}" * extra_braces)
        if extra_braces > 0:
            log.info(f"Qwen JSON parsed after adding {extra_braces} closing brace(s). "
                     f"Original len={len(match)}, fixed len={len(match) + extra_braces}")
        break
    except json.JSONDecodeError:
        if extra_braces == 4:
            raise  # give up after 5 attempts
        continue
```

Also try with `strict=False` (allows literal control characters inside
string values) as an additional fallback.

### Also fixed: VLMDecodedResults str conversion

`pipe.generate()` can return a `VLMDecodedResults` object (not a plain
string) even for `LLMPipeline` in some OpenVINO GenAI versions. The
non-streaming code path must normalize the result to `str` before
calling `parse_tool_calls()`, otherwise `len()` and regex operations
fail with `object of type 'VLMDecodedResults' has no len()`.

## Pitfalls

1. **apply_chat_template accepts `tools` as a kwarg** — not documented in
   OpenVINO GenAI API docs but works because kwargs are forwarded to the
   Jinja template renderer. If the model's chat template lacks a `tools`
   branch, it silently ignores the parameter.

2. **gpt-oss special tokens stripped by detokenizer** — `<|channel|>analysis<|message|>`
   becomes just `analysis` in output text. The parser must work with the
   stripped form, not the original token format.

3. **Qwen tool_call tags interfere with tool call parsing frameworks** —
   when building regex patterns in Python source, the XML-like tags can
   trigger false positives in some frameworks. Build the regex pattern
   programmatically using `re.escape()` on constructed tag strings rather
   than writing literal tags in source code.

4. **`content` must be `None` (not empty string) for tool_calls messages**
   per OpenAI spec, but `apply_chat_template` may need an empty string
   fallback. Handle both in the message dict builder.

5. **All 4 tested models support tools**: qwen2.5-3b, qwen2.5-7b,
   qwen2.5-coder-7b, and gpt-oss-20b all correctly generate tool calls
   when tools are provided via the chat template. Qwen models use XML tag
   format; gpt-oss uses Harmony commentary format.

6. **gpt-oss tool call content includes reasoning** — the `content` field
   for gpt-oss tool_calls responses may contain the analysis reasoning
   text (e.g. "We need to call get_weather with city Madrid"). This is
   acceptable per OpenAI spec (content is optional alongside tool_calls).

## Verified test results

- Qwen2.5-7b: correct tool call `get_weather({"city": "Madrid"})`, finish_reason: tool_calls
- gpt-oss-20b: correct tool call `get_weather({"city": "Madrid"})`, finish_reason: tool_calls
- Multi-turn: tool call + tool result (22C, sunny, 35% humidity) + natural language response:
  "The current weather in Madrid is 22 degrees Celsius with sunny conditions and a humidity of 35%."

## Performance with tools

Tool call generation adds minimal overhead (tools increase prompt length
by ~50-100 tokens for the function definitions). No measurable throughput
impact vs non-tool requests of similar prompt length.