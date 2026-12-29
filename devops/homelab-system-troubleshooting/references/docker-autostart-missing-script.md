# Docker Compose Stacks Not Starting at Boot (Missing Autostart Script)

## Session: 2026-09-30 — ia-services-stack not active after reboot

### Symptom

User reports "el stack ia-services no esta activo" after a reboot.
`docker ps` shows no containers from the ia-services-stack project.
Other compose stacks (reev, medical-translator) are running because
they were started manually earlier and have `restart: unless-stopped`.

### Root Cause

`docker-autostart.service` (systemd, enabled) is supposed to run
`/home/arkantu/workspace/scripts/autostart-services.sh` at boot to
start all compose stacks. The script file was missing (and the
`scripts/` directory didn't exist), causing:

```
docker-autostart.service: Unable to locate executable
  '/home/arkantu/workspace/scripts/autostart-services.sh': No such file or directory
docker-autostart.service: Failed at step EXEC spawning ...: No such file or directory
Main process exited, code=exited, status=203/EXEC
```

Status 203/EXEC = systemd couldn't find or execute the script.
The service was in `failed` state and no stacks were started at boot.

### Diagnosis Steps

1. Check if any ia-services containers are running:
   ```bash
   docker ps -a | grep -iE 'open-webui|ia-gpu|open-terminal|fetch-mcp'
   docker compose ls -a
   ```

2. Check the autostart service:
   ```bash
   systemctl status docker-autostart.service
   ```
   Look for `status=203/EXEC` or "Unable to locate executable".

3. Verify the script path exists:
   ```bash
   ls -la /home/arkantu/workspace/scripts/autostart-services.sh
   ```

4. Check the service unit for the ExecStart path:
   ```bash
   cat /etc/systemd/system/docker-autostart.service
   ```

### Fix

1. Create the scripts directory and the autostart script:
   ```bash
   mkdir -p /home/arkantu/workspace/scripts
   # See scripts/autostart-services.sh in this skill for the template
   ```

2. Ensure the script is executable:
   ```bash
   chmod +x /home/arkantu/workspace/scripts/autostart-services.sh
   ```

3. Update the systemd service with a restart policy:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl reset-failed docker-autostart.service
   sudo systemctl start docker-autostart.service
   ```

4. Verify all stacks came up:
   ```bash
   docker ps --format 'table {{.Names}}\t{{.Status}}'
   curl -sf http://localhost:8006/v1/models | head  # Intel OpenVINO
   curl -sf http://localhost:1235/v1/models | head  # AMD RX480
   ```

### Key Lessons

- `restart: unless-stopped` in docker-compose.yml only works if the
  container already exists and was stopped (not removed). It does NOT
  create containers from scratch at boot. A boot-time script or
  systemd service is needed to run `docker compose up -d` for each
  stack.

- Status 203/EXEC in systemd means the executable couldn't be found
  or executed. Always check if the script file exists, is executable,
  and has a valid shebang (`#!/bin/bash`).

- The `docker-autostart.service` is a `Type=oneshot` with
  `RemainAfterExit=yes`. It runs once at boot, starts all stacks
  sequentially, and stays in `active` state. If a stack takes long
  (e.g., immich downloading images), the service stays in
  `activating` until all stacks are processed.

- The service file at `/etc/systemd/system/docker-autostart.service`
  may differ from a copy in `/home/arkantu/produccion/`. Always
  check which one systemd has loaded (`systemctl status` shows the
  loaded path).

### Stacks Managed by autostart-services.sh

On Khazad-dum (as of 2026-09-30):
- ia-services-stack (open-webui, ia-gpu-intel-openvino, ia-gpu-amd-rx480,
  open-terminal, fetch-mcp, nano-fs-tools-mcp, zotero-mcp, moodle-ia-mcp)
- reev (genomic stack, 15 containers)
- medical-translator
- zotero-rag-local
- immich-stack
- homeassistant

The openvino-embedding.service (systemd, not Docker) is a separate
service that starts independently at boot.