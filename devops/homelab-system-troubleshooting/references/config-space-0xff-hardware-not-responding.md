# Config Space 0xff — Hardware Not Responding

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


A GPU may appear in `lspci` but have its entire PCI config space read as
`0xff`. This means the device is enumerated on the bus but does not respond
to PCIe reads at all — the hardware is in an inconsistent state that a
PCI-level rescan cannot fix.

```bash
# Quick check — if the first line is all ff, the GPU is not responding
sudo hexdump -C /sys/bus/pci/devices/0000:2e:00.0/config | head -1
# ff ff ff ff ff ff ff ff  = dead, not just driver-missing
```

This is distinct from the VRAM 0xffffffff warm-boot bug: VRAM 0xff means the
GPU responds to PCIe but its VRAM read failed; config-space 0xff means the
GPU does not respond to PCIe at all. The latter requires a **cold boot**
(full power off + on); no amount of remove/rescan/bind will fix it.

When config space is 0xff, **remove the device from the bus** to stop amdgpu
from attempting probe (which causes -110 timeouts and potential lockups) —
but only while NO driver is bound (see the panic warning two sections below):

```bash
echo 1 > /sys/bus/pci/devices/0000:2e:00.0/remove
# Also remove companion devices (audio function, etc.)
echo 1 > /sys/bus/pci/devices/0000:2e:00.1/remove 2>/dev/null || true
```

