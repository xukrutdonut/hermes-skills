# jlesage UPX SIGBUS on ARM64 — JDownloader Repair

## Problem

jlesage/jdownloader-2 (and other jlesage/* GUI images) on ARM64 Raspberry Pi 5:
container stuck at 0/1, never reaches Running state. Logs show:

```
[cont-init   ] 10-openbox.sh: executing...
Openbox received signal 7 (SIGBUS).
```

After 3 failures, Docker Swarm stops retrying and the service stays permanently
at 0/1.

## Root Cause

Two compounding issues:

1. **UPX-compressed openbox binary**: jlesage's docker-baseimage-gui compresses
   `openbox` and `obxprop` with UPX (`RUN upx /tmp/openbox-install/usr/bin/openbox`).
   UPX on ARM64 is known to cause intermittent SIGBUS (signal 7) at startup.
   When openbox crashes, the supervisor exits and the container dies with exit 1.

2. **Restart policy too restrictive**: `restart_policy: condition: on-failure,
   max_attempts: 3` means after 3 consecutive openbox crashes, Docker abandons
   the service. It stays at 0/1 permanently — no more retries.

## Fix

### 1. UPX decompression init script

Create a script that runs before the supervisor starts. jlesage's baseimage
executes scripts in `/etc/cont-init.d/` in alphabetical order during init,
before any services start. The openbox init script is `10-openbox.sh`, so our
script must run before it (e.g., `05-decompress-openbox.sh`).

Script at `/mnt/swarm-gluster/swarm-storage/jdownloader/config/custom-init/05-decompress-openbox.sh`:

```sh
#!/bin/sh
# Decompress UPX-packed openbox to avoid SIGBUS on arm64
set -e

echo "decompressing openbox/obxprop..."

# Check if openbox is UPX-packed by looking at file size
# UPX-packed openbox is ~3.5MB, unpacked is ~8.3MB
OB_SIZE=$(stat -c %s /opt/base/bin/openbox 2>/dev/null || echo 0)
if [ "$OB_SIZE" -lt 5000000 ]; then
    # Install upx temporarily and decompress
    apk add --no-cache upx >/dev/null 2>&1 || true
    upx -d /opt/base/bin/openbox || true
    upx -d /opt/base/bin/obxprop 2>/dev/null || true
    apk del upx >/dev/null 2>&1 || true
    echo "done."
else
    echo "already decompressed, skipping."
fi
```

**Pitfall**: Do NOT use `file` command to detect UPX — it may not be installed
in Alpine. Use `stat -c %s` to check binary size instead. UPX-packed openbox
is ~3.5MB, unpacked is ~8.3MB.

### 2. Mount the script into the container

Swarm compose does NOT support `devices:` directive (see device access section
in main SKILL.md), but bind mounts work fine. Add to compose:

```yaml
volumes:
  - type: bind
    source: /mnt/swarm-gluster/swarm-storage/jdownloader/config/custom-init/05-decompress-openbox.sh
    target: /etc/cont-init.d/05-decompress-openbox.sh
    read_only: true
```

If the service is already running, use `docker service update --mount-add`:

```bash
docker service update jdownloader_jdownloader \
  --mount-add type=bind,source=/mnt/swarm-gluster/swarm-storage/jdownloader/config/custom-init/05-decompress-openbox.sh,target=/etc/cont-init.d/05-decompress-openbox.sh,readonly=true
```

### 3. Fix restart policy

Change from `on-failure` with limited attempts to `any` with unlimited:

```yaml
deploy:
  restart_policy:
    condition: any
    delay: 5s
    max_attempts: 0    # 0 = unlimited retries
    window: 10s
```

This ensures that even if openbox occasionally fails (memory pressure, etc.),
Docker will keep retrying until it succeeds.

## Verification

After redeploying (`docker stack deploy -c docker-compose.yml jdownloader` or
`docker service update --force`):

```bash
# Check service is Running
docker service ls | grep jdown
# Should show: 1/1

# Check decompression ran
docker logs <CID> 2>&1 | grep -E '05-decomp|decompress'
# Should show:
# [cont-init   ] 05-decompress-openbox.sh: executing...
# [cont-init   ] 05-decompress-openbox.sh: decompressing openbox/obxprop...
# [cont-init   ] 05-decompress-openbox.sh: Unpacked 1 file.
# [cont-init   ] 05-decompress-openbox.sh: terminated successfully.

# Check openbox size (should be ~8.3MB, not ~3.5MB)
docker exec <CID> ls -la /opt/base/bin/openbox

# HTTP test
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' http://<node-ip>:5800/
# Should show: HTTP 200
```

## Affected Images

Any jlesage/* image using docker-baseimage-gui with UPX compression on ARM64:
- jlesage/jdownloader-2
- jlesage/firefox
- jlesage/transmission
- jlesage/qbittorrent
- jlesage/rdesktop
- (any image with GUI/openbox component)

The same fix applies: mount a decompression script in /etc/cont-init.d/ that
runs before 10-openbox.sh.

## JDownloader App Restart Loop (Corrupted Installation)

After fixing the UPX SIGBUS issue, the container stays Running (1/1) but
JDownloader itself enters an internal restart loop. The supervisor shows:

```
[supervisor  ] starting service 'app'...
[supervisor  ] service 'app' exited (with status 0).
[supervisor  ] restarting service 'app'.
[supervisor  ] starting service 'app'...
[supervisor  ] service 'app' exited (with status 0).
```

This repeats indefinitely. `KEEP_APP_RUNNING=1` keeps the container alive, but
JDownloader never stabilizes.

### Diagnosis

Check `/config/logs/output.log` inside the container:

```bash
docker exec <CID> tail -80 /config/logs/output.log
```

Key error patterns:

1. **HTTP 400/404 from update server**: JDownloader tries to self-update on
   startup. If the installed revision is too old (e.g., rev 19073 from 2021),
   the update server (`update.jdownloader.org`) returns 400 or 404. JD treats
   this as a fatal error and exits.

2. **Modal exception dialog**: In GUI mode (non-headless), JD shows a modal
   `ExceptionDialog` ("An unexpected error occurred during JDownloader
   Startup"). Nobody can close it (no user interacting with VNC), so the
   supervisor's readiness timeout fires and it kills + restarts the app.

3. **Accumulated Java args**: The startapp.sh script appends JVM args to
   `/tmp/.jd_args` with `>>` on every restart without clearing. After several
   loops, `ps aux` shows java with args duplicated 5+ times. This is a symptom,
   not a cause — it resolves once the app stops looping.

### Fix: Trigger clean re-installation via .fix_jd_install

jlesage's init script `55-jdownloader2.sh` has a built-in repair mechanism. If
a file `/config/.fix_jd_install` exists, it:

1. Removes `Core.Jar`, `JDownloader.jar`, `tmp/`, `update/` from /config
2. If the file content is `download`, downloads a fresh `JDownloader.jar` from
   `https://installer.jdownloader.org/JDownloader.jar`
3. Deletes the `.fix_jd_install` marker

```bash
# On the host, in the config bind mount:
echo download > /mnt/swarm-gluster/swarm-storage/jdownloader/config/.fix_jd_install

# Also clean stale lock files and core dumps:
rm -f /mnt/swarm-gluster/swarm-storage/jdownloader/config/JD2.lock
rm -f /mnt/swarm-gluster/swarm-storage/jdownloader/config/JDownloader.pid
rm -f /mnt/swarm-gluster/swarm-storage/jdownloader/config/core.*

# Force restart to trigger the fix:
docker service update jdownloader_jdownloader --force
```

After restart, verify the fix ran:

```bash
docker logs <CID> 2>&1 | grep -E 'fix|download|removing|installation'
# Should show:
# [cont-init   ] 55-jdownloader2.sh: fixing JDownloader installation...
# [cont-init   ] 55-jdownloader2.sh: removing /config/JDownloader.jar...
# [cont-init   ] 55-jdownloader2.sh: downloading JDownloader installer...
# [cont-init   ] 55-jdownloader2.sh: installation fix done.
```

### Pitfall: JDOWNLOADER_HEADLESS=1 removes web UI

Setting `JDOWNLOADER_HEADLESS=1` prevents the modal dialog crash and stops the
restart loop, but it also disables all GUI services (xvnc, openbox, nginx).
The web UI on port 5800 stops listening. Use headless only if you manage JD
exclusively via MyJDownloader remote API. For normal operation, keep GUI mode
and fix the root cause (corrupted installation) instead.

### Pitfall: Stale lock files prevent startup

`JD2.lock` and `JDownloader.pid` may persist across container restarts on the
bind mount. JDownloader may refuse to start if it detects a stale lock. Always
remove them before triggering a re-install.

## Key Details

- Host: 192.168.0.105 (raspberrypi5-2-manager node)
- Image: jlesage/jdownloader-2:latest
- Config volume: /mnt/swarm-gluster/swarm-storage/jdownloader/config
- Compose file: /mnt/raid-ssd-pi-manager/docker-cfg/jdownloader/docker-compose.yml
- Web UI: port 5800
- Downloads: /mnt/Espacio-Servidor/swarm-storage/jdownloader/descargas