# Diagnostic Procedure

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


### 0. Reach the real host first

The WebUI terminal sandbox runs as `hermeswebui` and mounts only the workspace
and `~/.hermes` — it does NOT see `~/produccion`, `docker`, `sudo`, or
`nvidia-smi`. If diagnostics need any of those (systemd units, GPU, production
configs), SSH into the box itself with the pexpect password helper
`scripts/ssh_host.py` (password `akelarre`; sshpass is broken on this host).
Run remote privileged commands as
`echo 'akelarre' | sudo -S -k <cmd>` — sudo does NOT cache across separate SSH
sessions, so always inject the password over stdin, never assume a cached
credential. Verify a suspected environment flip before debugging: if `sudo`
and `/home/<user>/produccion` vanish between calls while `hostname` stays the
same, you dropped out of the host into the sandbox, not lost a mount.

### 1. Gather boot-time kernel errors

```bash
# Errors from current boot
journalctl -b --priority=err --no-pager -n 50

# Kernel messages (dmesg equivalent)
journalctl -b --no-pager -k | grep -iE 'amdgpu|drm|gpu|hang|freeze|timeout|lockup|reset'

# Hard LOCKUP / soft lockup / hung task detections
journalctl -b --no-pager -k | grep -i 'lockup\|hung\|stall\|freeze'

# OOM killer activity
journalctl -b --no-pager -g -i 'oom|out of memory|killed process'
```

### 2. Identify the failing hardware

```bash
# List all GPUs
lspci -nn | grep -iE 'vga|display|gpu'

# Check which driver is bound to each GPU
for dev in /sys/class/drm/card*/device/driver; do
    echo "$(basename $(dirname $dev)): $(basename $(readlink $dev))"
done

# Check render nodes (if no renderD129, the second GPU didn't init)
ls /dev/dri/by-path/

# Check if a GPU disappeared from the bus
lspci -s <pci-address>  # e.g. lspci -s 2e:00.0

# Check config space — if all 0xff, GPU is not responding to PCIe at all
sudo hexdump -C /sys/bus/pci/devices/0000:2e:00.0/config | head -1
```

### 3. Trace the root cause

Common patterns:

- **amdgpu error -110** (timeout): GPU failed to initialize within the
  kernel's timeout. Often caused by warm-boot leaving the GPU in an
  inconsistent state. Check VRAM size: `journalctl -b -k | grep 'VRAM'`.
  A reported size of `0xffffffff` (65535M) means the GPU's VRAM read failed.

- **Hard LOCKUP during boot**: Look for `watchdog: CPU#N: Watchdog detected
  hard LOCKUP`. Trace the call chain to find what held the CPU. Common cause:
  a full PCI bus rescan blocking all CPUs for seconds.

- **KFD "no gpu node"**: The amdkfd component couldn't create a KFD process
  because the GPU didn't fully initialize. These errors are symptoms, not
  the cause — fix the underlying amdgpu init failure.

- **Config space all 0xff**: The GPU appears in lspci but does not respond
  to PCIe reads. This is worse than VRAM 0xffffffff — the device is
  enumerated but electrically non-functional. Requires cold boot (see below).

- **Runtime GPU crash (device lost from bus)**: The GPU was working and
  then died mid-operation. dmesg shows `amdgpu: device lost from bus!`
  followed by `GPU Recovery Failed: -19` (-ENODEV). The GPU still appears
  in lspci and the driver is still bound, but it is functionally dead.
  The inference process (e.g. llama-server) enters state **D**
  (uninterruptible sleep) blocked on GPU I/O that will never complete.
  The Docker container cannot be stopped (`docker stop` hangs because the
  D-state process cannot be killed, not even with SIGKILL). Load average
  spikes. **Only a host reboot resolves this** — no hot recovery is
  possible. See `references/amdgpu-runtime-crash-dstate.md` for the full
  diagnostic chain, the LM Studio lmlink topology, and the model-name
  routing pitfall that prevents automatic OpenVINO fallback.

- **GPU keeps "processing" / burning heat with no way to stop it** (a
  *runaway*, distinct from a dead device): the orchestration systemd unit
  carries a broken `ExecStop`, so `systemctl stop` does nothing and an
  orphaned inference keeps the GPU at full TXV while the host appears hung.
  Systemd **silently ignores an `ExecStop` whose shell line contains
  `\$( ... )` / `\$var` escapes** — it warns once as *"Ignoring unknown
  escape sequences"* and drops the line, so stop never runs. Never write
  `$(...)`/`$var` inside an `ExecStop=/bin/sh -c '...'`; put the kill in a
  standalone script (or call the service's own `stop` mode) referenced by
  absolute path, e.g. `ExecStop=/path/router.sh stop`. Always check
  `systemd-analyze verify <unit>` after editing — it surfaces this. Related
  clue in the same incident: `nvidia-smi` failing while the GPU is simply
  *powered off* is expected, not a driver fault (V100 off `lspci` shows no
  `10de`), so never diagnose "GPU disappeared from bus" before confirming
  the card is powered.

- **Watchdog timing discriminates the hang class**: if a hardware watchdog
  (e.g. iTCO via `RuntimeWatchdogSec`, verify with `wdctl`) was armed and a
  multi-hour hang did NOT trip it, the **kernel was alive the whole time**
  (PID 1 kept feeding it) — so it was a userspace/GPU runaway, not a hard
  kernel lockup, even though the box looked dead. A hard lockup with IRQs off
  reboots within the watchdog window; one that stays hung for 3 h over a
  60 s watchdog means the fault lives in the inference/user stack, and the
  fix is to abort the orphaned GPU work, not to chase a kernel panic. Check
  `journalctl --list-boots` for a gap with no clean shutdown, and CPU thermal
  throttle lines (`Core temperature is above threshold`) as corroboration
  that the runaway was generating heat. Context: an inference server whose
  generation has no wall-clock bound but only a client-disconnect abort will,
  once the client disappears, keep the GPU full TXV indefinitely — see
  `references/inference-runaway-prevention.md`.

### 4. Verify the fix does NOT cause new problems

Before applying any fix:
- Run `docker ps` and check if any container uses the affected device.
- Check `lsof /dev/dri/* /dev/kfd` for active GPU users.
- If a container depends on the GPU, the fix must preserve GPU access,
  not disable it.

