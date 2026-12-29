# LM Studio Plugin Troubleshooting (OmniMind and similar)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


LM Studio plugins (Extensions) live in `~/.lmstudio/extensions/plugins/<author>/<name>/`.
Plugin config is stored centrally in `~/.lmstudio/.internal/global-plugin-configs.json`
(a JSON map of plugin identifier to field key/value pairs). Server logs are in
`~/.lmstudio/server-logs/YYYY-MM/YYYY-MM-DD.N.log`.

### Key Locations

- Plugin source: `~/.lmstudio/extensions/plugins/<author>/<name>/src/`
- Plugin bundle (what actually runs): `~/.lmstudio/extensions/plugins/<author>/<name>/.lmstudio/production.js`
- Plugin config: `~/.lmstudio/.internal/global-plugin-configs.json`
- Server logs: `~/.lmstudio/server-logs/YYYY-MM/YYYY-MM-DD.N.log`
- App settings: `~/.lmstudio/settings.json`

### Patching Plugin Code

LM Studio plugins ship both TypeScript source (`src/`) and a bundled
`production.js` (esbuild bundle). Patch BOTH:
- `production.js` is what actually runs -- patches here take effect immediately.
- `src/` is what gets recompiled if LM Studio rebuilds the plugin -- patches
  here survive recompilation.

The bundle is minified but readable (esbuild format, not full mangling).

### Plugin Crash from Missing obsidianVaultPath

If a plugin requires `obsidianVaultPath` and it points to a non-existent
directory, the plugin's file watcher crashes on startup:

```
[ERROR] Vault path does not exist: <path>
[ERROR] Failed to activate plugin: ENOENT
```

**Fix:** Patch the watcher module (both in `src/` and the `production.js`
bundle) to check `if (!fs.existsSync(vaultPath))` before initializing the
watcher -- log a warning and skip, instead of throwing. This lets Zotero-only
operation work without an Obsidian vault.

### Restarting LM Studio (AppImage)

`pkill -f 'LM-Studio.*AppImage'` sends SIGTERM but the AppImage's Electron
processes often survive it. Use `kill -9` on the main PID + zygote PIDs, then
confirm with `pgrep` before relaunching. The launch script is typically at
`~/lmstudio/launch-lmstudio-*.sh` (sets Intel Arc/SYCL env vars).

See `references/lm-studio-plugin-troubleshooting.md` under
`desktop-electron-app-repair` for the full OmniMind case study.

