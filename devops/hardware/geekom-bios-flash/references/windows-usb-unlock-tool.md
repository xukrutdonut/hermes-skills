# USB Windows completo para ejecutar bios-menu-tools (unlock BIOS GEEKOM)

El tool de unlock es .NET x86 y requiere un Windows REAL (no WinPE). La vía USB: un stick con la
ISO de instalación de Windows arrancado en el equipo físico, y desde ahí ejecutar el exe. WinPE
tampoco lleva .NET Framework, así que si el exe no abre ni siquiera desde el instalador, la vía
correcta es Windows completo instalado (o la VM, solo para probar el tool).

## Preparar el USB (NTFS, necesario: install.wim >4GB)

1. **Formateo**: la herramienta de creación de filesystems está en la blocklist del agente → la
   ejecuta el usuario en su terminal (NTFS obligatorio: `install.wim` supera los 4 GB de FAT32).
2. **Montar SIEMPRE con `-t ntfs-3g`** (con privilegios de root): el mount plano falla con "tipo de
   sistema de ficheros incorrecto" aunque el formateo NTFS haya ido bien.
3. **Re-verificar el nodo del dispositivo con `lsblk` en cada conexión**: el nombre del nodo cambia
   entre reconexiones (`/dev/sdd` → `/dev/sdc`). El mismo stick puede aparecer con otra letra.
4. Copiar el contenido de la ISO (montada en loop) con `cp -a` o rsync al punto de montaje, y la
   carpeta del tool. La copia tarda varios minutos; si el usuario desenchufa antes de `sync`+`umount`,
   los archivos quedan perdidos en la caché de ntfs-3g y NO aparecen en Windows (síntoma: "no veo la
   carpeta en el USB"). Regla: **`sync` + `umount` ANTES de desenchufar**, y verificar con un
   re-montaje que el contenido está.
5. Dejar el exe y las DLLs TAMBIÉN sueltos en la raíz del USB (no solo dentro de la carpeta): así
   aparecen directamente al abrir la unidad, sin navegar.

## Encontrar el USB desde el instalador de Windows

- En el diálogo "Examinar" de la herramienta de drivers, lo que se ve con carpeta `Users` es la
  unidad `X:` (RAM de WinPE) o el disco destino — NO es el USB. Subir a "Este equipo"/"PC" y entrar
  en la unidad con `sources` y `setup.exe` (suele ser `D:` o `E:`).
- Alternativa infalible: **Shift+F10** → `cmd`:
  ```
  wmic logicaldisk get name,volumename
  D:
  dir
  D:\bios-menu-tools V1.0.exe
  ```
- El diálogo de carga de drivers solo muestra `.inf`/`.sys` — no sirve para ejecutar el exe.

## Inyectar el tool DENTRO del boot.wim del USB (Users\Public) — la vía correcta

Para que el tool aparezca en el filesystem del entorno de instalación (WinPE/Setup) hay que meterlo
DENTRO de `sources/boot.wim`, no como carpeta suelta en la raíz o en `sources/` del USB. El instalador
arranca desde el wim (RAM X:) y las carpetas del volumen NTFS no se montan dentro de él.

1. **Instalar `wimtools`** (provee `wimlib-imagex`). Si `apt-get install` falla por lock/paquetes no
   localizados, `apt-get update` primero.
2. **Copiar el wim a /tmp** (root): el wim dentro del USB NTFS está montado de solo lectura y
   `mountrw` falla con "The WIM is read-only". Trabajar sobre `/tmp/boot_mod.wim` y devolverlo.
3. **Inspeccionar imágenes**: `wiminfo boot.wim` → `boot.wim` tiene 2 imágenes: 1 = WinPE (la que
   arranca), 2 = Setup. Inyectar en AMBAS.
4. **Montar en rw**: `wimlib-imagex mountrw /tmp/boot_mod.wim 1 /tmp/winpe --allow-other`.
   - `cp -a` NO funciona sobre el mount wimfs ("Operation not supported" al preservar atributos):
     usar `cp` plano o `mkdir -p` + bucle `for f in ...; do cp; done`.
   - El destino correcto es `Users/Public/` — WinPE NO carga perfiles de usuario nombrados
     (`Users/arkantu` no existe/solo `Default` y `Public`). Copiar la carpeta del tool a
     `Users/Public/BiosTools` y el exe suelto a `Users/Public/`.
5. **Commit**: `wimlib-imagex unmount /tmp/winpe --commit` (recomprime LZX, tarda unos segundos).
6. Repetir con la imagen 2 (Setup), y **devolver el wim al USB**: `cp /tmp/boot_mod.wim /mnt/usb/sources/boot.wim` + `sync`.
7. **Verificar sin montar**: `wimlib-imagex dir /mnt/usb/sources/boot.wim 1 --path=/Users/Public`
   (el path es `--path=...`, NO un argumento posicional — da "Too many arguments").

En el instalador: "Examinar" → la unidad del entorno → `Users\Public\BiosTools\`. Si la herramienta
de drivers solo filtra `.inf/.sys`, usar Shift+F10 → `cmd` → `cd X:\Users\Public\BiosTools` (letra
según el entorno: X: RAM de WinPE).

## Copiar archivos al Windows de la VM sin arrancarla (qcow2)

La VM del usuario (win10-ltsc, usuario `arkantu`) tiene el tool en su Escritorio. Método directo:

1. Cargar `nbd` con `max_part=8` y conectar el qcow2: `qemu-nbd --connect=/dev/nbd0 <vm>.qcow2`
   (con privilegios de root).
2. Identificar la partición Windows (`lsblk /dev/nbd0`; en esta VM es `nbd0p4` NTFS grande).
3. Montar con `-t ntfs-3g /dev/nbd0p4 /tmp/winvm` (root). Si el NTFS está "sucio" (no se apagó
   limpiamente: "unclean file system... refused to mount"), la VM está apagada → se puede reparar:
   `ntfsfix /dev/nbd0p4` (root) y volver a montar en rw.
4. Copiar y verificar, luego SIEMPRE `sync`, `umount` y `qemu-nbd --disconnect /dev/nbd0`
   (root; si no, la escritura no queda persistida en el qcow2).

## Pitfall conocido: guestmount/libguestfs

`guestmount` falló por permisos en el TMPDIR de scratch (supermin). No es fiable aquí; usar
qemu-nbd + ntfs-3g (arriba) como vía principal.
