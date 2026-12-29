# 2g. Subagents: already built in, don't add a second runtime

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


`pi-subagents` (npm, 0.8x) ships as `pi.subagents.bundle` with **13 built-in agents**
(worker, reviewer, researcher, scout, oracle, evidence-auditor, delegate, plus
claude-code/codex-exec/cursor-agent adapters and their `-writer` variants), a
`subagent` tool, `runs.all`/`workflow: true` scripted fan-out, and prompts
`council`, `parallel-review`, `review-loop`, `parallel-research`,
`parallel-cleanup`, `gather-context-and-clarify`. Verify with `/subagents-doctor`
(reports discovery, temp dirs, spawn budget, bridge) and `/subagents-models`.

Consequence: **do not install a third-party subagent package on top** — they all
register a tool named `subagent` and pi refuses to start with
`Tool "subagent" conflicts with .../pi-subagents/bundle/index.js`. Measured costs
of the alternatives, if the bundle is ever removed: `@henryqw/pi-subagent`
+7.2k tokens (7 tools, unusable on a 32k window), `@eggmasonvalue/pi-subagent` conflicts, `@mdgchamomile/pi-subagent` loads and
costs only +365 tokens but duplicates what the bundle already does (its first
probe timed out, so re-measure before believing a single reading — one run of the
same dir reported 17,380 tokens, i.e. less than the base, which is impossible and
means the extension failed to load that time).

Removing it: drop `npm:pi-subagents` from the profile's `packages`, `pi-profile
apply`, then `pi uninstall npm:pi-subagents` to prune node_modules and
`~/.pi/agent/npm/package.json`. It saves only **171 prompt tokens** (18.336 →
18.165) — the 13 agents/skills/prompts cost just their names. What you actually
lose: the `subagent` tool, `/subagents-*` commands and async runs.

**Prompt measurements are not reproducible if the MCP is down**: a run where
openterminal failed to connect read 16.744 instead of 18.165 and made the removal
look like a 1,6k saving. Run the probe twice and only trust a stable pair.

Driving it works but needs headroom: a 30B-int4 local model at a 18k prompt did
not emit the `subagent` tool call within 7 minutes — delegation prompts generate
large arguments. For subagent work point at the cloud provider
(`pi --provider ollama-cloud --model deepseek-v4.1-flash -p '...'`) and verify the
child really ran by checking the number it returns against your own command.

### Subagents inherit defaultProvider — pin them to a cheap model or they saturate the GPU

`pi-subagents` background fan-out (`subagent-runner-bootstrap.js` children) does NOT
get a model of its own: subagents resolve the agent dir's `defaultProvider`/
`defaultModel`. If that default is the big shared GPU (e.g. a `rustingstrata` V100
`:8080` provider), N spawned subagents all hit the same worker and collapse the
user's own processing — every runner shows an ESTAB connection to the model port
and `ps` lists a fan of `pi-subagents .../background/subagent-runner-bootstrap.js`
under one parent `pi`. This is a model-routing bug, not a GPU fault.

Fix in `settings.json`: a `subagents` block overrides the subagents' resolution
without touching the main default — point it at the fastest local model that stays
free (OVMS/OpenVINO `:8006` is the usual candidate, never the GPU the user needs
for their own work):

```json
{"defaultProvider": "rustingstrata",
 "subagents": {"defaultProvider": "ovms", "defaultModel": "LFM2.5-350M-int8-ov",
                "defaultThinking": "off"}}
```

Provider and model must exist in that agent dir's `models.json` (`ovms` provider
was already there), and the change only applies to NEW pi sessions — a running pi
keeps the old provider until restarted. Kill an in-flight fan-out by killing the
runner PIDs plus the parent `pi` (survivor grep must come back empty), and
remember each agent dir (`.pi/zotero`, `.pi/zotero-agent`, ...) has its OWN
`settings.json`/`models.json` — pin subagents per dir, not once globally.

