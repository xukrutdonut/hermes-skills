# Minecraft via Prism Launcher (Flatpak) — launch hangs and config levers

App: `org.prismlauncher.PrismLauncher` (Flatpak). Data dir — host path == path seen inside the sandbox:
`~/.var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher/` (call it `<P>`).
Layout: `<P>/instances/<name>/` holds `instance.cfg`, `mmc-pack.json` and `minecraft/` (game dir: `options.txt`, `logs/latest.log`, `saves/`). Global config: `<P>/prismlauncher.cfg` (`[General]` + `[UI]`).

## Diagnose

1. Game log: `<P>/instances/<name>/minecraft/logs/latest.log`.
2. `grep -iE 'Using graphics backend|Timed out whilst acquiring' latest.log`.
   MC 26.x defaults to the Vulkan backend; on this desktop (Intel Arc iGPU, Mesa in the Flatpak runtime, Wayland) Vulkan hangs at window creation with a repeating `Couldn't acquire next surface texture ... Timed out whilst acquiring next image` loop and never presents a frame. OpenGL (Mesa GL 4.6) works — verified repeatedly.
3. Stuck game process: `pgrep -f 'instances/<name>/natives'` → kill it before fixing anything.
4. The hang returning after an update is expected, not a regression: a new instance or version bump regenerates `options.txt` with the default (broken) backend.

## Per-instance fix (quick, does not survive updates)

In `<P>/instances/<name>/minecraft/options.txt` set:

```
preferredGraphicsBackend:"opengl"
```

Quoted lowercase value (enum `DEFAULT`/`OPENGL`/`VULKAN`). The game reads it at startup and rewrites the file keeping the value. A missing/partial options.txt is fine — the game fills defaults for absent keys.

## Global fix: PreLaunchCommand (survives new instances and version updates)

Mechanism (verified against Prism source): every instance registers the global `[General]` settings as overrides gated by its own override flag; with `OverrideCommands=false` (the default) the global `PreLaunchCommand` runs for that instance before the game. It executes as program+args (no shell) with the instance environment: `$INST_MC_DIR` (the `minecraft/` dir), `$INST_DIR`, `$INST_NAME`, `$INST_ID`, `$INST_JAVA`.

1. Helper script — place it inside the Prism data dir, which the sandbox always sees at its real path; do not assume other home paths are visible (verify any path with `flatpak run --command=sh org.prismlauncher.PrismLauncher -c 'ls <path>'`). The runtime provides `/usr/bin/sh`, `sed`, `grep`. Check whether it is already installed at `<P>/prism-force-opengl.sh` before recreating it:

```sh
#!/bin/sh
# Force Minecraft's OpenGL backend (workaround for the MC 26.x Vulkan hang on
# Intel Arc + Mesa + Wayland). INST_MC_DIR is exported by Prism per instance.
[ -n "$INST_MC_DIR" ] || exit 0
mkdir -p "$INST_MC_DIR" 2>/dev/null
f="$INST_MC_DIR/options.txt"
if [ -f "$f" ] && grep -q '^preferredGraphicsBackend:' "$f"; then
    sed -i 's/^preferredGraphicsBackend:.*/preferredGraphicsBackend:"opengl"/' "$f"
else
    printf 'preferredGraphicsBackend:"opengl"\n' >> "$f"
fi
```

`chmod +x` it. Test inside the sandbox before wiring it up: `flatpak run --command=sh org.prismlauncher.PrismLauncher -c 'INST_MC_DIR=<tmpdir> <P>/prism-force-opengl.sh && cat <tmpdir>/options.txt'` — idempotent across repeated runs.

2. Wire it up with Prism FULLY closed (it rewrites `prismlauncher.cfg` from its in-memory copy on any settings change and would silently revert an external edit):

```
sed -i 's|^PreLaunchCommand=$|PreLaunchCommand=/usr/bin/sh <P>/prism-force-opengl.sh|' <P>/prismlauncher.cfg
```

Plain INI value with spaces reads back fine (Prism's INI layer is QSettings-based).

3. Verify: launch any instance — ideally a freshly created one — and check `latest.log` shows `Using graphics backend OpenGL` with zero timeout lines.

Undo (if the backend hang is fixed upstream): empty the line back to `PreLaunchCommand=`.

## Why there is no simpler lever

- Minecraft reads no env var or system property for the graphics backend (the only renderpearl property is `renderpearl.vulkan.allowcpudevice`).
- `--graphicsBackend opengl` IS a Minecraft program argument (jopt-simple in `Main`), but Prism passes game args through its own IPC (NewLaunch.jar `org.prismlauncher.launch.gameargs`), so there is no user-facing field to inject it.
- Global `JvmArgs` in `prismlauncher.cfg` also applies to every instance (same registerOverride mechanism, gate `OverrideJavaArgs=false`), but it only carries JVM arguments — a game argument there makes the JVM refuse to start.
- So the levers are exactly two: per-instance `options.txt`, or the global `PreLaunchCommand` script above.
