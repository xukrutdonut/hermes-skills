# 5. The embedding app can override the model from its own prefs

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


When pi is driven by a host application, that app usually picks the model per conversation from its own settings, and its choice wins over `defaultModel`. Find it in the app's config (for the Zotero chat plugin: the JSON string in `extensions.zotero-chat.settings` inside `<profile>/prefs.js`, key `model.pi` as `provider/modelId`) and set both places consistently.

Editing `prefs.js`: the settings value is a JSON-escaped string inside a `user_pref(...)` line and the nested
`\\\"` escaping breaks `patch` fuzzy-matching — edit it with a python `str.replace` of the plain
`provider/modelId` substring, not the patch tool.

**`model.pi` must point at the id the engine CURRENTLY serves (`/v1/models`, sin sufijo de shard).** A stale
`model.pi` aimed at an unloaded or ghost id (e.g. the `...-00001-of-00003` file name instead of the served
`Qwen4-35B-A3B-Q4_K_M`) is why "el modelo no aparece en Zotero" while `docker logs rs-serve` shows no load
and `/v1/models` lists a DIFFERENT resident model via `meta.n_ctx`. Diagnose the widget against the serve:
which model is resident (`meta.n_ctx` set) is the truth — a widget showing the other one has a stale
`model.pi`. Changing it requires reloading the pref: reopen the panel or restart the app; the `pi-acp`
bridge spawns fresh with the new value.

### Skills of an embedded chat (zotero-chat) live in the plugin dir, not `.pi/<profile>`

The Zotero chat panel loads its OWN skills from
`~/.zotero/zotero/<profile-ish>/zotero-chat/skills/<name>/SKILL.md` — one folder per skill, Anthropic-style
frontmatter (`name` + `description`), not from `.pi/<profile>/skills`. The panel lists every folder there,
so that is where a new skill for the chat must be written (a `create-skill` skill ships inside
`.agents/skills/` teaching this). Two traps when you edit them:

- The chat's cwd `AGENTS.md` can carry an instruction that CONTRADICTS the real environment (e.g. a stale
  block saying "No hay shell ni zotero-cli" left over from an older panel agent, when pi-acp pi DOES have
  bash and zotero-cli). The agent obeys the stale block, stays pinned on the panel's single MCP tool, and
  loops. When an embedded agent loops on one tool and never touches the shell, grep its cwd `AGENTS.md`
  for a "no shell" claim before blaming the model — the instruction file is the cause.
- **The same false "solo tool X, no hay shell" brief is also INJECTED by the embedding extension's own
  brief-rewrite code, not only by cwd AGENTS.md.** In the Zotero panel the profile extension
  `~/.pi/<profile>/extensions/zotero/index.ts` hooks `pi.on("input")` and replaces the panel's brief with
  a SHORT_BRIEF declaring "Tu unica herramienta es `zotero`. No hay shell, ni zotero-cli, ni acceso a
  ficheros" — a plain lie once MCP tools are exposed. Even after `defaultTools` / `toolExposure` are
  correct and `toolsAdded` shows the MCP tools, that brief is thrown at the model on EVERY request, so a
  model with 30 real tools keeps calling `zotero`/`zotero_search_items` to hunt studies instead of
  touching `mcp__zotero_graph__zotero_meta_forest` (the searches are slow too, so it "stays thinking").
  When an embedded agent has the tools in `toolsAdded` but never calls them and keeps looping the panel's
  single tool, grep the extension source for the brief text (`grep -n "<zotero-panel-brief>"
  <profile>/extensions/zotero/index.ts`) as well as `AGENTS.md`, and edit the SHORT_BRIEF to name the MCP
  tools and say to use them directly. Remember the config files in BOTH the allowlist (`defaultTools`,
  `mcp.json`) and the extension brief must be consistent for the weak model to reach an MCP tool.
- A skill tied to a specific collection/topic ("meta-analisis-mogad") should be a generic one
  ("metaanalisis") parameterized by which collection the user names; a collection-specific skill is a
  pass-through learning artifact. The chat's `SYSTEM.md` (per-profile at `~/.pi/zotero/SYSTEM.md`) is
  where repeat-guards and REQUIRED-arg rules live; each new MCP tool needs its entry in the widget's
  `toolExposure` (`"*": "codemode"` hides it) and a wildcard in `defaultTools`.

