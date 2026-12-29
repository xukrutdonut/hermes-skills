# VirtualBox Headless VM with Guacamole RDP Access

Session: 2026-09-19 — deploying Windows 11 VM on khazad-dum (.100)
with RDP access via Guacamole running on rpi3b-4 (.104).

## Architecture

```
khazad-dum (.100, Ubuntu 26.04, VirtualBox 7.2.6)
  └─ Windows11 VM (headless, VRDE port 3390, bridged enp172s0)
       ↑ RDP
rpi3b-4 (.104, Docker Swarm)
  └─ security-stack-rpi3b_guacamole (guacd + web UI on :8083)
       └─ PostgreSQL connection "Windows11" → 192.168.0.100:3390
```

User accesses Guacamole web UI → Guacamole connects via RDP to the
VM's VRDE port on khazad-dum. No Guacamole agent needed on the VM
host — VRDP is built into VirtualBox.

## VRDE vs Extension Pack

VirtualBox 7.x has **built-in VRDP support** — the `--vrde on` flag
works WITHOUT the Oracle VM VirtualBox Extension Pack. The VRDE
server listens on the specified port and speaks RDP protocol
directly. This is sufficient for Guacamole's RDP connection type.

The Extension Pack is only needed for USB 2.0/3.0 passthrough, disk
encryption, PXE boot, and webcam passthrough — NOT for VRDP.

## VM Restoration from NAS Backup

The VM was restored from a backup on the NAS rather than creating a
new VM from ISO:

```bash
# Source on NAS
/mnt/pi-nas/raid-hdd/backup_storage1tb/virtualbox/VirtualBox-VMs/Windows11/
  ├── Windows11.vbox    (~1KB config)
  └── Windows11.vdi     (~47GB disk image)

# Copy to local storage (47.6GB, takes ~20 min over LAN)
mkdir -p /home/arkantu/VirtualBox-VMs/Windows11/
cp -a /mnt/pi-nas/.../VirtualBox-VMs/Windows11/* /home/arkantu/VirtualBox-VMs/Windows11/
```

**Pitfall**: Old VMs registered in VirtualBox may reference missing
files. `VBoxManage showvminfo` can hang on inaccessible VMs. Unregister
stale VMs first: `VBoxManage unregistervm <name>` (or `--delete` to
remove settings files).

## Registering and Configuring the VM

```bash
# Register the restored VM
VBoxManage registervm /home/arkantu/VirtualBox-VMs/Windows11/Windows11.vbox

# Get the UUID (needed for start/modify commands)
VBoxManage showvminfo "Windows11" --machinereadable | grep UUID
# UUID: {5d8f435f-5a99-4681-82fd-d90e71463e80}

# Configure resources
VBoxManage modifyvm "Windows11" --memory 24576 --cpus 8

# Enable VRDE (built-in RDP server), auth null = no VRDE password
VBoxManage modifyvm "Windows11" --vrde on --vrdeport 3390 --vrdeauthtype null

# Bridged networking on the physical NIC
VBoxManage modifyvm "Windows11" --nic1 bridged --bridgeadapter1 enp172s0
```

**Pitfall**: `VBoxManage modifyvm --vrdeport` sets a single port or a
range (e.g. `3390-3400`). Use a single port for one VM.

**Pitfall**: `--vrdeauthtype null` means anyone who can reach port
3390 gets RDP access with no password. This is acceptable on a LAN
behind Guacamole (which has its own auth), but should NOT be exposed
to the internet.

## Starting Headless

```bash
# Start without GUI (headless — the only option on a server)
VBoxManage startvm "Windows11" --type headless

# Verify it's running
VBoxManage list runningvms
# "Windows11" {5d8f435f-...}

# Verify VRDE port is listening
ss -tlnp | grep 3390
# LISTEN 0:3390 *:*  (VRDE server)
```

**Pitfall**: `VBoxManage startvm` can take 10-15s to return on first
boot. If it times out, the VM may still be starting — check with
`VBoxManage list runningvms` after waiting.

## Registering RDP Connection in Guacamole

Guacamole stores RDP connections in the same PostgreSQL schema as
SSH connections (see `guacamole-postgresql-connection-params.md` for
SQL details). The difference is the `protocol` value:

```bash
# Get guacamole container ID
CID=$(ssh arkantu@192.168.0.104 "docker ps --filter name=guacamole --format '{{.ID}}' | head -1")

# Insert RDP connection (protocol = 'rdp')
ssh arkantu@192.168.0.104 "docker exec \$CID psql -U guacamole -d guacamole_db -c \"
  INSERT INTO guacamole_connection (connection_name, protocol)
  VALUES ('Windows11', 'rdp');\""

# Get the connection_id
CONN_ID=$(ssh arkantu@192.168.0.104 "docker exec \$CID psql -U guacamole -d guacamole_db -t -c \"
  SELECT connection_id FROM guacamole_connection WHERE connection_name = 'Windows11';\"")

# Insert connection parameters
ssh arkantu@192.168.0.104 "docker exec \$CID psql -U guacamole -d guacamole_db -c \"
  INSERT INTO guacamole_connection_parameter (connection_id, parameter_name, parameter_value) VALUES
  (\$CONN_ID, 'hostname', '192.168.0.100'),
  (\$CONN_ID, 'port', '3390'),
  (\$CONN_ID, 'width', '1920'),
  (\$CONN_ID, 'height', '1080'),
  (\$CONN_ID, 'color-depth', '32'),
  (\$CONN_ID, 'resize-method', 'display-update'),
  (\$CONN_ID, 'enable-wallpaper', 'true'),
  (\$CONN_ID, 'enable-theming', 'true'),
  (\$CONN_ID, 'ignore-cert', 'true');\""
```

**Key parameters for RDP**:
- `hostname` / `port` — target VM host IP and VRDE port
- `width` / `height` — display resolution (1920x1080 default)
- `color-depth` — 32 for full color
- `resize-method` — `display-update` lets Guacamole resize the RDP
  display dynamically (requires RDP 8.1+ on the guest)
- `ignore-cert` — `true` for VRDE (self-signed, no cert validation)
- `enable-wallpaper` / `enable-theming` — visual quality toggles

## Verifying RDP Connectivity from Guacamole Container

```bash
# Test TCP reachability from the guacd container to the VM
ssh arkantu@192.168.0.104 "CID=\$(docker ps --filter name=guacamole --format '{{.ID}}' | head -1)
docker exec \$CID timeout 5 bash -c 'echo | nc -w3 192.168.0.100 3390' 2>&1"
# Should return empty (connection succeeded) — RDP doesn't send a
# banner like SSH does
```

For RDP, a successful `nc` connection returns empty (no banner). A
failed connection returns nothing + timeout. If `nc` is not in the
container, use Python: `docker exec \$CID python3 -c "import
socket; s=socket.socket(); s.settimeout(3); s.connect(('192.168.0.100',3390)); print('OK'); s.close()"`.

**Pitfall — VM found "aborted"**: The VM may crash or be killed
during host load (state "aborted" in `VBoxManage showvminfo`).
Guacamole RDP connections fail because VRDE is not listening. Fix:
restart the VM with `VBoxManage startvm Windows11 --type headless`
and verify port 3390 is LISTEN. Consider the systemd auto-restart
service below to handle this automatically.

## VM Lifecycle Commands

```bash
# Start headless
VBoxManage startvm "Windows11" --type headless

# Graceful shutdown (sends ACPI power button to guest)
VBoxManage controlvm "Windows11" acpipowerbutton

# Force poweroff (like pulling the plug)
VBoxManage controlvm "Windows11" poweroff

# Pause/resume
VBoxManage controlvm "Windows11" savestate    # save state + stop
VBoxManage startvm "Windows11" --type headless  # resumes from saved state

# Check state
VBoxManage showvminfo "Windows11" --machinereadable | grep -E 'VMState|VRDE'
# VMState="running"
# VRDE=on
# vrdeport=3390
```

## Autostart on Boot with Auto-Restart

Create a systemd service that starts the VM on boot AND restarts it
after crashes (the VM was found "aborted" — crashed or killed during
host load). Use `Type=simple` with `Restart=on-failure` rather than
`Type=oneshot`:

```ini
# /etc/systemd/system/vbox-windows11.service
[Unit]
Description=VirtualBox Windows11 VM (headless)
After=network.target docker.service
Wants=network.target

[Service]
Type=simple
User=arkantu
ExecStart=/usr/bin/VBoxManage startvm Windows11 --type headless
ExecStop=/usr/bin/VBoxManage controlvm Windows11 acpipowerbutton
TimeoutStopSec=60
Restart=on-failure
RestartSec=10
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable vbox-windows11.service
```

**Pitfall — masked unit file + empty tee**: If a previous `systemctl
mask` left a symlink to `/dev/null` at
`/etc/systemd/system/vbox-windows11.service`, `systemctl unmask`
removes the symlink but `sudo tee` may then write a 0-byte file (the
pipe content is lost during the unmask/remount cycle). The unit shows
as "masked" even though `ls -la` shows a regular file of size 0. Fix:
write the file content with a heredoc inside `sudo bash -c`, NOT via
`tee` from a pipe:

```bash
# WRONG — produces 0-byte file after unmask:
cat /tmp/service | sudo tee /etc/systemd/system/vbox-windows11.service
# RIGHT — write directly in a root shell:
sudo bash -c 'cat > /etc/systemd/system/vbox-windows11.service << HEREDOC
[Unit]
...
HEREDOC'
sudo systemctl daemon-reload
sudo systemctl enable vbox-windows11.service
```

## Optimizing RDP Performance for Guacamole

When the VM is accessed via Guacamole RDP over a LAN, two layers of
optimization dramatically reduce latency: VirtualBox VRDE settings
(host-side) and Guacamole connection parameters (client-side). Both
require the VM to be powered off for VirtualBox changes.

### Layer 1: VirtualBox VRDE Optimization

All `VBoxManage modifyvm` changes require the VM to be powered off.
If `acpipowerbutton` doesn't shut down within ~30s, use `poweroff`
(force):

```bash
VBoxManage controlvm Windows11 acpipowerbutton
# Wait up to 30s, then if still running:
VBoxManage controlvm Windows11 poweroff
```

Apply optimizations:

```bash
# VRDE video channel — better frame compression (quality 0-100)
VBoxManage modifyvm Windows11 --vrde-video-channel on --vrde-video-channel-quality 90

# CPU profile host — passthrough, less virtualization overhead
VBoxManage modifyvm Windows11 --cpu-profile host

# VM process priority high — more CPU time for the VM process
VBoxManage modifyvm Windows11 --vm-process-priority high

# Guest memory balloon — reclaim unused guest RAM for the host
# (e.g. balloon 16GB on a 24GB VM leaves 8GB guaranteed)
VBoxManage modifyvm Windows11 --guest-memory-balloon 16384

# Audio OFF — audio over VRDE consumes CPU and adds latency to
# the visual stream. Disable if audio isn't needed.
VBoxManage modifyvm Windows11 --audio-driver none --audio-enabled off --audio-out off --audio-in off

# Clipboard + drag&drop bidirectional (quality of life)
VBoxManage modifyvm Windows11 --clipboard-mode bidirectional
VBoxManage modifyvm Windows11 --drag-and-drop bidirectional

# VRAM to max (256MB for VBoxSVGA)
VBoxManage modifyvm Windows11 --vram 256
```

**Key flags that require VM poweroff**: `--vrde-video-channel`,
`--cpu-profile`, `--vm-process-priority`, `--guest-memory-balloon`,
`--audio-*`, `--vram`. Attempting these while the VM is running gives
`VBOX_E_INVALID_OBJECT_STATE (0x80bb0007)` — "machine is already
locked for a session."

### Layer 2: Guacamole RDP Connection Parameters

Tune the PostgreSQL connection parameters to reduce bandwidth and
prioritize speed over visual fidelity. This is done via SQL on the
Guacamole container's embedded PostgreSQL:

```bash
# Get the guacamole container ID (it has embedded postgres)
CID=$(ssh arkantu@192.168.0.104 \
  "echo 'akelarre' | sudo -S docker ps -q --filter name=guacamole")

# Apply optimizations via psql inside the container
ssh arkantu@192.168.0.104 "echo 'akelarre' | sudo -S docker exec \$CID \
  psql -U guacamole -d guacamole_db -c \"
  -- Remove heavy visual effects
  DELETE FROM guacamole_connection_parameter WHERE connection_id =
    (SELECT connection_id FROM guacamole_connection
     WHERE connection_name = 'Windows11')
    AND parameter_name IN ('enable-wallpaper', 'enable-theming',
    'enable-menu-animations', 'enable-full-window-drag');

  -- Reduce color depth (32 -> 16 = half the bandwidth)
  UPDATE guacamole_connection_parameter SET parameter_value = '16'
    WHERE connection_id = (SELECT connection_id FROM guacamole_connection
    WHERE connection_name = 'Windows11') AND parameter_name = 'color-depth';

  -- Enable caches (reduce retransmission)
  INSERT INTO guacamole_connection_parameter (connection_id, parameter_name, parameter_value) VALUES
    ((SELECT connection_id FROM guacamole_connection WHERE connection_name = 'Windows11'),
     'enable-bitmap-cache', 'true'),
    ((SELECT connection_id FROM guacamole_connection WHERE connection_name = 'Windows11'),
     'enable-glyph-cache', 'true'),
    ((SELECT connection_id FROM guacamole_connection WHERE connection_name = 'Windows11'),
     'enable-offscreen-cache', 'true');

  -- Disable extra visual effects
  INSERT INTO guacamole_connection_parameter (connection_id, parameter_name, parameter_value) VALUES
    ((SELECT connection_id FROM guacamole_connection WHERE connection_name = 'Windows11'),
     'enable-cursor-shadow', 'false'),
    ((SELECT connection_id FROM guacamole_connection WHERE connection_name = 'Windows11'),
     'enable-font-smoothing', 'false'),
    ((SELECT connection_id FROM guacamole_connection WHERE connection_name = 'Windows11'),
     'enable-desktop-composition', 'false');
\""
```

**Optimized parameter set for low-latency RDP**:

| Parameter | Value | Effect |
|---|---|---|
| `color-depth` | `16` | Half the pixel data per frame |
| `enable-wallpaper` | *(removed)* | No desktop wallpaper rendering |
| `enable-theming` | *(removed)* | No theme visual styles |
| `enable-menu-animations` | *(removed)* | No menu fade/slide |
| `enable-full-window-drag` | *(removed)* | No full-content window dragging |
| `enable-font-smoothing` | `false` | No ClearType/AA on text |
| `enable-desktop-composition` | `false` | No DWM composition |
| `enable-cursor-shadow` | `false` | No cursor drop shadow |
| `enable-bitmap-cache` | `true` | Cache bitmaps, reduce retransmit |
| `enable-glyph-cache` | `true` | Cache font glyphs |
| `enable-offscreen-cache` | `true` | Cache offscreen surfaces |
| `resize-method` | `display-update` | Dynamic resolution (keep) |
| `ignore-cert` | `true` | VRDE self-signed cert (keep) |

**Pitfall**: `guacamole_connection_parameter` uses `connection_id`
(not `client_id`). There is no `client_id` column — inserting with it
fails with a column error. Always use the subquery
`(SELECT connection_id FROM guacamole_connection WHERE ...)`.

After changing parameters, restart the guacamole service or have the
user reconnect — Guacamole reads connection parameters at session
start, not mid-session.