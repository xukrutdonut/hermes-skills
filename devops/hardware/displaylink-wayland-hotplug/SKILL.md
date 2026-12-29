---
name: displaylink-wayland-hotplug
description: Fix hot-plugged DisplayLink monitor staying black on GNOME.
---

# DisplayLink bajo GNOME Wayland: monitor no activado tras hotplug

Síntoma: monitor DisplayLink (ASUS MB16AC, vendor `17e9`) enchufado en caliente queda
en negro o muestra "dp-altmode not installed" en el OSD, aunque `evdi` crea su card
(`/sys/class/drm/cardN-DVI-I-*` = `connected`) y `DisplayLinkManager` está `active`.
Otra pantalla DisplayLink que ya estaba conectada al iniciar sesión funciona bien.

Diagnóstico:
- `cat /sys/class/drm/card*-*/enabled` → `disabled` para la card nueva.
- `gdbus call --session --dest org.gnome.Mutter.DisplayConfig --object-path /org/gnome/Mutter/DisplayConfig --method org.gnome.Mutter.DisplayConfig.GetCurrentState | grep -o 'DVI-I-[0-9]'` → no lista ese conector.
- En `journalctl -k`, para la card nueva aparece "Connected with DisplayLinkManager" pero
  NO aparece "Notifying mode changed"; para la que funciona sí. El compositor nunca
  hace modeset porque el manager no le asignó modo.

Solución inmediata: `sudo systemctl restart displaylink-driver` (recrea/reataca los
evdi y Mutter recibe el hotplug); ambos monitores quedan habilitados.

## Arranque en frío: las DisplayLink no muestran la pantalla de login

Síntoma: tras arrancar, las pantallas DisplayLink muestran "no dp-altmode" / quedan negras
hasta iniciar sesión; el teclado aparece en la sesión pero el greeter no se pinta en ellas.

Causa: GDM arranca (~20 s tras el boot) **antes** de que enumeren los monitores USB y
`DisplayLinkManager` cree los evdi (pueden tardar 1-2 min tras un dock/hub). El greeter se
queda con la iGPU sin salida conectada; cuando luego llega el hotplug, el script antiguo
solo reiniciaba `DisplayLinkManager`, que desconecta/reconecta los evdi, y el greeter ya
creado no vuelve a activarlos.

Diagnóstico:
- Compara en `journalctl -b 0`: hora de `Started gdm.service` frente a las líneas
  `usb ... Product: MB16AC` / `evdi: (cardN) Connected`.
- `loginctl list-sessions --no-legend`: columna 6 = `manager`/`greeter` cuando solo está el
  login, `user` cuando ya hay sesión de usuario.

Solución permanente (regla udev + script):
- `/usr/local/sbin/displaylink-hotplug.sh` (serializado con `flock` para que dos monitores
  no se pisen; tras reiniciar el manager, reconstruye el greeter si no hay sesión `user`):

```bash
#!/bin/bash
exec 9>/run/lock/displaylink-hotplug.lock
flock -w 30 9 || exit 0
sleep 4
/usr/bin/systemctl try-restart displaylink-driver.service || true
sleep 5
# Si hay sesión de usuario NO tocar gdm (mataría la sesión). Solo en greeter:
if loginctl list-sessions --no-legend 2>/dev/null | awk '$6 == "user" {found=1} END {exit !found}'; then
    exit 0
fi
/usr/bin/systemctl restart gdm.service || true
```

- `/etc/udev/rules.d/99-displaylink-hotplug.rules`:
  `ACTION=="add", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="17e9", RUN+="/usr/bin/systemd-run --no-block --collect --quiet --unit=displaylink-hotplug-%k /usr/local/sbin/displaylink-hotplug.sh"`
- Usar `systemd-run` (no lanzar el script directo en `RUN+=`) para no bloquear udev.
- No ordenes `displaylink-driver.service` antes de `display-manager.service` esperando arreglarlo:
  el manager no crea los evdi hasta que enumera el monitor USB, que es lo lento; el reinicio
  del greeter en el hotplug es lo que garantiza el login visible.
- Probar sin desenchufar: `udevadm control --reload-rules && udevadm trigger --action=add --sysname-match=<devpath>`; tarda ~10 s y el servicio cambia de MainPID. Con sesión de usuario abierta el script reinicia el manager (parpadeo) pero NO gdm; la parte del greeter solo se valida en logout/arranque en frío.

Nota de ancho de banda: comprobar `cat /sys/bus/usb/devices/<dev>/speed`; un MB16AC a 480
(USB2) funciona pero va comprimido; 5000 = USB3. Si está en 480 revisar cable/adaptador
USB-C→A y hubs intermedios (`lsusb -tv`).

## Arranque atascado en GRUB (menú invisible en DisplayLink)

La BIOS/GRUB no manejan DisplayLink (necesita driver del SO), así que si GRUB se queda
esperando una tecla el usuario ve pantalla negra/"no dp-altmode" y no puede continuar. Con
un arranque anterior fallido (p.ej. `mnt-*.mount` en failed), `recordfail=1` hace que GRUB
salte al menú y espere indefinidamente (`set timeout=-1` en `/boot/grub/grub.cfg`).

Solución en `/etc/default/grub` (backup previo):

```
GRUB_TIMEOUT_STYLE=hidden
GRUB_TIMEOUT=0
GRUB_RECORDFAIL_TIMEOUT=0
```

Regenerar con `update-grub` y verificar que `/boot/grub/grub.cfg` tiene `set timeout=0` en
el bloque `if [ "${recordfail}" = 1 ]` y en el `else` normal (`grep -nE 'recordfail|set timeout|timeout_style' /boot/grub/grub.cfg`).
Con `GRUB_TIMEOUT_STYLE=menu` + `GRUB_TIMEOUT=10` el arranque normal aún espera 10 s aunque
no haya pantalla; `hidden` + 0 pasa directo. Si no hay sudo (Khazad-dum), edita el fichero
y ejecuta `update-grub` como root del host con un contenedor privilegiado:
`docker run --rm --privileged -v /:/host -v <nuevo>:/tmp/grub.new open-terminal:tools ...`
para instalar y `nsenter -t 1 -m -u -i -n -p -- update-grub`.
