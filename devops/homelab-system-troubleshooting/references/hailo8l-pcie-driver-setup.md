# Hailo-8L PCIe Driver Installation & Conky Monitoring — Session Transcript

## Problem

A Hailo-8L M.2 AI accelerator (serial HLDDLBB241980, PCI 0000:01:00.0)
was installed in khazad-dum but had no driver, no `/dev/hailo0`, and
conky had no way to display its status or utilization. The AMD RX 480
GPU was simultaneously removed from khazad-dum and moved to rpi5-4-hailo
(.80) for Vulkan compute, requiring conky reconfiguration on both hosts.

## Hailo-8L Driver Stack Installation

The Hailo-8L requires three components: kernel driver (DKMS), firmware,
and the HailoRT userspace CLI (hailortcli).

### 1. Driver via DKMS

```bash
# Clone the drivers repo (hailo8 branch for Hailo-8L)
git clone https://github.com/hailo-ai/hailort-drivers.git
cd hailort-drivers
git checkout hailo8

# Build + install the PCIe driver via DKMS
sudo make -C linux/pcie install   # registers DKMS module
# OR manually:
sudo dkms add linux/pcie
sudo dkms install hailo_pci/4.23.0
sudo modprobe hailo_pci

# Verify
lsmod | grep hailo
ls /dev/hailo0   # should exist
```

### 2. Firmware

```bash
# Run the download script in the repo root
./download_firmware.sh
# Installs to /lib/firmware/hailo/hailo8_fw.bin
# Also installs board_cfg + fw_cfg

# Rebind to load firmware
sudo rmmod hailo_pci && sudo modprobe hailo_pci
dmesg | grep -i hailo  # should show "Hailo PCIe driver probed"
```

### 3. hailortcli (userspace)

```bash
# Install from .deb (amd64 for x86 hosts)
sudo dpkg -i hailort_4.23.0_amd64.deb

# Verify the device is detected
hailortcli scan
hailortcli fw-control identify
# Output includes: device name, serial, firmware version, architecture
```

### 4. udev rules

```bash
# The driver package installs 51-hailo-udev.rules (permissions 0666 on /dev/hailo0)
# If not automatic, copy from the repo:
sudo cp linux/pcie/51-hailo-udev.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

## Pitfall: Hailo-8L % Utilization Not Available via sysfs

Unlike GPUs (which expose utilization via `/sys/class/drm/.../gpu_busy_percent`
or similar), the Hailo-8L does **not** expose continuous utilization metrics
through sysfs or a simple file interface. The `% utilization` is only visible
when inference is actively running with `HAILO_MONITOR=1` (HailoRT API-level
monitoring). In idle, utilization reads as 0% — this is correct, not a bug.

Power state IS available via sysfs (`/sys/bus/pci/devices/.../power_state`),
showing D0 (active) or D3hot (power-saving when idle).

## Conky Monitoring Pattern: Cache Daemon for Slow CLI Tools

`hailortcli fw-control identify` takes ~1-2 seconds to run. Calling it from
conky's `execi` every few seconds would block conky. The solution is a
two-script cache pattern:

### Script 1: fetch_hailo_stats.sh (background daemon)

```bash
#!/bin/bash
# Runs as a background loop, caches Hailo stats to /tmp/hailo_stats.txt
# Static data (FW, serial, arch) fetched once; dynamic data every 10s.
CACHE="/tmp/hailo_stats.txt"

# Static data — fetch once
if [ ! -f "$CACHE" ]; then
    IDENTIFY=$(hailortcli fw-control identify 2>/dev/null | tr -d '\0')
    # Parse: FW version, serial, architecture, board, product
    # ...extract with grep/sed...
fi

# Dynamic loop
while true; do
    STATE=$(cat /sys/bus/pci/devices/0000:01:00.0/power_state 2>/dev/null || echo "N/A")
    UTIL=0  # No sysfs utilization; only visible with HAILO_MONITOR=1
    # Write key=value pairs to cache file
    cat > "$CACHE" << EOF
STATE:$STATE
UTIL:$UTIL
...
EOF
    sleep 10
done
```

### Script 2: get_hailo_val.sh (lightweight reader for conky)

```bash
#!/bin/bash
# Called by conky execi — reads from cache, instant
KEY=$1
grep "^${KEY}:" /tmp/hailo_stats.txt 2>/dev/null | cut -d: -f2
```

### Integration in start_all_conky.sh

```bash
# Start Hailo stats daemon (feeds get_hailo_val.sh cache)
pkill -f 'fetch_hailo_stats.sh' 2>/dev/null || true
nohup ~/.config/conky/fetch_hailo_stats.sh >/dev/null 2>&1 &
```

### Pitfall: write_file does not preserve +x permissions

Files created with `write_file` get default permissions (0644), not +x.
Always `chmod +x` after creating scripts intended to be executed:

```bash
chmod +x ~/.config/conky/fetch_hailo_stats.sh ~/.config/conky/get_hailo_val.sh
```

### Pitfall: hailortcli output contains null bytes

`hailortcli fw-control identify` output may contain null bytes (`\0`)
that break shell parsing. Strip them with `tr -d '\0'` when capturing
output in scripts.

## Conky Config Section (conky_khazaddum.conf)

```
${color4}── HAILO-8L ─ AI Accelerator ────────────────────${color}
${color1}Estado: ${color2}${execi 3 ~/.config/conky/get_hailo_val.sh STATE}${color}
${color1}Power:  ${color5}${execi 3 ~/.config/conky/get_hailo_val.sh POWER}${color}
${color1}Slot:   ${color2}${execi 3 ~/.config/conky/get_hailo_val.sh SLOT}${color}
${color1}FW:     ${color2}${execi 3 ~/.config/conky/get_hailo_val.sh FW}${color}
${color1}Serial: ${color2}${execi 3 ~/.config/conky/get_hailo_val.sh SERIAL}${color}
${color1}Util:   ${color5}${execibar 3 ~/.config/conky/get_hailo_val.sh UTIL}${color}
```

## Outcome

- Hailo-8L driver v4.23.0 installed via DKMS, `/dev/hailo0` active
- hailortcli detects Hailo-8L, serial HLDDLBB241980, arch HAILO8L
- Conky on khazad-dum shows Hailo status, power state, FW, serial, util bar
- Conky on rpi5-4-hailo (.80) shows RX480 GPU monitoring (via rpi_graph_wrapper.sh)
- 7 conky instances + Hailo daemon running cleanly
- Utilization bar shows 0% in idle (correct — Hailo doesn't expose sysfs utilization)