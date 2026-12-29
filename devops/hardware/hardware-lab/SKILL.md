---
name: hardware-lab
description: Gateway de las skills de hardware y escritorio (BIOS, kernel, GPU, ventiladores, paneles). Usa cuando una tarea de hardware no encaje en homelab-system-troubleshooting.
---

# Hardware Lab — gateway

Índice en `devops/hardware/`. Carga con `skill_view(name)` solo la que corresponda.

| Skill | Cuándo |
|---|---|
| geekom-bios-flash | flashear BIOS GEEKOM/AMI o desbloquear menú oculto |
| kernel-build-khazad-dum | recompilar el kernel de Khazad-dum |
| rpi-fan-control | controlar ventilador PC desde GPIO de Raspberry Pi |
| pcie-egpu-diagnostics | eGPU o tarjeta PCIe Thunderbolt que no inicializa |
| displaylink-wayland-hotplug | monitor DisplayLink hot-plug se queda negro en GNOME |
| gnome-desktop-config | carpetas XDG, DING y pantallas en GNOME/Wayland |
| conky-widget-development | construir/reparar widgets Conky HUD o paneles ia |
| system-install-snapshot | snapshot de una instalación del sistema para reinstalar |