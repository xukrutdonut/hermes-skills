# Desktop feature flags and gated surfaces

The desktop app gates some GUI surfaces behind feature flags resolved in
`apps/desktop/electron/feature-flags.ts`. These are **compiled into the build**;
they are not config.yaml settings and no env var overrides them in a packaged
build. If a user asks to show/hide one of these surfaces, treat the feature
flag as the authority, not `hermes config set`.

## The `localModels` flag (the one users hit)

Controls every **"Local Models"** surface in the desktop GUI:

- the *model-menu* row "Ejecutar en local · gratis, privado" / "Run locally"
  (`local-setup-menu-row.tsx`, gated by `$localModelsEnabled`)
- the first-run onboarding step "Este ordenador puede ejecutar un modelo
  localmente" (es_first_run.ts)
- the statusbar system-resources (VRAM/RAM) item
- the Settings → Providers → Local Models pane and its rows

Default resolution (`feature-flags.ts`): **ON on win32/darwin and linux
x64/arm64**, OFF elsewhere unless launched with `--local`. There is no
opt-out: no config key, no env var, `local_runtime.enabled` in config.yaml
**does not** gate it (that key only controls the managed llama.cpp runtime
behaviour server-side). `$localModelsEnabled` is set once from
`window.hermesDesktop?.localModelsEnabled`, which comes from preload's
`launchFlags?.localModels === true`, which comes from main.ts's
`ipcMain.on('hermes:feature-flags')` → `resolveFeatureFlags`. Static for the
window's lifetime.

**Pitfall:** if the user runs a packaged build and the local-models offer won't
dismiss, the fast non-code route is only the statusbar item (hide it via the
statusbar's own menu, `$statusbarHiddenIds`). The model-menu row and first-run
step do NOT dismiss in-app; removing them means changing the build.

## To actually disable a gated surface in a packaged build

Two real routes, both fragile against `hermes update` (which overwrites the
build):

1. **Rebuild** editing `apps/desktop/electron/feature-flags.ts` so the flag
   returns false on your platform → `npm`-build + bundle the desktop app.
2. **Patch the running app.asar** (the bundled JS that resolves/consumes the
   flag, e.g. force the flag store to false) → repack asar, restart the app.

Because the owning process is `release/linux-unpacked/Hermes`, do NOT relaunch
the user's app to take a flag; CDP diagnostic ports are closed in packaged
builds anyway (`inspecting-hermes-desktop-dom`).

## Routing table → add this row

| User wants... | Load |
|---|---|
| Show/hide a desktop feature surface (Local Models offer, first-run, statusbar) | `references/desktop-feature-flags.md` |
