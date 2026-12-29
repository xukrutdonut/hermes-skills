# Diagnosing corrupted / degenerate output from a local model in LM Studio

Symptom: a request (often one using MCP tools) comes back as a long run of the same
character — `???????????` — or other gibberish. The model, its tokenizer, the MCP
plugins and the chat template are all innocent far more often than not.

## Order of investigation (do not skip step 1)

1. **Look for a GPU device loss in the server log before the bad generation.**
   Log lives at `~/.lmstudio/server-logs/YYYY-MM/YYYY-MM-DD.N.log`.

   ```bash
   cd ~/.lmstudio/server-logs/YYYY-MM
   grep -anE "device lost|ErrorDeviceLost|Queue::submit|terminate called|ggml_vulkan|heap corruption" \
      YYYY-MM-DD.N.log
   ```

   Also dump the llama.cpp activity lines without the API-poll noise:

   ```bash
   grep -anE "llama_model_loader|offloaded|load_tensors|flash_attn|Vulkan|vk::|n_ctx|prompt eval|generated .* tokens" \
      YYYY-MM-DD.N.log | grep -avE "getLoadConfig|getInstanceProcessingState|getModelInfo|listLoaded"
   ```

   Signature of the failure chain (seen on AMD RX 480 / Mesa RADV):
   * a large dump of `user` BOs of ~1 GB each, `aperture: ~19959Mb`, `0.0Mb VRAM only`
     → the loaded GGUF does not fit VRAM and llama.cpp is spilling into GTT;
   * `E ggml_vulkan: device lost on Vulkan0` on two consecutive `decode()` calls;
   * `vk::Queue::submit: ErrorDeviceLost` then
     `terminate called after throwing an instance of 'vk::DeviceLostError'`;
   * the LM Studio plugin registry re-registers ~20 s later — the serve process was
     restarted, and `EADDRINUSE :1234` may appear during the race.
   Any model loaded on that backend after this point produces degenerate output
   (NaN logits in the sampler) until the machine is cold-booted.

   Also check throughput as corroboration: an absurdly low prompt-eval rate
   (e.g. 8 tok/s for a 1.7B) means the GPU is thrashing GTT, not that the model is slow.

2. **Confirm what the model actually emitted and with which backend.** LM Studio
   keeps the UI conversation history as JSON:

   * `~/.lmstudio/conversations/<id>.conversation.json`
   * schema: top-level `lastUsedModel`, `plugins`, `disabledPluginTools`, `clientInput`,
     `messages[]`; each message has `versions[]`; a version may have
     `type: 'multiStep'` with `steps[]`; a step with `type: 'contentBlock'` carries
     `content[]` whose blocks are `text` / `toolCallRequest` (`name`, `parameters`,
     `pluginIdentifier`) / `toolCallResult` (`content`); steps also carry `genInfo`
     (timings/sampling) — check it for the model name and token counts.

   ```python
   import json
   d = json.load(open('/home/arkantu/.lmstudio/conversations/<id>.conversation.json'))
   m = d['messages'][3]['versions'][0]
   print(list(m.keys()))
   for s in m.get('steps', []):
       print(s.get('type'), json.dumps(s)[:500])
       if 'genInfo' in s:
           print('GENINFO:', json.dumps(s['genInfo'])[:2000])
   ```

3. **Only then** check chat template / tool calling / MCP (`~/.lmstudio/mcp.json`,
   plugin permission errors such as `Permission denied to use plugin 'mcp/<name>'`,
   `listLoaded` returning `Model does not exist`, API-token config). These are real
   but produce *different* symptoms (no tool calls, 401s, empty responses) rather
   than a uniform repeated glyph.

## Fix / prevention

* Cold boot the host. On AMD cards with `gpu_recovery=0` and no SBR support, a
  device-lost hang is not recoverable at runtime — only a power cycle clears it.
* Keep every model inside VRAM: for an 8 GB card, the small model fits; a 27B GGUF
  does not and will spill into GTT. Use partial `--n-gpu-layers`, a smaller quant,
  or CPU offload for the oversized model instead of full offload.
* If corruption recurs without an explicit device-lost, disable flash attention on
  the Vulkan backend for Qwen-family models — Polaris/RADV + FA is a known source of
  NaN logits.

## Reading big logs without losing the output

Extract to a scratch file and read it back instead of printing a wide grep straight
into the transcript:

```bash
{ echo '== section =='; sed -n '6213,6280p' LOG | grep -avE 'getLoadConfig|getInstanceProcessingState|getModelInfo|listLoaded'; \
  echo '== tail =='; tail -30 LOG; \
  echo '== errors =='; grep -anE 'ERROR|WARN|lost|fail|decode' LOG | grep -avE 'getLoadConfig|getModelInfo'; \
} > ~/.hermes/cache/scratch/lms-extract.txt 2>&1
wc -l ~/.hermes/cache/scratch/lms-extract.txt
```

Then `read_file` that path (it paginates). Repeated `session_search` attempts to
recover an elided in-context result fail with
`scroll rejected: anchor lives in the current session lineage` — re-run the command
into a scratch file instead.
