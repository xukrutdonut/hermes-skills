---
name: flatpak-app-launch-troubleshooting
description: Use when a Flatpak GUI app will not start or hangs.
version: 1.0.0
author: hermes-curator
license: MIT
metadata:
  hermes:
    tags: [flatpak, desktop, systemd-user, wayland]
    related_skills: [gnome-desktop-tweaks]
---

# Flatpak app will not start

## When to Use

- The user clicked a Flatpak app and nothing happened, or it flashed an error and vanished.
- `flatpak run` returns quickly and journald shows the app scope living a few hundred milliseconds.
- The app process stays alive for minutes but its window freezes or never presents (game/launcher render hang).
- A Flatpak app starts but cannot find a binary or a mount it needs inside the sandbox.

Not for: slow starts, crashes after minutes of use, or app-specific data problems — those need the app's own skill.

A Flatpak launch that "does nothing" or flashes an error almost always has one of three causes. Order the checks by cost: process/lock first (seconds), then mounts, then the sandbox runtime.

## 1. It exits in under a second: another instance owns the app

Firefox-derived apps (Zotero, Thunderbird, anything with a single-instance `.desktop` handoff) grab a session-bus name such as `org.mozilla.<app>.<base64-profile>`. If **another install** of the same app is already running — a tarball/AppImage/manual install, often started by a user systemd unit — the Flatpak acquires the name, hands the request over and exits. journald then shows only `app-flatpak-<id>-<n>.scope: Consumed ~150ms CPU time`.

A leftover `Sandbox: CanCreateUserNamespace() clone() failure: EPERM` line is **normal noise** for the runtime and is not the cause; do not chase it.

```
systemctl --user list-units --all | grep -i <app>          # a native unit holding the profile
ps -o pid,etime,pcpu,stat -p $(pgrep -f '<app>-bin -app')  # etime of days + poll_schedule_timeout = zombie
tr '\0' ' ' < /proc/<pid>/cmdline                          # /app/... = flatpak, /home/... = tarball
ls -la ~/.<app>/<app>/*/lock                               # symlink target names the owning pid
```

Fix: TERM then KILL the owner, delete `lock` and `.parentlock` in the profile, and `systemctl --user disable --now <native-unit>` so login starts only one copy. Both installs usually share the same data directory, so exactly one may run; re-enable the native unit only if the user prefers that build. Downstream services talking to the app's local HTTP API keep working either way.

## 2. It starts and dies with a bwrap mount error

Symptom in `journalctl --user`: `bwrap: Can't bind mount /mnt on /mnt: Unable to apply mount flags: remount "/newroot/...": No such device`. A dead autofs/sshfs/loop mount under a bind-mounted parent poisons the sandbox for **every** Flatpak app, not just this one.

Check `findmnt -l | grep -i <mount>` for entries whose source is unreachable, then stop the automount unit, `systemctl reset-failed` it and `umount -l` the dead path. Mounts declared `noauto,nofail` are safe to drop until the backing host returns.

## 3. It runs but the app's own dependencies are missing inside the sandbox

The runtime ships its own `/usr`; host binaries (`/usr/bin/node`, `/usr/local/bin/*`) are invisible, and `flatpak-spawn` is only available to the top-level sandbox process — children spawned by an interpreter die with `flatpak-spawn: not found` or EPIPE.

Fix: install the toolchain under `$HOME` (shared via `filesystems=home`) and extend PATH with a user override, keeping the runtime paths verbatim because the override replaces the whole value:

```
mkdir -p ~/.local/<tool>/bin && cp /usr/bin/<tool> ~/.local/<tool>/bin/
flatpak override --user --env=PATH=$HOME/.local/<tool>/bin:$HOME/.local/bin:/app/bin:/usr/bin <app-id>
```

Env overrides only apply to new processes: `flatpak kill <app-id>` before relaunching. Verify from inside, never from the host shell: `flatpak run --command=sh <app-id> -c '<tool> --version'`.

## Verifying the app is really up

Launch as a tracked background process (`background=true`), never `setsid`/`nohup` — a detached child hides failures and survives the session.

GUI checks that work for a Wayland-native Flatpak: `wmctrl` and `xwininfo` list **nothing** (the window is not in XWayland), and `org.gnome.Shell.Introspect.GetWindows` answers `AccessDenied`. Trust these instead:

- `ls -l /proc/<pid>/fd` shows a `wayland` socket
- the app's data file (WAL, cache) has a moving mtime
- the app's own local API answers: `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:<port>/...` → 200

## 4. App "hangs" on a splash/update check but the network is fine: wrong GPU picked

A machine with two GPUs (e.g. an iGPU + a headless NVIDIA compute card like Tesla V100) can make a GUI Flatpak freeze on its startup/update screen. The app enumerates devices, picks the "most powerful" one — the headless compute GPU — rendering fails, the event loop stalls, and HTTP requests to update servers pile up in CLOSE-WAIT (`ss -tpn | grep CLOSE-WAIT`). The network is fine (`curl` to the same hosts answers instantly from the host).

Proof it is the GPU: the app's fds include `/dev/nvidia0`, `/dev/nvidiactl`, `renderD129` and a growing `~/.var/app/<id>/cache/nvidia/GLCache/` — not just `/dev/dri/renderD128`.

Fix with a per-app flatpak override so the sandbox only sees the iGPU (paths verified inside the sandbox first):

```
flatpak override --user <app-id> \
  --env=VK_ICD_FILENAMES=/usr/lib/x86_64-linux-gnu/GL/vulkan/icd.d/intel_icd.x86_64.json \
  --env=__GLX_VENDOR_LIBRARY_NAME=mesa \
  --env=DRI_PRIME=0
```

Verify by relaunching and checking the app's fds contain only `renderD128`, zero `nvidia` nodes, and no CLOSE-WAIT sockets reappear after 3+ minutes. The compute GPU stays available for its real job (the host driver is untouched).

### Black window on Tauri/WebKitGTK apps: it is NOT wgpu

Tauri v2 apps (Modrinth App `com.modrinth.ModrinthApp`, etc.) render the window through WebKitGTK, not wgpu. Detect before assuming: `grep -aoE 'wgpu|glow|softbuffer|glutin|egui|webkit|webview' <binary-in-sandbox>` — hundreds of `webkit`/`webview` hits and no `wgpu` means the WGPU_BACKEND fix below does nothing. WebKitGTK paints via EGL/GL (iris) over the Xe KMD driver and silently presents a black window; the Mesa Xe KMD warning still appears at startup. Fix with the WebKit env override, applied with `flatpak override --user <app-id> --env=WEBKIT_DISABLE_DMABUF_RENDERER=1` (persist) then `flatpak kill` + relaunch. If still black, escalate to `--env=WEBKIT_DISABLE_COMPOSITING_MODE=1` or `--env=LIBGL_ALWAYS_SOFTWARE=1`. Do not add WGPU_BACKEND/VK_ICD_FILENAMES for these apps — unset them from the override to keep diagnosis clean.

Note: the real binary of a Flatpak app is the `-wrapped` ELF (`/app/bin/modrinth-app` is a wrapper; grep `modrinth-app-wrapped`). The process COMM is truncated to 15 chars (`modrinth-app-wr`), so find it with `ps -eo pid,comm,args | grep -i <app>` and match the `-wr` comm, not the full id.

### Black window after the GPU fix: force the app's render backend

If the app now runs (correct GPU, no hang, live network) but the window is **black**, the renderer chose a backend that fails to present on this driver. Suspect this first for Rust winit/wgpu apps (detect by `grep -aoE 'wgpu|winit|vulkan' <binary>` in the sandbox). wgpu defaults to the GL/EGL path, and Mesa warns it is *"experimental with Xe KMD"* — the Xe kernel driver presents a blank surface silently. Enabling `RUST_LOG=wgpu_core=debug,wgpu_hal=debug` (passed via `flatpak run --env=...`) shows the chosen `AdapterInfo`: `backend: Gl` = the broken one, `backend: Vulkan` = good.

Add to the same override and relaunch (kill first — env only applies to new processes):

```
--env=WGPU_BACKEND=vulkan
```

Then re-check the log shows `backend: Vulkan` with the iGPU in `AdapterInfo`. The black-window is a present-path failure, not a stall — process stays alive/renderD128 open while the surface stays empty, so verify via the render log, not just liveness.

### App launches but the window never presents: a render-backend timeout loop

If `ps` shows the app's process alive for minutes, the sandbox launched fine — the fault is inside the app. Read the app's own logs first (`~/.var/app/<id>/data/...`): a repeating surface/swapchain timeout (`Couldn't acquire next surface texture ... Timed out whilst acquiring next image`) means the render backend never presented a frame. Find the backend line (`Using graphics backend ...`) and diff it against an older config or instance that worked — a version that flipped its default to a backend Mesa/Wayland cannot present (e.g. Vulkan on Intel Arc + recent Mesa) hangs exactly like this. Fix in the app's config, not with flatpak overrides: for Minecraft via Prism Launcher, set `preferredGraphicsBackend:"opengl"` in the instance's `options.txt` (valid values `default`/`opengl`/`vulkan`), kill the stuck java process first, then relaunch and verify the log shows `Using graphics backend OpenGL` with zero timeout lines. Full recipe — including the global `PreLaunchCommand` fix that survives new instances and version updates — lives in `references/prism-launcher-minecraft.md`. If the hang returns after a game update, suspect regenerated default config before re-debugging: a new instance or version bump ships a fresh config selecting the broken backend again, and a per-instance fix does not survive that. Edit app configs only while the owning process is stopped: the game rewrites `options.txt` on exit, and a launcher that caches settings in memory (Prism) rewrites its whole cfg file from that copy whenever any setting changes — an external edit made while it runs is silently reverted; close the launcher completely before editing its cfg.

## Pitfalls

- Do not "fix" a launch by reinstalling the Flatpak before checking `ps` for a second install of the same app; the profile lock reproduces immediately after the reinstall.
- A `lock` symlink or `.parentlock` with no matching live pid is stale — delete it, do not wait for the app to clear it.
- Killing a windowless process is not proof the user lost work: these apps journal to SQLite continuously. Confirm the data file exists before killing, and tell the user what you killed and why.
- An app that IS running but appears hung can be indexing a huge restored workspace/vault (e.g. Obsidian opening the whole home tree: hundreds of thousands of files). Check its config for the last-open folder/workspace before killing: a `--type=renderer` child with open fds and growing memory is normal; the fix is to point it at a dedicated folder, not to reinstall.
- Before reaching for `flatpak override`, check `ps` for a live app process and read the app's own logs under `~/.var/app/<id>/data/`: a process alive for minutes proves the sandbox launched fine and moves the fault into the app's config or render backend.
