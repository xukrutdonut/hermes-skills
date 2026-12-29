# OCuLink eGPU PERST# Hardware Reset

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


When a Polaris eGPU connected via OCuLink/M.2 enters config-space-0xFF
hung state, a PSU 24-pin power cycle is NOT sufficient to recover it.
The OCuLink cable carries 3.3Vaux from the motherboard and maintains
the PCIe reference clock, so the GPU's PCIe endpoint logic retains its
hung state across the power cycle. PERST# (PCIe Reset, active low) is
the only signal that resets the endpoint controller.

All software PCI resets fail when config space is 0xFF:
- `echo 1 > .../remove` — hangs (timeout)
- `echo 1 > /sys/bus/pci/rescan` — hangs (timeout)
- `echo "0000:01:00.0" > /sys/bus/pci/drivers/amdgpu/bind` — hangs
- `echo 1 > .../reset_subordinate` — I/O error
- `setpci -s 00:06.0 3E.w=0040` (secondary bus reset) — no effect
- `setpci -s 00:06.0 50.w=2040` (link retrain) — no effect

Hardware solution: install a momentary switch on the PERST# wire
(OCuLink pin A1). Recovery: press 2s (PERST# low), release, wait 5s,
then `echo 1 > /sys/bus/pci/devices/0000:00:06.0/rescan` + bind amdgpu.
For automatic recovery, a GPIO-controlled relay on PERST# lets the
watchdog trigger reset without human intervention.

See `references/polaris-model-size-limit-oculink-perst-reset.md` for
the full PERST# pinout, three hardware options (momentary switch,
switch+24-pin, GPIO relay), and the recovery script procedure.

