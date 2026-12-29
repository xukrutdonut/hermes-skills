# Hot-Plug GPU Recovery with udev

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


When the user wants GPU connection to be handled automatically (hot-plug),
create a udev rule that fires the recovery script when the kernel detects
the GPU on the PCI bus. This complements the boot-time systemd service.

### udev rule

```
# /etc/udev/rules.d/99-gpu-amd-hotplug.rules
ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x1002", ATTR{device}=="0x67df", RUN+="/usr/local/sbin/gpu-recovery.sh"
```

```bash
sudo udevadm control --reload-rules
sudo udevadm trigger
```

### Unified boot + hot-plug script

Use a **single script** (`/usr/local/sbin/gpu-recovery.sh`) for both the
systemd boot service and the udev hot-plug rule. The script should:

1. Exit immediately if the GPU is not in `lspci` (disconnected).
2. Exit if amdgpu is already bound (GPU is healthy).
3. Check config space — if all 0xff, remove from bus and exit (needs cold boot).
4. Remove + directed bridge rescan with `timeout` on every PCI operation.
5. If amdgpu binds successfully, **restart the dependent container**:

```bash
restart_container() {
    if docker inspect "$CONTAINER" >/dev/null 2>&1; then
        docker restart "$CONTAINER" 2>/dev/null
    fi
}
```

### Pitfall: udev rule escaping

When writing udev rules via `sudo bash -c 'cat > file << "RULE" ... RULE'`,
backslash continuation lines get double-escaped. Write the rule to a temp
file with `write_file` and `sudo cp` it into place instead.

### Pitfall: reset_subordinate can also hang

`echo 1 > /sys/bus/pci/devices/<bridge>/reset_subordinate` resets all devices
under a bridge. On a GPU in a bad state, this can also hang for 15+ seconds.
Always wrap PCI operations in `timeout 10 bash -c '...'` to avoid blocking
the session.

