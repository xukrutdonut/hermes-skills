# ARL + xe: `TLB invalidation fence timeout` y freezes duros sin traza

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


En Khazad-dum (ARL-P, 8086:7d51, kernel 7.3.0-9, GuC 70.53.0) los ciclos
terminaban en congelación total sin ningún mensaje de kernel: el journal
corta a media frase, `pstore` vacío, sin oops ni MCE. La única pista son
ráfagas de:

```
xe 0000:00:02.0: [drm] *ERROR* TLB invalidation fence timeout, seqno=N recv=N-1
```

Son un bug conocido y **no mergeado** en drm/xe: en ARL el GuC responde en
plazo pero la CPU lee una línea de caché obsoleta del G2H CTB, el ack tarda
~2,3 s y la plataforma acaba colgándose. i915 ya lo implementa como
`Wa_22016122933`; xe nunca lo heredó (gitlab drm/xe#8678, etiqueta
`community`). Serie en dri-devel: v6 `[PATCH v6 3/3] drm/xe: Implement
Wa_22016122933`, probada en un 7d51 igual que este.

Antes de culpar al hardware: `journalctl -b -1 -k | grep -c "TLB
invalidation fence timeout"` por boot (aquí 4–55 según carga con el kernel de
distro, 0 con la WA), y confirma que no hay MCE/OOM/`GPU HANG` de i915.
PITFALL que invalida ese contador: un `grep -c 'TLB invalidation'` a secas
cuenta **1 siempre**, porque el IOMMU imprime en cada boot `DMA domain TLB
invalidation policy: lazy mode`. Comparar ese 1 contra los 4–55 históricos
hace creer que la WA está puesta cuando no lo está, o que hay un stall suelto
en todas partes. Cuenta solo `TLB invalidation fence timeout`.

Dos capas, y hacen falta las dos:

1. **Que un cuelgue deje de ser eterno** — `hung_task_panic`,
   `softlockup_panic` y `panic_on_oops` a 1 con `panic=30` en
   `/etc/sysctl.d/99-lockup-panic.conf` (exception: `hung_task_panic=0` on a
   box that suffers disk-IO stalls — with `hung_task_timeout_secs=120` a
   2-minute stall becomes a silent reboot whose panic never reaches the disk;
   see "IO stall on a single disk" above). Sin ellos el kernel detecta el
   cuelgue pero no hace nada: la caja se queda muerta horas en vez de
   reiniciar en ~2 min. El watchdog iTCO de systemd no salva de un lockup
   duro con las interrupciones muertas.
2. **Quitar el bug** — parchear el kernel. Receta verificada (2026-10-30):
   `apt install linux-source-7.3.0` (misma versión que el kernel en uso),
   `tar -xjf`, aplicar la serie v6 en orden con `patch -p1 --forward`
   (el patch 2 solo aplica DESPUÉS del 1; hacer dry-run suelto de cada uno
   da falsos `hunk FAILED`), `cp /boot/config-$(uname -r) .config`,
   `make olddefconfig`, y `make -j$(nproc) bindeb-pkg LOCALVERSION=-arlwa
   KDEB_PKGVERSION=<ver>arlwa-1` — sin `KDEB_PKGVERSION` distinto dpkg
   choca con el paquete de distro del mismo número.
   El build de un config de distro muere en `certs` (Error 2) si no se
   desactiva `MODULE_SIG_ALL` antes de compilar, y el paquete `-dbg` se pasa
   media hora comprimiendo cuando ya tienes el `linux-image`. Receta completa
   con los pitfalls (fuente, orden de parches, firma de módulos, instalación
   y verificación): `references/kernel-build-distro-config.md`.
   Antes de concluir que el parche no ha servido, `uname -r`: el kernel
   parcheado es una entrada aparte de GRUB y hay que reiniciar para estar en
   él.

### El parche quita el síntoma, no el cuelgue (medido)

Con la WA aplicada y confirmada (por `uname -r` y por el contador de stalls) el
síntoma desaparece del todo — 0 timeouts de TLB en más de 20 h de uptime, donde
el kernel de distro hacía 1–37 por boot — y **la máquina se colgó igual**, esta
vez en reposo (load < 1, sar plano) y sin un solo mensaje. Cuenta los stalls por
boot para saber si el workaround está activo, pero **no le atribuyas el
cuelgue**: si el cuelgue ocurre con 0 stalls, deja de mirar el driver y baja a
la capa de debajo del kernel (firmware/BIOS/EC, memoria, gestión de energía).

Señal de que el fallo es de plataforma y no del SO: el iTCO está armado y
alimentado por PID 1 (`fuser -v /dev/watchdog0` → PID 1; `wdctl` con timeout y
time-left vivos) y aun así la caja aguanta horas muerta sin resetear. Un TCO
que no dispara significa CPU parada por debajo del SO (SMM/ME) o un reset que
no toma en esa placa; ningún sysctl ni módulo lo arregla. Tampoco se recupera
con más parches de kernel: se ataca con BIOS/EC del fabricante, test de memoria
o cambio de estados de energía.

### Actualizar BIOS/EC del fabricante sin Windows

Antes de tocar el firmware, tres reglas que evitan un ladrillo:

1. **BIOS y EC son artefactos distintos con versiones distintas** — les ambas
   (`dmidecode -s bios-version` y `cat /sys/class/dmi/id/ec_firmware_release`;
   en esta placa `dmidecode -t 0` **no** imprime línea de EC, así que el grep a
   `EC Firmware` sale vacío y parece que no hay EC), y elige el paquete por el
   hueco real: si la EC ya está al día, coge el zip *solo BIOS*, no el combo.
2. **El contenido del zip va a la RAÍZ del USB FAT32**, conservando `EFI/` y
   `BIOS/` como subdirectorios. Con el `EFI/BOOT/BOOTX64.efi` envuelto en la
   carpeta que trae el zip, el firmware no lo encuentra y el arranque desde el
   USB no hace nada (fallo silencioso, no un error visible).
3. **SecureBoot desactivado y entradas EFI apuntadas antes de flashear** —
   `mokutil --sb-state` y `efibootmgr -v`; `/n` en el `Afu64.nsh` reescribe NVRAM,
   así que la entrada de arranque del distro puede desaparecer. El fallback del
   firmware es `\EFI\BOOT\BOOTX64.EFI` en el ESP interno: comprobar que existe es
   lo que separa "habrá que rehacer la entrada" de "no arranca".

Un BIOS nuevo es una **falsificación de hipótesis, no un arreglo**: si tras el
flash los cuelgues siguen, la respuesta es que el firmware queda descartado y
el siguiente discriminador es la topología de memoria (2DPC dual-rank a XMP) o
la instrumentación del siguiente cuelgue. Receta completa — extracción de los
enlaces del centro de descargas del fabricante, layout exacto del USB, comandos
`afuefix64` que ejecuta el `startup.nsh`, y verificación post-flash — en
`references/bios-update-from-linux-usb.md`.

### El reinicio no lo puede lanzar el agente

`shutdown`/`reboot` están en la blocklist dura: no se ejecutan ni con
`--yolo`, aprobaciones desactivadas ni cron. Cuando el arreglo exige reiniciar
(kernel nuevo, cmdline de GRUB, módulo cambiado): deja todo instalado y la
entrada correcta como default (`GRUB_DEFAULT=0` + `update-grub`, comprueba con
`grep menuentry /boot/grub/grub.cfg` que la nueva es la primera del submenú),
arma una unidad `oneshot` con `ExecStartPre=/bin/sleep 90`
`WantedBy=multi-user.target` que escriba a `/var/log/` el estado post-arranque
(`uname -r`, errores del driver en `dmesg`, sysctls de lockup, puertos,
`systemctl --user is-active` de los servicios implicados, `docker ps`), y
entrega el `sudo reboot` al usuario en el mensaje final junto con qué mirar
después. No te quedes esperando una confirmación que puede no llegar: el
trabajo sin reiniciar ya está hecho y verificado hasta donde se puede.

Trampa al descargar los parches: **lore.kernel.org está detrás de Anubis**
(403/bot-check, también con navegador real) y **mail-archive.com envuelve
las líneas largas** en el HTML, con lo que los parches salen corruptos
(`malformed patch`). La copia buena es el archivo pipermail de
`lists.freedesktop.org/archives/dri-devel/<YYYY-Month>/<id>.html`, que
conserva el `<PRE>` verbatim; localiza los ids en `thread.html` del mes y
extrae con `re.search(r"<PRE>(.*?)</PRE>", html, re.S|re.I)`.

Alternativa sin compilar (más rápida, pero abandona xe): i915 **sí** soporta
7d51 (`grep 7D51 /lib/modules/$(uname -r)/modules.alias`) y ya lleva la WA;
basta `i915.force_probe=7d51 xe.force_probe=!7d51` en GRUB.

