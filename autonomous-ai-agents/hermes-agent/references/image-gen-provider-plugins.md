# Image-generation provider plugins

How to make a backend run your image generation from inside Hermes so its models
show up in the `hermes tools` image picker (no separate UI, no per-service model
management). The same pattern that ships the default FAL / OpenAI / X.AI / Krea
providers; a local diffusion rig (ComfyUI, a vLLM image server, etc.) is a
drop-in backend.

## Contract at a glance

- Plugin lives in the ACTIVE profile's plugin dir, one folder per provider:
  `$HERMES_HOME/plugins/image_gen/<name>/` (default profile `~/.hermes/plugins/`;
  profile `~/.hermes/profiles/<name>/plugins/`). Never hardcode `~/.hermes`.
- Each plugin: `__init__.py` (subclass `ImageGenProvider`, expose `register(ctx)`
  that calls `ctx.register_image_gen_provider(MyProvider())`) + `plugin.yaml`
  (name/version/description/kind: backend).
- ABC: `agent.image_gen_provider.ImageGenProvider`. Implement `name`,
  `display_name`, `is_available`, `list_models`, `default_model`, and `generate`.
  `generate(prompt, aspect_ratio, *, image_url=None, reference_image_urls=None, **kw)`
  returns the uniform dict from `success_response(...)` / `error_response(...)`.
- Enable + select with `hermes plugins enable <name>` and
  `hermes config set image_gen.provider <name>` / `hermes config set image_gen.model <id>`.
- `list_models()` rows feed the `hermes tools` image-model dropdown via
  `catalog_rows(rows, ("display","speed","strengths"))` from
  `plugins.image_gen._common`. Emit each row with an `id` key.

## Read models live from the engine, not from a static table

`list_models()` should query the backend so every installed artifact shows up
and switching models needs no restart. For ComfyUI:

```python
info = requests.get(f"{base}/object_info/CheckpointLoaderSimple").json()
required = info["CheckpointLoaderSimple"]["input"]["required"]
ckpt_raw = required["ckpt_name"]        # a [options_list, {...}] tuple, NOT a dict
ckpt_enum = ckpt_raw[0] if isinstance(ckpt_raw, (list, tuple)) and ckpt_raw else None
```

`required["ckpt_name"]` is shaped `["sd_xl_...safetensors", [{...enum...}]]` —
index 0 is the options list. Call `.get(0)` on it and you get
`AttributeError: 'list' object has no attribute 'get'`. Mind the same shape on
any ComfyUI node that returns an enum option (a list whose [0] is the names).

Fall back to a reasonable default row(s) inside `list_models` when the engine
is unreachable so the picker is never empty on a down backend.

## Output indices of ComfyUI's CheckpointLoaderSimple

In a txt2img workflow graph, `CheckpointLoaderSimple` output indices are
0=MODEL, 1=CLIP, 2=VAE. Wire positive/negative `CLIPTextEncode clip` to `["1",1]`
and `VAEDecode vae` to `["1",2]` — mixing them fails prompt validation with
`return_type_mismatch`. The safest build is a parametrised dict graph posted to
`POST /prompt`, seeded from `int(time.time()) % 2**31`.

## Caching the output beats returning the engine's URL

The provider returns a local path, not a URL — downstream consumers (Telegram
photo, browser fetch) may hit an expired URL otherwise. Cache with
`provider_media.save_url(...)`. When the URL was **built from the operator's own
`base_url`** (a loopback/LAN relay such as ComfyUI on the same host), pass
`trusted_origin=True` so the first hop skips the private-address class check
(the SSRF guard otherwise rejects `http://127.0.0.1:...`). The ABC helper
`save_url_image` in `agent.image_gen_provider` does NOT accept `trusted_origin`
— call `agent.provider_media.save_url` directly with the keyword. Every
redirect hop is re-validated in full either way; this only relaxes the first hop
for a base_url you control.

`system_stats` exposes `vram_free` — surface / check it in `is_available` so
`generate` fails fast instead of OOMing mid-graph on a GPU already holding
another resident model.

## Verify with the provider method, not with config inspection

`hermes config get image_gen` proving the value is set means nothing about the
plugin loading or reaching the engine. Exercise the real path (list + generate
+ cache) from the repo venv against the running server:

```bash
cd $HERMES_HOME/hermes-agent && venv/bin/python - <<'PY'
import sys, importlib.util; sys.path.insert(0, os.getcwd())
spec = importlib.util.spec_from_file_location("img", "<abs>/plugins/image_gen/<name>/__init__.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
p = m.<ProviderClass>()
print(p.is_available(), [r["id"] for r in p.list_models()], p.default_model())
print(p.generate("...", aspect_ratio="landscape", model="<id>"))
PY
```

`hermes tools` is interactive-only (refuses non-interactive runs), so this
script is the automated check; a successful `generate()` proves the plugin,
engine, and cache path together. And a `comfy install` that short-circuits with
"already installed" does NOT mean torch is present — confirm with the workspace
venv's own python (`import torch`) before debugging plugins against it.
