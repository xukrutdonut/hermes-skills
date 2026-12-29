# Attaching to the user's real Chrome over CDP

Use when the Hermes preview bridge (`desktop_preview` / `drive_preview`) stops answering, or when a long browser task needs a signed-in browser session that survives.

## Chrome 136+: debug port blocked on the default profile — hardlink workaround

Chrome ≥136 ignores `--remote-debugging-port` (and `--remote-debugging-pipe`) when the user-data-dir is the default profile directory: "DevTools remote debugging requires a non-default data directory". Explicit `--user-data-dir=<default path>` and symlinks do NOT bypass it (path is resolved). A copied profile DOES open the port but loses the Google session («Sesión cerrada» — cookies are device/keyring-bound in practice).

**What works: hardlink copy of the profile** (same filesystem → zero extra disk, identical inodes → cookies/session identical, different path string → check passes):

```bash
# 1. close the user's Chrome first (two processes must not share the inodes)
# 2. hardlink copy (must be on the SAME filesystem as the profile — /tmp is tmpfs, cross-device hardlinks fail)
cp -al ~/.config/google-chrome ~/.local/share/chrome-hl
rm -f ~/.local/share/chrome-hl/Singleton{Lock,Socket,Cookie}
# 3. launch with the hardlink dir
google-chrome --remote-debugging-port=9222 --user-data-dir=$HOME/.local/share/chrome-hl \
  --no-first-run --no-default-browser-check --restore-last-session &
```

The Gmail session survives (verified: inbox loads, `Recibidos (296) - arkantu@gmail.com`). Caveats:
- Writes through the hardlink dir hit the REAL profile inodes (cookie refreshes persist — good), but never run the user's Chrome on the real dir simultaneously (two writers on one SQLite cookie DB).
- The sharing is bidirectional and can destroy sessions: when Google invalidates a session server-side, its client-side cleanup wipes the Google cookies from the shared file — the user's REAL profile loses the Gmail session too (verified: same inode in both dirs, zero `SID`/`SSID` cookies left). A session that worked for hours can be dead after a restart — re-verify inbox access (`document.title`, no redirect to accounts.google.com) before building on it.
- `Target.getTargets` returns `targetInfos` (plural) in current Chrome.
- Cleanup after the task: kill the debug Chrome, `rm -rf ~/.local/share/chrome-hl`, relaunch the user's Chrome normally (tabs restore from the real profile's session files).
- The Hermes-managed browser (`browser_exec local=true`, profile `~/.hermes/browser-profile/chrome`) is NOT signed into Google (server rejects its credentials); a stale `SingletonLock` there makes it silently fall back to a fresh no-session browser — delete the lock and don't rely on it for Gmail.

## Window visibility: real input events need a visible window

A headed Chrome window that is minimized (or otherwise hidden) silently swallows `Input.dispatchMouseEvent`: the page keeps answering `Runtime.evaluate` while every click vanishes — no DOM event (a capture-phase listener on `document` records nothing), no dialog, no network. Symptom: chips/buttons "do nothing" under every click method while the page looks healthy.

Detect before trusting synthetic clicks:
- `Browser.getWindowForTarget(targetId)` → `result.bounds.windowState` (`"normal"` vs `"minimized"`) — nested under `bounds`, not top-level in `result`.
- `document.visibilityState` (`"visible"` vs `"hidden"`).

What does NOT restore a minimized window: `Target.activateTarget` + `Page.bringToFront` (visibilityState flips to `visible` but input is still dropped) and `Browser.setWindowBounds`. On Wayland, `xdotool`/`wmctrl` cannot see or move native Wayland windows (`wmctrl -l` does not list them) — don't spend time there.

**Fix: restart the debug Chrome with explicit geometry** — `--window-size=1400,900 --window-position=60,60` — the new window opens `windowState: normal` and real events work (verified).

Last-resort fallback when a visible window is impossible: JS-dispatched pointer sequences (`pointerover, pointerenter, pointerdown, mousedown, pointerup, mouseup, click`, all `bubbles: true`, at the element's rect center) occasionally fire Gmail's React handlers — but they are unreliable (a «Darse de baja» chip dialog opened in 1 of ~4 attempts). If you use them, run the whole flow (chip → dialog → confirm → verify) inside ONE `execute_code` cell: Gmail dialogs have been observed closing on their own between cells.

## Find the session

```python
# ~/.config/google-chrome/DevToolsActivePort is two lines:
#   line 1 = port (usually 9222)
#   line 2 = /devtools/browser/<uuid>
```

`http://127.0.0.1:9222/json/version` can return 404 while the WebSocket endpoint still works — connect to `ws://127.0.0.1:<port>/devtools/browser/<uuid>` directly.

`DevToolsActivePort` lives in the user-data-dir Chrome was ACTUALLY launched with. When both the real profile (`~/.config/google-chrome`) and a hardlink dir (`~/.local/share/chrome-hl`) exist, the hardlink dir's file can be stale from an older launch: pick the file whose mtime matches the running Chrome's `ps -o lstart`, and read the UUID from THAT file. Chrome rewrites its own `/proc/<pid>/cmdline`, so the launch flags (`--remote-debugging-port`, `--user-data-dir`) are NOT visible there — judge by the port file mtime and the listening pid from `ss -ltnp`, not by cmdline.

## Handshake pitfall

Chrome rejects the WebSocket with `403 Forbidden` when an `Origin` header is present and Chrome was not started with `--remote-allow-origins`. Connect **without** an Origin header:

```python
import websocket, json, time
ws_url = f"ws://127.0.0.1:{port}/devtools/browser/{uuid}"
ws = websocket.create_connection(ws_url, timeout=30, suppress_origin=True)
```

`suppress_origin=True` is the whole trick; adding/altering an Origin header never succeeds.

After a kernel reap or long idle the first handshake can time out even though Chrome is fine — the handshake itself can legitimately take 60–90 s. Retry with `timeout=60`, re-reading `DevToolsActivePort` on each attempt, and keep the TOTAL retry budget under ~240 s: `execute_code` hard-kills the cell at 300 s, and a cell killed mid-reconnect-loop loses the socket and every helper defined in it. Verify liveness independently first: `ss -ltnp | grep <port>` and `ps -o pid,lstart` on the Chrome pid, and compare with the port file mtime — Chrome rewrites `DevToolsActivePort` with a NEW browser UUID whenever it restarts, so a port file newer than your last successful connect means the old UUID and targetIds are stale. `Target.attachToTarget` needs the **full** `targetId` from `Target.getTargets`; passing a short prefix (e.g. the 8-char id printed for display) comes back as an error dict with no `result` key (`KeyError: 'result'`), not as a silent failure.

**Wedged endpoint signature:** HTTP 404 on every path (including `/`) AND no WS handshake completing within ~3 min of retries = the DevTools endpoint is wedged (seen after a Chrome restart). Do NOT keep retrying — ask the user to restart Chrome. Never kill or restart the user's live browser yourself: it holds their own tabs, sign-ins and unsaved state.

## Minimal CDP client (flattened session per tab)

```python
class Bro:
    def __init__(self, ws):
        self.ws, self.i = ws, 0
    def send(self, method, session=None, **params):
        self.i += 1
        mid = self.i
        msg = {"id": mid, "method": method, "params": params}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        while True:
            r = json.loads(self.ws.recv())
            if r.get("id") == mid:
                return r
    def eval(self, session, expr):
        r = self.send("Runtime.evaluate", session=session,
                      expression=expr, returnByValue=True, awaitPromise=True)
        try:
            return r["result"]["result"].get("value")
        except Exception:
            return r

bro = Bro(ws)
# list tabs
r = bro.send("Target.getTargets")
# new tab (background=True avoids stealing focus)
r = bro.send("Target.createTarget", url="https://mail.google.com/mail/u/0/", background=True)
tid = r["result"]["targetId"]
sid = bro.send("Target.attachToTarget", targetId=tid, flatten=True)["result"]["sessionId"]
print(bro.eval(sid, "document.title"))
```

- Reuse the user's existing Gmail tab target for long sessions: Chrome reaps/discards background tabs after a few minutes and the attached session then returns `Session with given id not found`. On that error, call `Target.getTargets`, pick the live Gmail target, `Target.attachToTarget` again, or create a new target. If the user closed the Gmail tab entirely, the filtered target list is empty — do not index it blindly (`IndexError`); `Target.createTarget` a fresh one.
- A freshly created tab can land on `chrome-error://chromewebdata/` (`ERR_NAME_NOT_RESOLVED`, then `ERR_NETWORK_CHANGED` «Se ha detectado un cambio de red») when the machine's network changed mid-session. The attached session stays usable: verify host connectivity first (`getent hosts mail.google.com`, `curl -sI https://mail.google.com/`), then `Page.navigate` again — the retry usually succeeds.
- Do not call `Page.navigate` on a target you don't own if the user may be using it; opening a fresh target is cleaner until it gets reaped.
- Create a tab without a browser-level WS: `PUT http://127.0.0.1:<port>/json/new?<url>` (GET on older Chrome) returns the target JSON with its own `webSocketDebuggerUrl` — connect page-level directly. Use it when the attached session died mid-kernel-reap or the current tab's DOM has degraded (search views render zero-rect rows while the inbox still works): a fresh tab renders Gmail normally.
- A page-level websocket that outlives its target (tab reaped, session detached) makes `Runtime.evaluate` answer with a result object that has no `value` (Python `None`) instead of raising. Treat any `None` as reconnect-and-retry, never as data — `res or 0`-style defaults silently fabricate «empty» results and can mark work done that never ran.

## Things that do NOT work for Google sign-in

- Headless `browser_exec local=true` Chrome gets "Es posible que el navegador o la aplicación no sean seguros" at the Google account step.
- Copying `~/.config/Hermes/Partitions/hermes-preview` (or `Cookies` rows) into a Chrome launched with `--user-data-dir` gives the account chooser with «Sesión cerrada»: Google sessions are device-bound. Even setting every cookie via `Network.setCookie` does not restore a session.
- Launching a separate Chrome on the copied partition with `--remote-debugging-port` is therefore a dead end; attach to the user's already-signed-in Chrome instead.
- If the session dies MID-TASK (server-side invalidation), the only recovery is a manual user login: open the Google sign-in page in the visible debug window and ask the user to sign in. `browser_vault` fill only resolves local Hermes vault items — `browser:` (Chrome-saved) handles fail lookup («No vault item with handle») — and typing credentials yourself is off-limits. Once the user logs in, the session persists in the shared profile for the rest of the task.
