# Intel Arrow Lake iGPU: GPU HANGs con i915 → cambiar a xe

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


En Khazad-dum (Arrow Lake-P Arc Pro 130T/140T, PCI 8086:7d51) el driver
**i915** provoca `GPU HANG: ecode 12:10:85defffa ... in ovms` + `context
reset`, que mata el proceso del contenedor OVMS: cada hang son ~60-90 s de
recarga del modelo y la petición perdida (RemoteDisconnected en el cliente).
Se repitió 8 veces en un día durante inferencia de Qwen3-30B-A3B int4.

Diagnóstico: `sudo dmesg -T | grep -iE "GPU HANG|context reset|Fence expiration"`.
Sospechar de esto cuando un endpoint de inferencia responde pero las
peticiones mueren "sin respuesta" y el contenedor aparece con `Up N seconds`.

Fix: ARL está soportado por el driver **xe** (el `modinfo xe` lista el alias
`pci:v00008086d00007D51`). Cambiar en `/etc/default/grub`
(`GRUB_CMDLINE_LINUX_DEFAULT`): `xe.force_probe=7d51 i915.force_probe=!7d51`,
añadir `xe` a `/etc/initramfs-tools/modules`, `update-grub`,
`update-initramfs -u`, reboot. Rollback en frío: pulsar `e` en GRUB y borrar
los dos parámetros, o restaurar `/etc/default/grub.bak-*`.
Verificar tras el arranque: `/sys/class/drm/card*/device/driver` → `xe`, y
ningún "GPU HANG" nuevo en dmesg tras una tanda de inferencia.

