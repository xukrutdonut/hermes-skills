# Desktop App 'Doesn't Start' — Silent .desktop Failures

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


When the user reports a GUI app (LM Studio, etc.) "doesn't start" but the
backend/API side is healthy, the failure is usually in the launch chain, not
the app. Diagnose in this order:

1. Read the user-level `.desktop` file (`~/.local/share/applications/*.desktop`)
   and whatever its `Exec=` points to — often a wrapper script, not the binary.
2. Follow the wrapper: versioned filenames hardcode the app version, so an
   update that deletes the old AppImage/binary makes `exec` die silently with
   no window and no visible error.
3. Run the wrapper manually in a terminal and capture its output before
   touching drivers, GPU state, or config.

Rule: make launcher wrappers version-agnostic — resolve the newest
AppImage/bin at launch (`ls -t ~/app/LM-Studio-*-x64.AppImage | head -1`) and
fail loudly with a message if none exists, instead of hardcoding a version.
Future app updates then never break the .desktop entry.

Verification: launch via the wrapper in background, confirm the app process
is alive after ~15s and the log shows normal startup (version migration
lines, no exec error). Expect benign "Failed to find local API server"
noise when the real server runs in a container.

