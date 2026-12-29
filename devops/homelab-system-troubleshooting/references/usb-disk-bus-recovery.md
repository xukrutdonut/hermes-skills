# Disco USB que parece haber "muerto" — recovery por re-enumeración

Un disco externo (USB/USB-C bridge tipo ASM246X) puede mostrar todos los síntomas de un
fallo físico DE DISCO cuando en realidad es una caída del **bus USB**: el medio está sano
pero el bridge perdió la vista del device. Antes de condenar el silicio, seguir esta
secuencia. En Khazad-dum `/mnt/data` es un disco USB de 1.9 T montado por UUID en el fstab.

## Síntomas
- `dmesg`/journal: `I/O error, dev sdb`, `sd X:0:0:0: FAILED hostbyte=DID_ERROR`, luego
  `EXT4-fs (sdb2): shut down requested (2)` y `Aborting journal on device sdb2-8`.
- El mount queda en modo degradado (`ext4 (rw,relatime,shutdown)`) y `lsblk`/`smartctl`
  pueden ya no ver `/dev/sdb`.
- Los procesos que leen de ese disco quedan en estado **D** (uninterruptible I/O): un
  contenedor de inferencia cuyo GGUF vive ahí se queda bloqueado con `read_bytes` congelado
  aunque el `/v1/models` del motor responda. NO es el motor — es el disco caído.

## Secuencia de diagnosis (solo lectura primero)

1. Confirmar ausencia del bus: `lsblk -o NAME,SIZE,MODEL,TRAN,MOUNTPOINT` y `lsscsi`. Si
   falta un host SCSI / un device `sd` frente al que sí está listado, el disco se cayó del
   bus (no es silicio).
2. **Re-enumerar los hosts SCSI presentes**: escribir `- - -` al archivo `scan` de cada
   `host*` de `/sys/class/scsi_host` requiere root; tras el rescan el disco reaparece — con
   OTRO nombre de device (p.ej. `sdb`→`sde`).
3. Verificar el UUID del device nuevo (`blkid`) contra la línea de `/mnt/data` en `/etc/fstab`.
   Si coincide el `UUID=`, es EL MISMO disco, solo renombrado por el hotplug.
4. Desmontar el mount viejo (atado al nombre anterior) y remontar por UUID (todo como root):
   `umount /mnt/data`, parar el automount si aplica, luego `mount UUID=<uuid> /mnt/data`.
5. Confirmar que `findmnt /mnt/data -o SOURCE,FSTYPE,OPTIONS` ya no muestra `shutdown`, y
   que una lectura de un archivo del disco (p.ej. copiar un bloque con `head -c`) no da
   `Input/output error` en dmesg.

## Variante: re-enumeración ENTRE boots (sin caída en caliente, sin rescan)

Cuando el síntoma aparece justo DESPUÉS de un reboot (máquina se bloqueó y el usuario reinició),
la causa suele ser que el disco USB se re-enumeró al arrancar con OTRA letra y el mount quedó
atado al nombre viejo. No es una caída de bus en curso — no hay nada que rescanear, el disco ya
está enumerado.

Síntomas que la distinguen:
- `mount`/`findmnt` muestran el fs con opciones `rw,relatime,shutdown` (el literal `shutdown`
  en mountinfo): el superblock quedó marcado porque el device al que apunta el mount ya no existe.
- TODO acceso a ese árbol da `Input/output error (os error 5)` — incluido `ls` del directorio
  raíz del mount, no solo de un subdirectorio.
- `ls /dev/sd*` NO tiene la letra del mount (`/dev/sdd2` ausente), pero `lsblk -o
  NAME,SIZE,MODEL,TRAN` muestra UN disco USB (p.ej. `ASM246X`, 1.9T) con otra letra
  (`sde`) y la misma partición ext4 (mismo UUID, mismo LABEL).
- Con `x-systemd.automount`, el primer acceso puede devolver además "No such device" porque
  el automount intenta despertar un device inexistente — parece que el mount "se cae" pero
  es el nombre viejo el que se fue.

Recuperación (root): desmontar el mount viejo y montar el device nuevo por UUID
(`umount /mnt/data && mount <UUID=...> /mnt/data`), verificar que `findmnt` ya no muestra
`shutdown`. Los procesos que leían el disco siguen vivos; un OVMS con los modelos ya cargados
sigue sirviendo desde RAM — no reiniciar nada antes de relanzar el mount. En el siguiente
arranque, asegurar que fstab monta por `UUID=` y NO por `/dev/sdX` (la letra cambia entre
boots por orden de enumeración USB). En Khazad-dum no tocar /etc sin pedirlo al usuario:
entregar el comando fstab firmado.

## Reglas permanentes
- **No matar el contenedor/inferencia cuyo modelo vive en el disco caído.** Al remontar
  correctamente, el proceso bloqueado en estado D continúa solo; matarlo y relanzar con el
  disco aún roto no arregla nada.
- **Los discos USB que se caen del bus reaparecen con distinto nombre de device** (sdb→sde);
  identificar por UUID en `blkid`, nunca por el nombre de device.
- Conclusión de silicio muerto solo DESPUÉS de que rescan + remount por UUID falle; la
evidencia de bus (host SCSI ausente, `offline device` en dmesg) debe estar presente antes.

Nota prudencial: este es un disco de datos de 1.9 T. Antes de tocar el mount, asegurar un
plan de backup por si el disco no vuelve — la re-enumeración es de bajo riesgo pero el disco
SI fuera físico necesita sustitución, no software.
