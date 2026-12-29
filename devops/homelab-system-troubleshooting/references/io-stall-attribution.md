# Atribuir un atasco de IO en un solo disco

Cuando el escritorio "se congela", la pregunta util no es "que app va lenta"
sino "que proceso tiene el disco". En un equipo con un solo disco (SO, /home,
docker y dataset en la misma unidad) un proceso leyendo un fichero enorme
bloquea a todos los demas: no es CPU, no es memoria, no es la GPU.

## 1. Medir si es un atasco de sistema

```bash
cat /proc/pressure/io     # PSI
```

`full avg10` = fraccion de tiempo en que TODAS las tareas estaban paradas por
IO. Referencias medidas:

| full avg10 | interpretacion |
|---|---|
| 0-5 %   | normal |
| 10-25 % | disco ocupado, escritorio usable a tirones |
| 40-70 % | atasco: dockerd/journald/gnome se quedan en D-state |
| >80 %   | sistema inutilizable; riesgo de cuelgue duro |

`some` alto con `full` bajo = algunos procesos esperan, el resto vive.

## 2. Atribuir a un proceso

Por-PID `/proc/PID/io` antes/despues (10 s). Necesita root para leer los de
otros usuarios — el script `scripts/freeze-watch-extra.py` ya lo hace de forma
continua y escribe `io-top:` / `dstate:` / `disk:` en el log de freeze-watch.

Un solo grep sobre un arbol con binarios grandes se ve asi: 250+ MB/s de
lectura sostenida, `rchar` de GB, `quota`/`dstate` creciendo con dockerd, jbd2 y
systemd-journald. Matarlo hace caer PSI en segundos (medido: 70 % -> 11 %).

## 3. Firmas tipicas de atasco por lectura masiva

- `iostat -xd <dev> 3 3`: miles de IOPS con `rareq-sz` de 16-100 bytes =
  recorrido de directorios/inodos (grep -r, find, du, analizador de disco).
  Lectura secuencial de un fichero grande = pocos IOPS con `rareq-sz` de MB.
- `dmesg` sin nada, journal sin nada, GNOME "unresponsive" cada 3 min,
  `libinput: event processing lagging behind` = sintoma, no causa.

## 4. Cuelgue duro vs apagon manual

Comparar la ultima linea del boot anterior con el arranque real del kernel del
boot nuevo:

```bash
journalctl -b -1 -o short-iso | tail -1
dmesg -T | head -1        # "Linux version ... <fecha>"
```

Un hueco de ~timeout del watchdog + POST (p.ej. 75 s con iTCO a 60 s) significa
que el hardware reinicio solo: fue un cuelgue real. Un hueco de horas o minutos
redondos sugiere apagado manual. Comprobar que el watchdog esta armado:
`systemctl show -p RuntimeWatchdogUSec` y `wdctl /dev/watchdog0`.

Sin oops, sin MCE, sin pstore y sin "blocked for more than" en el journal no
significa "no paso nada": durante un atasco de disco journald no puede hacer
fsync y el panic/hung-task se pierde. Para capturarlo antes, dejar
`kernel.hung_task_panic=0` y disparar `sysrq-w` desde freeze-watch.

## 5. Presupuesto de paginas sucias

`vm.dirty_ratio=20 %` en una maquina de 94 GB permite ~19 GB sucios: el volcado
posterior bloquea el disco minutos y parece un cuelgue. Acotar por bytes
(`vm.dirty_bytes=1G`, `vm.dirty_background_bytes=256M`) mantiene el flujo
continuo. Verificar con `grep nr_dirty /proc/vmstat`.

**El limite por bytes se pierde solo.** Escribir `vm.dirty_ratio` pone
`vm.dirty_bytes` a 0, y `systemd-sysctl` aplica los ficheros de
`/etc/sysctl.d/` en orden alfabetico (gana el ultimo). Un `99-llm-perf.conf`
posterior con solo `dirty_ratio=20` anula el `99-...-io-stall.conf` que fijaba
los bytes, y `sysctl -p` del fichero correcto no lo delata: hay que mirar el
valor efectivo con `sysctl vm.dirty_bytes` y el orden real con
`ls -1 /etc/sysctl.d/*.conf | sort`. Un solo fichero por dominio, y los
viejos movidos a un subdirectorio (sysctl no recursa), no editados.

## 6. Cuando el swap esta en el mismo disco que el resto

Un `/swap.img` ext4 sobre el disco raiz comparte cola de 4 K con todo lo demas:
el swap-in de paginas shmem (TTM/xe respalda los BOs de la iGPU en shmem) entra
en `io_schedule` detras de los miles de IOPS de un indexador, y el worker que
sostiene el `ww_mutex` del BO arrastra a cualquier lector sincrono de `fdinfo`
(`xe_drm_client_fdinfo` -> `xe_bo_lock`) mas alla de los 120 s. Mover el swap a
zram corta la cadena sin tocar el driver:

```bash
modprobe zram num_devices=1
echo zstd > /sys/block/zram0/comp_algorithm
echo 16G  > /sys/block/zram0/disksize
mkswap /dev/zram0 && swapon -p 100 /dev/zram0
swapoff /swap.img          # solo despues de tener zram arriba
```

Persistirlo como unidad `Type=oneshot`, `RemainAfterExit=yes`,
`Before=swap.target`, `WantedBy=swap.target` — y **comprobar que swap.target se
arranca**: `systemctl show -p WantedBy swap.target` debe listar a
`sysinit.target`, si no la unidad nunca corre y el sistema queda sin swap. Al
quitar la linea de `/etc/fstab`, borrar el imagen solo despues de `swapoff` y
de verificar `swapon --show`.
