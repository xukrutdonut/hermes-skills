# Kernel rollback: instalar un kernel viejo de la distro y fijar apt

Cuando un kernel nuevo congela la máquina y quieres bajar de versión sin
esperar a que la distro lo arregle: instalar el más viejo disponible en el
pool, dejarlo como default de GRUB y blindar apt para que no suba.

## Procedimiento

1. **Localiza la versión en el pool**, no en la memoria: `http://archive.ubuntu.com/ubuntu/pool/main/l/linux/`
   (o el mirror de tu distro). Ojo: la serie 7.x de Ubuntu salta de 7.0 → 7.3,
   no existe 7.2.x; los "7.2" de los hilos de bugzilla son kernels Fedora.
   Comprueba el pool antes de dar por buena una versión.
2. **Descarga e instala image + modules juntos** (y headers si vas a compilar
   DKMS): `dpkg -i` de la image sola rompe dependencias; las dependencias
   opcionales (módulos zfs, v4l2loopback) pueden faltar en el pool →
   `dpkg -i --force-depends`.
3. **Headers**: el meta `linux-headers-<ver>-generic` depende del paquete
   common `linux-headers-<ver>`, que es un **`_all.deb`** (independiente de
   arquitectura) — búscalo y baja por su nombre exacto. Sin él faltan
   `scripts/` (Kbuild.include, pahole-version.sh) y todo build DKMS muere con
   "No existe el archivo".
4. **Hold**: `apt-mark hold` sobre TODOS los paquetes de kernel instalados de
   la versión objetivo + las metas (`linux-image-generic`,
   `linux-headers-generic`). El hold solo sobre la image no basta: la meta
   arrastra la línea nueva.
5. **Pin** en `/etc/apt/preferences.d/50-kernel-XX`: versión objetivo a
   `Pin-Priority: 1001`, todo lo demás `linux-image-* linux-modules-*
   linux-headers-*` y metas a `100`. Verifica con `apt-cache policy` (candidato
   = versión objetivo, prioridad 1001) y `apt-get upgrade --dry-run` (ninguna
   línea de kernel). Esto cubre también unattended-upgrades.
6. **GRUB default**: busca el id de la entrada (`grep menuentry
   /boot/grub/grub.cfg`); el formato del submenu advanced es
   `GRUB_DEFAULT="gnulinux-advanced-<uuid-root>>gnulinux-<ver>-generic-advanced-<uuid-root>"`.
   Los parámetros de `GRUB_CMDLINE_LINUX` se heredan en la entrada nueva —
   no hay que repetirlos. `update-grub` y comprueba que la entrada existe.
7. **Driver in-tree antes que DKMS**: comprueba que el módulo del hardware
   existe in-tree en el kernel viejo (`/lib/modules/<ver>/kernel/drivers/...`)
   antes de intentar compilar un módulo custom; con `force_probe` en el cmdline
   basta el genérico.

## Pitfalls

- El postinst de los headers ejecuta `dkms autoinstall` vía
  `/etc/kernel/header_postinst.d/dkms`; si un módulo DKMS custom no compila
  contra el kernel nuevo, el paquete queda en estado **iF** (instalado, mal
  configurado). Arreglo: `dkms remove <mod> --all` y
  `dpkg --configure linux-headers-<ver>-generic`.
- Un módulo DKMS escrito para una serie nueva puede exigir headers que la
  vieja no tiene (p. ej. `drm/intel/pick.h` solo existe en 7.3+). Copiar los
  headers de la serie nueva resuelve los "header faltante", pero los
  renombrados de API (gpusvm, RAS, gpu_buddy) exigen portar el fuente —
  decide pronto: portar o quedarte con el driver in-tree.
- El aviso `Depende: linux-main-modules-zfs-... pero no es instalable` en el
  dry-run es inocuo si root no es zfs (`findmnt -no FSTYPE /`).

## Quitar el kernel nuevo (dirección inversa: bajar al que está corriendo)

1. **`apt-get purge` se niega si cualquier otro paquete tiene dependencias
   rotas** (típicamente el kernel en ejecución, cuyos módulos zfs/v4l2 ya no
   existen en el pool). Para purgar la versión vieja usa `dpkg -P` directo
   sobre los paquetes versionados; apt volverá a funcionar cuando el kernel
   en ejecución se reemplace.
2. **Los metapaquetes fijan la versión**: `linux-image-generic` /
   `linux-headers-generic` (a menudo en hold) dependen de la versión concreta,
   así que `dpkg -P` de image/modules/headers falla con "dependencias
   impiden la desinstalación". Orden: `apt-mark unhold` de las metas →
   `dpkg -P` de las metas → `dpkg -P` de los paquetes versionados. Si quedan
   en estado `pi` (config sola), repite el purge.
3. **`apt-mark hold` falla sobre paquetes ya purgados** ("no cuenta con ninguna
   versión instalada o candidata"): fija solo los que existen (image +
   modules del kernel en ejecución); los headers ausentes son irrelevantes.
4. Limpieza manual de /boot (`vmlinuz-`, `initrd.img-`, `System.map-`,
   `config-` de la versión purgada) y `update-grub` — el prerm no siempre los
   borra.
5. **Verificar el freeze con el watchdog de hangs** (`/var/log/hang-watchdog/`):
   `PREV-BOOT: WARNING — fin abrupto sin marcadores` = cuelgue o reinicio
   silencioso; `fin limpio` = reinicio normal. El tiempo sin freeze se cuenta
   desde el último WARNING; los heartbeats de `heartbeats.log` (5 min) dan el
   uptime vivo del boot actual.
- No reinicies a ciegas mientras un servicio de inferencia satura la GPU: la
  ventana de reboot se confirma con el usuario.
- Backup de `/etc/default/grub` antes de tocar GRUB_DEFAULT.