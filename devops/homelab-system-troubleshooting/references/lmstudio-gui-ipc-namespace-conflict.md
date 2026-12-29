# LM Studio GUI Closes Immediately — IPC Namespace Conflict with Docker Container

## Symptom

LM Studio GUI starts, shows "App is ready", then 4 seconds later logs
"User chose to quit llmster" and closes cleanly (not a crash/segfault).
On restart, same behavior. The GUI may also prompt to "interrupt llmster"
before opening.

## Root Cause

A Docker container running llmster (e.g. `lms-amd-rx480` for the AMD RX480
dGPU) was started with `--ipc host` (or `ipc: host` in docker-compose).
This shares the host's IPC namespace with the container. The container's
llmster daemon creates IPC sockets that the host's LM Studio GUI detects
as a **local** llmster instance ("Detected running llmster instance on
port 41343"). The GUI then quits because it expects to be the only
llmster process on the machine.

This is NOT a LMLink issue — LMLink connects devices via TCP (port 41344),
not IPC. The conflict is purely from the shared IPC namespace.

## Fix: Remove `ipc: host` from the Container

Give the container its own private IPC namespace. LMLink still works
because it uses TCP, not IPC.

### docker-compose.yml change

```yaml
# BEFORE (broken):
services:
  lms-amd:
    ipc: host
    ports:
      - "1235:1234"

# AFTER (fixed):
services:
  lms-amd:
    # No ipc: host — container gets private IPC namespace.
    # LMLink connects via TCP (port 41344), not IPC.
    ports:
      - "1235:1234"
      - "41344:41344"   # LMLink port
```

### Verify IPC isolation

```bash
docker inspect <container> --format '{{.HostConfig.IpcMode}}'
# Should print: private  (NOT host)
```

### Verify LMLink still connects

```bash
# Host sees container as remote device:
/home/arkantu/.lmstudio/bin/lms link status
# This device: intel-arc-vulkan  Status: Online
# Found 1 device:
#   - Khazad-dum-AMD-eGPU  Status: connected

# Container sees host:
docker exec <container> /root/.lmstudio/bin/lms link status
# This device: Khazad-dum-AMD-eGPU  Status: Online
# Found 1 device:
#   - intel-arc-vulkan  Status: disconnected (normal if host llmster not running)
```

## Second Pitfall: `lms link enable` Starts a Conflicting llmster Daemon

Running `lms link enable` on the host via CLI starts a llmster daemon
(PID on port 41343). When the GUI later opens, it detects this daemon
and prompts to interrupt it. If the user kills it, the GUI can open, but
the daemon may respawn.

### Fix: Enable LMLink in Config Without Starting the Daemon

Edit `~/.lmstudio/.internal/lm-link-config.json` directly:

```json
{
  "json": {
    "forceDisabled": false,
    "allowLoadingModelsOnThisMachine": true,
    "allowRemoteBionicSessions": false,
    "deviceIdentifier": "<host-id>",
    "deviceName": "intel-arc-vulkan",
    "preferredDeviceIdentifier": "<container-id>"
  }
}
```

Set `forceDisabled: false` WITHOUT running `lms link enable`. The GUI
will start its own llmster and manage LMLink itself. Also remove any
stale lock:

```bash
rm -f ~/.lmstudio/.internal/llmster-pid.lock
# Kill any lingering llmster from CLI:
sudo kill -9 <pid>  # SIGTERM may not work if process is in R state
```

## Third Issue: LM Studio API Token (SHA512 Hashed, Cannot Extract)

When `tokenMode: required` in `~/.lmstudio/.internal/permissions-store.json`,
the API requires a Bearer token. The token is stored as SHA512 base64 hash
(`clientPasskeySHA512Base64`) — it cannot be reversed to get the plaintext.

### Fix: Disable Auth for Local API

```bash
# Inside the container (or host):
cat /root/.lmstudio/.internal/permissions-store.json | python3 -c "
import sys, json
d = json.load(sys.stdin)
d['json']['tokenMode'] = 'none'
print(json.dumps(d, indent=2))
" > /tmp/permissions-fixed.json
docker cp /tmp/permissions-fixed.json <container>:/root/.lmstudio/.internal/permissions-store.json
# Restart the API server:
docker exec <container> /root/.lmstudio/bin/lms server stop
docker exec <container> /root/.lmstudio/bin/lms server start --bind 0.0.0.0 --port 1234
```

## Files Modified

- `docker-compose.yml`: removed `ipc: host`, added port `41344:41344`
- `entrypoint.sh`: LMLink enable/disable logic (the container entrypoint
  runs `lms link enable` which is fine — it's inside the container's
  private IPC namespace)
- `~/.lmstudio/.internal/lm-link-config.json` (host): `forceDisabled: false`
  without starting CLI daemon
- `permissions-store.json` (container): `tokenMode: none`

## Verification

After all fixes:
1. No llmster process on host before opening GUI: `ps aux | grep llmster`
2. Port 41343 free: `ss -tlnp | grep 41343` (empty)
3. No lock file: `ls ~/.lmstudio/.internal/llmster-pid.lock` (not found)
4. Container LMLink online: `docker exec <container> lms link status`
5. GUI opens and stays open (no "User chose to quit" within seconds)
6. API responds without token: `curl http://localhost:1235/v1/models`
7. Inferencia works: cold start ~5s, warm ~16 tok/s (qwen2.5-3b on RX480)