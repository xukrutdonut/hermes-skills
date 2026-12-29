# fstab automount para discos externos bajo demanda

Escenario: un disco externo/removible (USB, túnel USB4, Thunderbolt) debe
montarse al primer acceso sin bloquear el arranque cuando falta. Síntomas de
que no está configurado: `mount /mnt/data` responde "no se puede encontrar en
/etc/fstab" (la línea está comentada), `systemctl status mnt-data.automount`
→ unit not found, y `df` en la ruta de montaje muestra el filesystem raíz.

## Línea canónica de fstab

    UUID=<uuid-de-la-particion> /mnt/<point> ext4 defaults,nofail,x-systemd.automount,x-systemd.device-timeout=30s 0 2

- El UUID se saca con `blkid /dev/<dev>p<N>` — nunca el nombre de dispositivo
  (renumera con la enumeración USB).
- `nofail` + `device-timeout=30s`: un disco ausente no debe bloquear el boot.
- Último campo `2`: pasada de fsck para la partición de datos.

## Procedimiento

1. `sudo cp /etc/fstab /etc/fstab.bak-<fecha>` antes de tocar nada. Las
   herramientas `patch` y `write_file` rechazan `/etc/fstab` (ruta sensible):
   editar con `sudo sed -i 's|^#UUID=...|UUID=...|'` o `sudo tee`.
2. `sudo findmnt --verify` → debe dar 0 errores (avisará de que systemd aún
   usa los nombres viejos hasta el reload).
3. `sudo systemctl daemon-reload`.
4. **Arrancar la unidad generada a mano**: el `daemon-reload` genera
   `<point>.automount`/`<point>.mount` pero NO los inicia — el status muestra
   `inactive (dead)`. Ejecutar `sudo systemctl start <point>.automount`; debe
   quedar `active (waiting)`. La persistencia en el arranque es automática (el
   generador la engancha en `local-fs.target.wants`): comprobar con
   `ls /run/systemd/generator/local-fs.target.wants/ | grep <point>`.
5. Prueba en vivo: `sudo umount /mnt/<point>` (ver pitfall de cwd), después
   acceder a la ruta (`ls /mnt/<point>`) — el automount debe montar el disco en
   ~2 s. Confirmar: `mountpoint /mnt/<point>`, `df -h` muestra el dispositivo,
   `systemctl is-active <point>.automount <point>.mount`.

## Pitfalls

- **El cwd del shell persiste entre llamadas de la herramienta terminal.** Un
  shell que hizo `cd` dentro del punto de montaje lo mantiene ocupado:
  `umount` falla con "destination is busy" aunque `fuser -vm` y un barrido de
  `/proc/*/cwd` no muestren nada. Hacer `cd /` en la misma orden antes del
  umount; si sigue ocupado, un automount re-disparado (por tu propio `ls`)
  está corriendo contra ti — reintentar una vez.
- **Montar sobre un directorio no vacío oculta los datos viejos** (quedan
  ocultos, no borrados). Antes de dar la tarea por hecha, comparar lo que hay
  en el fs raíz bajo la ruta con el contenido del disco — la técnica de
  bind-mount para ver lo de abajo está en
  `references/hidden-data-under-mountpoints.md`.
- Tras un reinicio abrupto el ext4 llega con journal sucio: ver
  `EXT4-fs (…): recovery complete` al montar es la recuperación normal, no
  señal de inestabilidad del disco.
