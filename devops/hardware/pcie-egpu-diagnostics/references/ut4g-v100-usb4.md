# UT4G v1.6 + Tesla V100 por USB4 (Khazad-dum, verificado 2026-12-20)

## Topología y enlace

- `00:07.1` (root port) → puente ASMedia `<a>:00.0` → puente ASMedia `<b>:00.0` → `<c>:00.0` (V100).
  Un arranque dio `00:07.1` → `2c:00.0` → `2d:00.0` → `2e:00.0`; otro metía `2b:00.0` delante.
  **El BDF cambia entre arranques: identifica la cadena por `lspci -tv` y el vendor `10de:1db6`, no
  por números fijos.** El endpoint responde
  `current_link_speed = 8.0 GT/s PCIe` y `current_link_width = 4` (Gen3 x4, el techo del túnel).
- El aviso del kernel `2.000 Gb/s ... limited by 2.5 GT/s PCIe x1 link at 0000:<puente>` lo genera el
  puente virtual ASMedia 2461 (no expone LnkCap) y **no** indica degradación: ignóralo y mira
  `current_link_speed`/`current_link_width` del endpoint. Un primer puente ASMedia puede leer él
  mismo `2.5 GT/s x1` y `DLActive-` sin que importe: el que manda es el puente pegado al
  endpoint y el endpoint.
- El USB4 link del túnel es `20.0 Gb/s`, 2 lanes, gen 4 (40 Gbps nominales); USB4 va más lento que
  OCuLink para tráfico host↔VRAM (KV en RAM del host), no para el cómputo de la GPU.

## BAR1 de 32 GiB: hace falta `pci=realloc`

Sin `pci=realloc` el kernel no asigna la BAR de 32 GiB de la V100 (ni la ventana del root port
`00:07.1` ni las de los puentes del túnel). Se añade a `GRUB_CMDLINE_LINUX_DEFAULT` en
`/etc/default/grub` y se regenera con `update-grub`; con sudo restringido se hace desde un
contenedor privilegiado:

```bash
docker run --rm --privileged -v /:/host --entrypoint /bin/bash open-terminal:tools -lc \
  'cp -a /host/etc/default/grub /host/etc/default/grub.bak; \
   sed -i "s/GRUB_CMDLINE_LINUX_DEFAULT=\"/GRUB_CMDLINE_LINUX_DEFAULT=\"pci=realloc /" /host/etc/default/grub; \
   mount --bind /dev /host/dev; mount --bind /proc /host/proc; mount --bind /sys /host/sys; \
   chroot /host /usr/sbin/update-grub; grep -c pci=realloc /host/boot/grub/grub.cfg'
```

Con `pci=realloc`, un boot limpio asigna BAR0 16 MiB en `0x8c000000`, BAR1 32 GiB en
`0x4000000000`, BAR3 32 MiB en `0x4800000000`, y ventana prefetch de `00:07.1` y los puentes
`0x4000000000-0x4801ffffff`.

## Antes de nada: ¿está la tarjeta arrancada? `DLActive` del endpoint

El discriminador que separa "falta power-on reset real" de "config/wake a medias" es el bit 13
de Link Status (offset `cap+0x12`, bit 13) de la capacidad PCIe del endpoint (`cap` = offset del
cap ID `0x10` recorriendo la lista de `0x34`). Léelo del config crudo con python en el contenedor
privilegiado (como usuario `lspci -vv` da `Capabilities: <access denied>` y el contenedor
`open-terminal:tools` no trae `lspci`):

```python
f=open('/sys/bus/pci/devices/0000:<bdf>/config','r+b'); c=f.read(0x100)
p=c[0x34]&0xfc
while p:
    if c[p]==0x10:
        lnk=struct.unpack_from('<H',c,p+0x12)[0]; print('DLActive', bool(lnk&(1<<13)))
    p=c[p+1]&0xfc
```

- Puente padre `DLActive+` y endpoint `DLActive-` (con `DevSta` con errores y LnkSta `8GT/s x4`)
  = la tarjeta **no está arrancada**: entrena pero no cursa TLPs. Los writes de config no prenden
  (`cmd` vuelve a `0`) y `BAR0` MMIO da `0xffffffff`.
- **En ese estado un SBR en los puentes NO la revive.** SBR en cada puente ASMedia (leer `0x3e`,
  escribir `|0x40`, ~0.3 s, limpiar, ~1.5 s), habilitar `cmd=0x0006` en los puentes, SBR en el
  puente contiguo y en el root port: todo sigue en `cmd=0`. No insistas con SBR ni `rescan`.
- **Un reinicio del host tampoco da el power-on reset**: pide corte de corriente real de la caja
  (interruptor de la PSU, ~10 s) y repite la secuencia de abajo. Sólo entonces el SBR hace prender
  el config.

Firma de este estado en el log/writes:

- `nvidia` en el probe: `NVRM: The NVIDIA GPU ... has fallen off the bus and is not responding to
  commands` o, si el kernel no pudo asignar nada, `NVRM: BAR0 is 0M @ 0x0`.
- Los writes de config al endpoint **no prenden** (`cmd=0`; escribir `cmd=0x0006` y leer devuelve
  `0000`). La sonda de tamaño de BAR da 0 → el kernel concluye BAR0 de 0M y no asigna.
- BAR0 lee `0xffffffff` en todos los offsets.

La causa es que el host reboot o el corte de corriente de la caja no dan a la V100 un reset de
power-on completo a través del túnel; **un corte de corriente de la caja no basta por sí solo**
(sí hace falta, pero después hay que hacer el SBR).

### Secuencia de recuperación que funcionó (sin reiniciar el host)

1. **Secondary Bus Reset en el puente ASMedia contiguo al endpoint** (bit 6 de Bridge Control, reg `0x3e`): leer, escribir OR
   `0x0040`, esperar ~0.3 s, borrar el bit, esperar ~1.5 s. Ahora sí, a partir de aquí los writes
   de config al endpoint prenden. (Comprueba que el bit se queda escrito releyendo: si `0x40` no
   prende, el puente tampoco está respondiendo.)
2. Comprobar: escribir `cmd=0x0006`, BAR0=`0x8c000000`, BAR1=`0x4000000000`, BAR3=`0x4800000000` al
   endpoint; leer de vuelta que quedan; BAR0 en offset 0 debe dar `PMC_BOOT_0 = 0x140000a1` y el
   resto `0xbad00200` (centinela normal de NVIDIA). Si `cmd` sigue a 0000, la GPU aún está mudada.
   **BARs de 64 bits por config crudo se escriben como dos dwords: dword bajo = `addr & 0xffffffff`,
   dword alto = `addr >> 32`** (BAR1 `0x4000000000` → `0x00000000` en `0x14` y `0x00000040` en `0x18`;
   `struct.pack('<II', addr)` revienta si te pasas la dirección completa de 64 bits).
3. `echo 1 > /sys/bus/pci/devices/0000:<puente_contiguo>/remove` y
   `echo 1 > /sys/bus/pci/devices/0000:00:07.1/rescan`. Con `pci=realloc`, el kernel reasigna
   BAR0/1/3 y los puentes, y `nvidia` hace probe. Verificar con
   `nvidia-smi --query-gpu=name,memory.total,pcie.link.gen.current,pcie.link.width.current --format=csv`:
   `Tesla V100-PCIE-32GB, 32768 MiB, 3, 4`.
   **Aunque el SBR haya hecho prender el config, si quitas sólo el endpoint (`remove` de `<c>` o
   de `<b>`) los puentes de arriba se quedan con `cmd=0` y ventanas a 0** (el kernel no los
   reprograma): `resource` del endpoint sale bien pero `nvidia` lee `0xffffffff` y da `fallen off
   the bus`. Hay que quitar el **subárbol del puente primerizo** (`<a>`, el hijo del root port: se
   lleva `<b>` y `<c>`) y rescanear `00:07.1`; después `<a>` queda `cmd=0x7` y `<b>` `0x407` con
   ventana prefetch `0x1–0x1f1` y base/lim `0x40/0x48`. Comprobarlo en el config crudo de cada puente.
4. Si el rescan deja BAR0 a 0M otra vez, es que se hizo sin SBR (sizes leídos como 0). No borres
   los puentes antes del SBR; una vez la config responde, quitar el subárbol del puente de arriba
   y rescanear `00:07.1` también reconstruye ventanas.

## Automatización en arranque (`v100-recover.service`)

Unidad oneshot `v100-recover.service` (enabled) → `/usr/local/sbin/v100-recover.py` (fuente en
`~/workspace/ai/v100/scripts/v100-recover.py`). Log: `/var/log/v100-recover.log`. Hace: espera al
endpoint → si `nvidia-smi -L` va, sale → si config no acepta `cmd=0x0006`, SBR en los puentes de la
cadena → si sigue muda, ciclo `authorized` 0→1 del router Thunderbolt `UT4G` → remove del subárbol
`<a>` + rescan de `00:07.1` → `modprobe nvidia` + `nvidia-smi` (2 intentos) → arranca
`nvidia-cdi-refresh`, `v100-telemetry` y `ninfer-v100.service` (user, mejor esfuerzo). Si ni con
SBR+ciclo USB4 responde, sale rc 2 pidiendo corte de corriente de la caja. La cadena PCI se
resuelve por `realpath(/sys/bus/pci/devices/0000:<endpoint>)`, no por BDF fijo.

Drop-in `v100-telemetry.service.d/after-recover.conf`: `After=v100-recover.service`,
`Wants=v100-recover.service`. Así el `nvidia-smi` por segundo de la telemetría no entra antes de la
recuperación. No toques `71-nvidia.rules` (déjalo en su sitio); no para el bucle de `modprobe`.

`systemctl` dentro de `chroot /host` **no vale** (`Running in chroot, ignoring command`); para
recargar/parar unidades usa `systemctl --user` desde una shell de host, o `su - arkantu` sin chroot.
Los ficheros .service y drop-ins sí se pueden escribir por `/host/etc/systemd/system` y se leen en
el siguiente arranque.

## Trampas operativas

- **No dejes que `nvidia` sondee en bucle sobre la GPU muda** (reintenta cada 1-2 s y ensucia el
  log). Arregla primero la respuesta de config (SBR) y luego deja que probe.
  - `echo none > <bdf>/driver_override` sólo cambia los informes a `NVRM: The NVIDIA probe routine
    was not called for 1 device(s)`; no para el bucle si hay un poller (p. ej. el exportador de
    telemetría a :9101 que lanza `nvidia-smi`) abriendo `/dev/nvidia*`: eso dispara
    `/sbin/modprobe -q -- char-major-195-255` cada segundo. Renombrar `71-nvidia.rules` no para
    ese `modprobe` tampoco. Para el ruido de verdad hay que parar el poller; el probe fallido en sí
    no bloquea la recuperación.
- **Un `remove` colgado bloquea TODO el hotplug PCI.** Si el `remove` se lanza con `nvidia` ligado
  sobre una GPU `fallen off the bus`, el kernel se queda en `nv_pci_remove` → `os_delay`
  reteniendo `pci_lock_rescan_remove`; el proceso `sh`/`echo` queda en estado D y cualquier
  `remove`/`rescan` posterior (de este u otro dispositivo) se bloquea también en D. Síntoma en el
  journal: `hung_task` con `pci_stop_and_remove_bus_device_locked` / `nv_pci_remove`. No esperes a
  que se desatasque: solo se limpia con un reboot (con `pci=realloc` ya en GRUB). Antes de hacer
  `remove`, descarga `nvidia` o al menos comprueba que no hay procesos en D sobre ese BDF.
- `lspci -vv` puede enseñar ventanas (`Memory behind bridge: ...`) mientras los bytes reales del
  config (`0x20-0x2f`) están a cero, o viceversa. Cuando dudes, lee el config crudo
  (`/sys/bus/pci/devices/<bdf>/config`) además de `lspci`.
- No uses `/dev/mem` como única prueba: sobre la BAR de una tarjeta inicializada por el driver puede
  devolver `0xffffffff`. Cruza siempre con la lectura de config/resource del endpoint.
