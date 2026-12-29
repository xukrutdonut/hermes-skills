# NVIDIA Datacenter GPU on a Riser: Intermittent Link-Fail Freeze

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


A V100/A100 on a x4/x8 riser that intermittently loses its link: `lspci` still
shows it while the driver cannot reach it. Two variants — dead all boot (`NVRM:
No NVIDIA GPU found` repeated; works in other boots) and dropping **while
running** (`Xid ...: 79, GPU has fallen off the bus` + Xid 154, then
`nvidia-smi: No devices were found`), which can wedge the box minutes later at
idle and is often the only precursor a silent halt gets. Rule out thermal (idle
30-40C), RAM (0 EDAC) and disk (no I/O errors) first; the amplifier is
`nvidia-cdi-refresh.service` retrying the probe ~1/s; `pci=noaer` mutes the AER
evidence. Fix is physical re-seat. Both variants and the mitigation:
`references/nvidia-gpu-riser-link-freeze.md`.

Pitfall — a freeze the user "forces a restart" from often ends in a CLEAN
systemd shutdown (`Reached target reboot.target`, `Journal stopped`, pstore
empty). That is the ACPI power-button path, NOT a kernel panic: don't chase a
panic post-mortem — correlate what thrashed the kernel (the GPU probe/CDI
loop) instead of the journal stop itself.

