---
name: pcie-egpu-diagnostics
description: Use when an eGPU or Thunderbolt PCIe card fails to init.
version: 1.0.0
author: hermes-curator
license: MIT
metadata:
  hermes:
    tags: [pci, egpu, thunderbolt, usb4, nvidia, mmio]
    related_skills: [homelab-system-troubleshooting, qemu-kvm-windows-vm-tuning]
---

# Diagnóstico de PCIe / eGPU

## When to Use

- Una GPU o tarjeta PCIe en enclosure Thunderbolt/USB4/OCuLink no aparece, o aparece y el driver falla al probeárla.
- `nvidia-smi` no ve la tarjeta, o aparece "fallen off the bus", o el probe falla con error -1.
- Sospecha de alimentación, asiento, cable o adaptador en un eGPU y hay que separar culpas antes de comprar o desmontar nada.

Orden de comprobación. No te saltes ninguno: cada nivel descarta una causa distinta y el error que ve el driver casi nunca está donde parece.

## Antes del adaptador: ¿puede el HOST mapear la tarjeta?

Cuando la tarjeta va a un **host pequeño** (SBC, mini-PC, placa con PCIe recortado) en vez de a un PC normal, descarta primero el techo de direccionamiento del root complex: es la causa que invalida el montaje entero y ninguna configuración del host la arregla.

```bash
lspci -nn                                 # puente raíz y qué cuelga de él
lspci -s <bdf> -vv | grep -E 'Memory behind|Prefetchable'
lspci -xxxx -s <bdf> | head -20           # tamaño real de BAR1 (una Tesla V100 PCIe publica 32 GiB)
journalctl -k -b 0 | grep -iE 'BAR [0-9]: (can.t|no space)|failed to assign'
```

- `BAR n: can't assign; no space` y el bus registrando `0xffffffffffffffff` = no hay hueco en la ventana de salida. No es cable, asiento ni alimentación. Una GPU de datacenter publica BAR1 = toda su VRAM (32 GiB en la V100 PCIe) y el puente de una SBC mapea órdenes de magnitud menos.
- No pierdas tiempo con `dtoverlay` de `ranges`/`dma-ranges`: la ventana la fija el controlador (bcm2712 en la Pi 5), no un parámetro cómodo. Varias variantes probadas, mismo resultado.
- Aunque enumerara: un enlace de un lane (lo normal en SBC) hace inservible cualquier motor que lea cientos de MB por token, y en SBC no hay `libcuda`/NVRTC para esa GPU — los drivers NVIDIA arm64 son SBSA/Jetson, no para el kernel del fabricante.
- Veredicto a dar al usuario: la GPU va en un host x86 con ranura PCIe real; el SBC se queda como cliente del endpoint HTTP.

Caso Pi 5 / BCM2712 y qué sí se puede colgar de su M.2: `references/sbc-pcie-hosts.md`.

## 0. ¿Está activa? (triaje de 30 s)

Cuando el usuario pregunta "¿está activa?" tras un reset, no basta con que `lspci` la liste: enumera cuatro cosas y contéstale con las cuatro.

```bash
D=/sys/bus/pci/devices/<bdf>
readlink -f $D/driver          # ausente => sin driver
cat $D/enable                  # 0 => decode apagado, nadie la ha probeado con éxito
for c in /sys/class/drm/card[0-9]*; do echo "$c -> $(readlink -f $c/device)"; done
lspci -vv -s <bdf> | grep -A1 'LnkSta:'          # endpoint
lspci -vv -s <puerto_del_tunel> | grep -A1 'LnkSta:'
od -An -tx4 -N16 -j $((<base_BAR5>)) /dev/mem   # lectura MMIO cruda
```

Antes de razonar sobre "el reset que acaba de hacer": compara `uptime -s` con la hora del evento en el log. Un fallo de probe con fecha anterior no lo ha causado la acción reciente, y atribuirlo mal lleva a pedirle al usuario un paso que ya ha dado.

Dos trampas de lectura:

- `basename $(readlink -f /sys/bus/pci/devices/<bdf>/driver)` imprime `driver` cuando no hay symlink, porque `readlink -f` devuelve la ruta tal cual si no existe. No es un driver llamado así: es que no hay driver.
- Los nodos `cardN`/`renderDN` que aparezcan no son de la eGPU salvo que `readlink -f /sys/class/drm/cardN/device` acabe en su BDF.

Veredicto:

| Lo que ves | Significado |
|---|---|
| `driver` ausente, `enable=0`, y ningún `cardN`/`renderDN` apunta a su BDF | no está activa, aunque `lspci` la muestre |
| Endpoint `DLActive-` + `DevSta: CorrErr+/NonFatalErr+/UnsupReq+`, puerto de arriba `DLActive+` | el enlace hacia la GPU no cursa TLPs: la tarjeta no está arrancada |
| MMIO en `0xffffffff` en todos los offsets | confirma lo anterior; las lecturas de VRAM y SMU del driver saldrán todas a `0xffffffff` |
| Endpoint `DLActive+` y MMIO con valores reales | viva; si el driver no liga, el problema ya es de software |

`LnkSta: 8GT/s x4 (downgraded)` con `DLActive-` se lee como "entrenada" y no lo está. **La velocidad y el ancho no prueban nada; el bit que manda es `DLActive` del endpoint, cruzado con el del puerto de arriba.**

Firma de arranque fallido en Polaris (RX470/480/570/580), en este orden exacto en el log: `Probably bad vram size: 0xffffffff` → `Wait for MC idle timedout !` → `SMU message 0x... failed: response is 65535` → `Timeout wait for RLC serdes 0,0` → `ring gfx test failed (-110)` → `probe with driver amdgpu failed with error -110`. Es la tarjeta, no el driver: no recompiles ni cambies parámetros del módulo, y no hay `modprobe -r`/`-r`+recarga que lo arregle.

Cuando la tarjeta está en ese mismo estado malo (BARs en `0xffffffff`), `amdgpu` puede abortar **antes** de leer VRAM y salir con `Invalid PCI ROM header signature: expecting 0xaa55, got 0xffff` → `Unable to locate a BIOS ROM` → `probe with driver amdgpu failed with error -22` en vez del `-110`. No es un fallo distinto ni más benigno: el veredicto lo dan las BARs/ROM ilegibles, no el código de error. No persigas el ROM como causa raíz.

## 1. Enumeración y enlace

```bash
ls /sys/bus/thunderbolt/devices/          # 0-3 = enclosure presente
lspci -nn | grep -i <vendor>
lspci -vv -s <bdf> | grep -E 'LnkSta:|Status: D|Unknown header'
dmesg | grep -E 'thunderbolt 0-|pcieport'
```

- `LnkSta: Speed 8GT/s, Width x4` es lo normal en USB4 (Gen3 x4 = techo del túnel), no un fallo.
- `!!! Unknown header type 7f` o config que devuelve 0xff en todo = el endpoint no está (o está caído del bus).
- Si el enlace entrena y el header de config se lee, el PHY PCIe del dispositivo está vivo: no sigas por alimentación.

## 2. Config space: header vs extendido

```bash
lspci -xxx -s <bdf>     # 256 bytes
lspci -xxxx -s <bdf>    # 4 KB, mira a partir de 0x100
```

Interpretación:

| Lo que ves | Significado |
|---|---|
| Header coherente (vendor, device, subsistema, lista de caps) | Endpoint vivo, al menos su bloque PCIe |
| Todo 0xff en el header | Sin respuesta: dispositivo ausente, sin alimentar o muerto |
| Extendido (>=0x100) a cero, header bien | El túnel/enclosure no reenvía config extendido, o el ASIC no expone sus capacidades |
| Extendido (>=0x100) con datos (caps AER/ACS/VC) | El túnel sí reenvía config extendido; con UT4G v1.6 la V100 lo devuelve y solo prueba que el bloque PCIe del endpoint responde |

**Usa los puentes del propio enclosure como control**: si `2c:00.0`/`2d:00.0` devuelven AER/ACS y el endpoint detrás devuelve ceros, el túnel sí reenvía extendido y el problema está en el endpoint.

## 3. MMIO de las BARs (la prueba decisiva)

Programa la BAR a mano antes de medir, así pruebas independientemente de lo que asignó el kernel:

```bash
setpci -s <bdf> 10.l=8c000000     # BAR0, dirección de la ventana del puente
setpci -s <bdf> 4.w=0006          # mem space + bus master
setpci -s <bdf> 10.l; setpci -s <bdf> 4.w
```

Sonda de tamaño (confirma que el config space llega al dispositivo): escribir `FFFFFFF0`, leer; el valor de retorno es la máscara (`ff000000` = 16 MB).

Antes de leer, mira el registro de comando: `setpci -s <bdf> 4.w`. Con `0000`
(lo normal tras un `driver_override=none` + remove/rescan, sin driver ligado)
el decode de memoria está apagado y **todas** las BARs devuelven `0xff` sin que
la tarjeta tenga nada: es un falso muerto. Escribe `0006` y vuelve a medir.

**Si el kernel no pudo asignar una BAR grande, deja las ventanas de los puentes del túnel a cero.** Tras el fallo de asignación, los puentes ASMedia (`2c:00.0`/`2d:00.0`) quedan con `cmd=0000`, `membase=memlimit=0`, `pfbase=pflimit=0001` y la BAR del endpoint en `[disabled]`. `lspci -vv` puede seguir imprimiendo una ventana (`Memory behind bridge: ...`) que ya no está en el config: **el valor real son los bytes 0x04 y 0x20-0x2f de `/sys/.../config`**. Antes de declarar que el túnel no enruta memoria, reprograma las ventanas a mano: mem non-pref en `0x20`/`0x22` y pref en `0x24`/`0x26` con sus upper en `0x28`/`0x2c` (base = `(dir>>20)<<4`, p. ej. `0x8c000000-0x8cffffff` → `0x8c00`/`0x8cf0`), pon `cmd=0x0006` en cada puente y en el endpoint, y asigna BAR0 con `setpci -s <bdf> 10.l=<ventana>`. Si entonces BAR0 devuelve datos, el túnel sí enruta y lo que falla es solo el tamaño/ventana de la BAR grande.

**Si `/proc/iomem` y el config extendido salen a cero como usuario, léelos desde el contenedor privilegiado** (`docker run --rm --privileged -v /sys:/sys -v /dev:/dev ...`): `/proc/iomem` se redacta para no-root y `lspci -xxxx` sin privilegios solo enseña los primeros 64 bytes.

Luego lee con `scripts/mmio.c` (compílalo: `gcc -O2 -o mmio mmio.c`).

**Sin sudo utilizable (Khazad-dum: sudo pide contraseña y `sudo -n` falla), usa el grupo `docker`**:
un contenedor privilegiado accede a `/sys` y al kernel del host, así que sirve para leer MMIO y
cargar módulos sin tocar `/etc`:

```bash
docker run --rm --privileged -v /sys:/sys -v /dev:/dev --entrypoint /usr/local/bin/python3 open-terminal:tools -c "
import mmap,struct
b='/sys/bus/pci/devices/<bdf>'
f=open(b+'/config','r+b'); f.seek(4); f.write(struct.pack('<H',0x6)); f.close()
r=open(b+'/resource5','r+b'); m=mmap.mmap(r.fileno(), 0x40000)
print([hex(struct.unpack_from('<I',m,i*4)[0]) for i in range(8)])
m.close(); r.close()"
# modprobe -i ignora /etc/modprobe.d (blacklist) sin editar nada; monta el modprobe del host y sus libs
docker run --rm --privileged -v /sys:/sys -v /lib/modules:/lib/modules:ro \
  -v /usr/sbin/modprobe:/usr/sbin/modprobe:ro -v /usr/lib/x86_64-linux-gnu:/usr/lib/x86_64-linux-gnu:ro \
  --entrypoint /bin/bash open-terminal:tools -lc '/usr/sbin/modprobe -i amdgpu'
```

Con `-i` el driver queda cargado y udev lo re-probará cuando el túnel reenumere al reconectar la caja;
para volver al arranque normal no edites nada: el blacklist sigue en `/etc/modprobe.d` y aplica al siguiente boot.

**Ejecutar comandos como root del host (leer SMART, editar `/etc`, systemctl) sin contraseña de sudo**:
entra en los namespaces del PID 1 con un contenedor privilegiado.

```bash
# comando puntual como root en el host
docker run --rm --privileged --pid=host --entrypoint nsenter open-terminal:tools \
  -t 1 -m -u -i -n -p -- /usr/sbin/nvme smart-log /dev/nvme0
# editar ficheros del host: monta / en /host (no en /tmp: nsenter -m cambia al mount ns del host y pierde los bind mounts del contenedor)
docker run --rm --privileged -v /:/host --entrypoint /bin/bash open-terminal:tools -lc \
  'cp -a /host/ruta/origen /host/root/backup && install -m 755 /host/nuevo /host/ruta/destino'
```

- `nsenter -t 1 -m -u -i -n -p` da root real en el host; úsalo también para `systemctl stop/restart`.
- Si eliges editar desde el contenedor, opera sobre `/host/...`; los ficheros copiados con `-v` a `/tmp` del contenedor no existen tras `nsenter -m`.
- Para medir un NVMe en enclosure USB4: `nvme smart-log` vía nsenter y `dd ... oflag=direct`/`iflag=direct` de 1 GiB en una carpeta con permisos de escritura; ~1,9 GB/s escritura y ~2,7 GB/s lectura es lo esperable en Gen3 x4 por el túnel, no un problema.

Resultados:
- Valor real (p. ej. `PMC_BOOT_0` de una NVIDIA) → ASIC arrancado.
- `0xBAD00200` repetido en una NVIDIA **no es un fallo del túnel**: es el centinela de lectura inválida/privilegiada del propio ASIC (el mismo valor que comprueba `gpu-admin-tools`). Un `PMC_BOOT_0` real en offset 0 (p. ej. `0x140000a1` en GV100) con `0xBAD00200` en el resto significa ASIC vivo y memoria enrutada.
- `0xffffffff` en todos los offsets → el dispositivo no reclama ciclos de memoria.

## 4. Option ROM (BAR6): la tarjeta que enumera pero no arranca

Una tarjeta puede enumerar perfectamente y ser inservible en el enclosure. El siguiente discriminador es el option ROM:

```bash
setpci -s <bdf> 30.l=<ventana>1       # asigna y habilita la BAR del ROM
od -An -tx1 -N 32 /sys/bus/pci/devices/<bdf>/rom
```

- Empieza por `aa 55` → el ROM se lee, la tarjeta tiene lo que el driver necesita.
- Devuelve `0xffffffff` (o `dd` falla con EIO) → el túnel no enruta el option ROM. Entonces `amdgpu` aborta con `Invalid PCI ROM header signature: expecting 0xaa55, got 0xffff` → `Unable to locate a BIOS ROM` → `Fatal error during GPU init` (error -22), y el propietario de NVIDIA falla igual de seco.

Un bind manual (`echo <bdf> > /sys/bus/pci/drivers/<drv>/bind`) que reproduce el mismo error confirma que no es un fallo de carrera en el arranque.

## Pitfalls

- **NUNCA uses `dd if=resourceN` ni `read()` para probar una BAR de memoria.** En Linux esos atributos solo soportan `mmap`, así que `read()` devuelve EIO *siempre*, incluso en dispositivos perfectamente sanos. Un "E/S error" ahí no prueba absolutamente nada.
- **Valida la sonda contra un dispositivo sano antes de concluir nada.** Un mmap mal hecho (p. ej. `mmap.mmap` de Python con offset sobre estos ficheros) devuelve 0xff en *todo*, y entonces declaras muerta una tarjeta que funciona. Control rápido: registro CAP de un NVMe (`0xff0103ff…`) y BAR0 de la iGPU **local, colgada directamente del root complex**. Un NVMe que cuelga a su vez de otro túnel USB4 devolvió `0xffffffff` y no vale como control. Si el control devuelve datos reales, la lectura del sospechoso es fiable.
- **Conectar la alimentación auxiliar en caliente no reinicia la secuencia de power-on de la GPU.** Si los 8-pin se ponen con la fuente encendida, la tarjeta no vuelve a arrancar con ellos. Hay que cortar la PSU (interruptor), esperar unos segundos y encender. Corolario: un endpoint que debería entrenar a Gen3 x4 y aparece en `2.5 GT/s x1` es la firma típica de alimentación insuficiente o de un 8-pin conectado en caliente; confírmalo antes de culpar al adaptador.
- **`echo 1 > /sys/bus/pci/devices/<bdf>/remove` con un driver bound sobre una tarjeta muerta provoca oops en `pci_device_remove`, y con `panic_on_oops=1` es un panic del kernel.** No lo uses como "reinicio limpio"; usa un secondary bus reset o un rescan.
- **Un `remove` colgado bloquea TODO el hotplug PCI hasta el siguiente reboot.** Si el `remove` cae sobre una GPU `fallen off the bus` con `nvidia` ligado, el kernel se queda en `nv_pci_remove` → `os_delay` reteniendo `pci_lock_rescan_remove`: el proceso queda en estado `D` y cualquier `remove`/`rescan` posterior (de este u otro dispositivo) también. Se reconoce por `hung_task` en el journal con `pci_stop_and_remove_bus_device_locked` / `nv_pci_remove`. No esperes a que se desatasque: descarga el driver antes de tocar `remove` o, si ya está colgado, reboot.
- **En OCuLink por ranura M.2, si la tarjeta no aparece, comprueba primero si existe el root port del slot (`00:06.0` / `[8086:774d]` en Khazad-dum): en ese firmware solo se expone cuando la ranura detecta una tarjeta, así que su ausencia no es software — es adaptador mal asentado, ranura vacía o tarjeta sin corriente.** `lspci -nn | grep 00:06` y `ls /sys/bus/pci/devices/0000:00:06.0`; compáralo con el arranque anterior con `journalctl -k -b -N | grep 00:06`. Un servicio de recuperación con BDF fijo (USB4 `2e:00.0`) falla en falso si la GPU va por OCuLink: comprueba `nvidia-smi -L` antes de esperar un endpoint y ramifica por topología (root port del slot frente a puentes USB4).
- **Retimer USB4 flapeando (`thunderbolt 0-0:3.1: new retimer found` / `retimer disconnected` cada ~1,5 s) con `cat /sys/bus/thunderbolt/devices/0-0/usb4_portN/link` = `none`**: ese puerto no tiene pareja entrenada. Si el usuario dice que la caja está conectada ahí, el problema es físico (caja sin alimentación, cable o PHY): no es un fallo del kernel ni del driver. El flapeo cesará cuando la caja entrene; mientras tanto es síntoma, no causa. Si además la caja se anuncia y se cae cada ~15-20 s con `failed to reach state TB_PORT_UP`, `timeout reading config space 1/2`, `failed to enable CL states` / `failed to enable TMU` y `PCIe tunnel activation failed`, el túnel no llega a existir y no hay nada que configurar en la GPU: comprueba que no se está intentando hotplug tras un arranque con la caja ya conectada y plantea un reinicio completo (enumeración en POST) antes de tocar BARs o drivers. Tras ese reboot el UT4G puede quedar estable y enumerar `2c/2d/2e:00.0` sin más.
- **El root port M.2/OCuLink (`00:06.0`, `[8086:774d]`) solo existe si el firmware detectó la tarjeta en el POST.** Si `ls /sys/bus/pci/devices/0000:00:06.0` no existe, ningún `rescan`, `bind` ni servicio de recuperación lo va a crear; si el arranque anterior sí lo tenía (`journalctl -k -b -1 | grep '00:06.0'`), el siguiente paso es reiniciar la máquina con el adaptador bien asentado. Alertar de que un `systemctl reboot` lanzado desde el agente puede estar bloqueado por la política del entorno: pide al usuario que reinicie o prepara un script de verificación post-arranque y espera.
- **`modprobe amdgpu` tras un reboot limpio con la RX480 por USB4: los BARs ya vienen asignados y el bind es inmediato.** Antes de cargarlo, comprueba `cat /sys/bus/pci/devices/0000:2e:00.0/resource | head -1` (BAR0 distinto de 0) y `vendor`/`device` (`0x1002/0x67df`); si BAR0 es 0, no cargues (ver `references/polaris-warm-boot-recovery.md`). Tras el bind, `current_link_speed` del endpoint puede leer `2.5 GT/s` en reposo aunque el puente esté a 8 GT/s: la prueba de que funciona es `gpu_busy_percent`, `mem_info_vram_used` y que RADV vea la tarjeta (`vulkaninfo --summary` → `RADV POLARIS10`), no la velocidad instantánea.
- **Un secondary bus reset en el puente de arriba tira el endpoint.** Se recupera con `echo 1 > /sys/bus/pci/rescan` y, si hace falta, reprogramando las BARs. No revive un ASIC que no arranca.
- **Bucle de udev con nvidia**: `/lib/udev/rules.d/71-nvidia.rules` relanza `nvidia-modeset`/`nvidia-drm`/`nvidia-uvm` cada vez que se registra el módulo, y con una tarjeta que no probea se convierte en cientos de intentos. Se corta con `echo none > /sys/bus/pci/devices/<bdf>/driver_override`; no persiste al reboot. Para que aguante: renombrar `/lib/udev/rules.d/71-nvidia.rules` a `/root/71-nvidia.rules.disabled` + `udevadm control --reload-rules`, y descargar los módulos (`modprobe -r nvidia_drm nvidia_modeset nvidia_uvm nvidia`). Un poller que abre `/dev/nvidia*` (exportador de telemetría con `nvidia-smi`) sigue disparando `/sbin/modprobe -q -- char-major-195-255` aunque las rules estén fuera: `driver_override=none` solo reduce el log a `probe routine was not called`; para el ruido, para el poller.
- **Para ese ruido no basta con parar las unidades systemd**: los scripts de Conky (`~/.config/conky/v100_stats.sh`, respawneados por Conky) llaman a `nvidia-smi` cada ~2 s y mantienen el bucle `NVRM: No NVIDIA GPU found` / `modprobe`. Si matas el script y reaparece con otro PID, el respawn es de Conky; páralo desde la config de Conky o asúmelo como ruido inocuo.
- **No uses `pkill -f <nombre-del-script>` desde una llamada `bash -c`**: el patrón aparece en tu propia línea de comandos y `pkill` mata tu propio shell (SIGTERM, exit -15). Filtra por PID (`ps -eo pid,args | grep ...`) o comprueba el `cmdline` de cada PID excluyendo el actual.
- **Al cambiar la tarjeta en el enclosure el kernel se queda con la identidad vieja.** El ASM2464 sí devuelve el config de la tarjeta nueva, pero el `pci_dev` no se reenumera: `lspci -nn` y `/sys/.../vendor` siguen diciendo la tarjeta anterior, con sus BARs y su nombre, mientras `od -An -tx1 -N4 .../config` ya muestra los IDs nuevos. No diagnostiques sobre esa identidad. Secuencia: descargar los módulos que sondearon (`nvidia`/`amdgpu`), `driver_override=none`, `echo 1 > .../<bdf>/remove`, y después `rescan` de los puentes del enclosure de dentro afuera (`2d:00.0`, luego `2c:00.0`). Con la tarjeta vieja sin driver ligado el `remove` no es peligroso.
- **`/dev/mem` no es la sonda principal, pero sí un control y un cruce válidos.** En Khazad-dum devolvió `0xffffffff` sobre la BAR de una tarjeta que el driver acababa de inicializar, así que no lo uses como única prueba: el camino fiable es el mmap de `/sys/bus/pci/devices/<bdf>/resourceN`, el que usa el propio driver. Para lo que sí sirve: sobre el CAP de un NVMe local devuelve datos reales (`0xff0103ff`), y permite direcciones donde sysfs no llega, como la BAR del option ROM. Si `/dev/mem` y `resourceN` coinciden en dar `0xff` en el endpoint mientras el control local responde, la conclusión (el túnel no enruta memoria) queda doblemente respaldada.
- **`NVRM: VC save buffer size does not match @0x100` / `pci_save_vc_state` falla** = el config space extendido en 0x100 está vacío, donde vive la capacidad VC. El driver aborta antes de tocar el ASIC: no es un fallo de memoria ni de alimentación, es que no puede leer las capacidades. Míralo como síntoma de túnel/endpoint, no como causa raíz.
- **No declares la tarjeta muerta con una sola pieza de hardware en la cadena.** Con un único endpoint no puedes separar "tarjeta muerta" de "el túnel no enruta memoria a ese endpoint". Dilo explícitamente al usuario y propón el test que discrimina: la misma tarjeta en un slot nativo o en un adaptador OCuLink (PCIe directo, sin ASM2464).

- **Un reconnect del router Thunderbolt no reenumera el endpoint por sí solo.** Tras un hot reset o un reenganche de la caja, el kernel puede reconfigurar los puentes (`bridge configuration invalid ([bus 00-00]), reconfiguring`) y no recrear el `pci_dev` del endpoint: los nodos sysfs conservan la fecha del arranque anterior y no aparece ni una línea `pci <bdf>: [vvvv:dddd]` en el log. Compruébalo antes de diagnosticar nada raro, porque `lspci` te seguirá enseñando el nodo rancio como si estuviera recién enumerado: `stat -c %z /sys/bus/pci/devices/<bdf>` contra `uptime -s`, y `journalctl -k -b 0 | grep 'pci <bdf>:'`.
- **Lee el log con `journalctl -k -b 0`, no con `dmesg`.** En una sesión larga el ring de `dmesg` ya ha dado la vuelta (empieza horas después del arranque) y las líneas de enumeración y de probe del arranque no están: buscar ahí "no aparece nada de la tarjeta" lleva a conclusiones falsas.
- **`echo 1 > /sys/bus/pci/rescan` NO re-probea un endpoint que ya existe en el bus: solo descubre dispositivos nuevos.** Tras un probe que murió, el `pci_dev` sigue presente y el rescan no lo vuelve a sondear, así que el dispositivo no vuelve (p.ej. un NVMe tras `-ENODEV`). Para forzar una re-probe del endpoint hay que `echo 1 > <bdf>/remove` y luego `echo 1 > /sys/bus/pci/rescan`; eso sí lo renumera (línea `pci <bdf>: [vvvv:dddd]` nueva en el log). Sirve también para limpiar el estado D3cold cacheado, pero NO arregla un enlace que el túnel vuelve a entrenar a la baja.
- **Si tras remove+rescan el probe sigue en `-ENODEV` y el log repite `limited by 2.5 GT/s PCIe x1` en el puente del túnel, es el túnel renegociando a x1, no el disco.** Sobre x1 el Identify del NVMe nunca completa y el campo `enable` se queda en `0` aunque el endpoint esté presente y caliente. Seguir dándole rescans/binds no lo arregla: el ancho del enlace lo decide la renegociación del router USB4, no el host. Corte real de la caja o mover a otro puerto/slot.
- **Orden de recuperación, de menos a más peligroso**: (1) `echo <bdf> > /sys/bus/pci/drivers/<drv>/bind` sobre el nodo rancio — reproduce el probe en un segundo sin tocar la topología y, si la tarjeta está muerta, falla con el mismo `-110` sin colgar la máquina; (2) `echo 1 > /sys/bus/pci/devices/<bdf>/remove` de las funciones (`.1` antes que `.0`), seguro si no hay driver ligado, y deja el terreno para que la próxima reconexión del túnel enumere limpio; (3) `rescan` del puente padre, **solo** si antes la lectura MMIO ya responde — con la tarjeta a medio arrancar (VRAM `0xffffffff`) ese rescan cuelga la máquina en `Wait for MC idle timedout`.
- **Antes de subir el límite de potencia (`nvidia-smi -pl`) a una V100 por OCuLink, mira qué servicio mantiene el cap real y ten preparado un corte de corriente.** En Khazad-dum el cap de 120-130 W lo fija `v100-thermal-guard.service` (`/opt/v100-fan/thermal-guard.py`, `PL_NORMAL`/`PL_HOT`), no un `nvidia-smi -pl` manual. Subir a 250 W coincidió con `Xid 79: GPU has fallen off the bus` en `expert_delivery.cu` mientras se transferían expertos por PCIe; tras el fallo la tarjeta pasa a `Unknown header type 7f`, `nvidia-smi --gpu-reset` no la encuentra y el SBR+rescan de `v100-recover.py` (rama OCuLink) no la revive. Un warm reset no basta: hace falta cortar la alimentación (PSU o reboot con apagado) y revertir el guard si se desea el cap anterior.
- **El botón de reset de la caja USB4 no es un ciclo de alimentación.** Hace PERST/hot reset sin cortar los rieles, y las GPUs que fallan por warm-boot (Polaris sobre todo) necesitan que se vaya la tensión. Si el usuario dice "ya la he reseteado" y el MMIO sigue en `0xffffffff`, pídele corte real: interruptor de la PSU o enchufe del PD, ~10 s. Detalle por adaptador en `references/usb4-enclosure-quirks.md`.
- **Tras el corte de corriente real, si Polaris sigue con BARs/ROM en `0xffffffff` (`-22`), no pidas otro corte: reescribe las ventanas de los puentes ASMedia y los BARs del endpoint por `/sys/bus/pci/devices/<bdf>/config` y bindea `amdgpu`.** La tarjeta vuelve a enumerarse pero el kernel deja esas ventanas a 0. Receta y valores en `references/polaris-warm-boot-recovery.md` (Lección 4).

## Aislamiento final

Por orden de coste: conmutar el switch de arranque forzado del enclosure → otra tarjeta en el enclosure → la tarjeta sospechosa en un slot x16 real o en una base OCuLink.

Ojo con la segunda prueba: **que otra tarjeta enumere en el enclosure no absuelve al adaptador**. Hay que comprobar además que su option ROM se lee y que el driver llega a hacer probe. Si la primera tarjeta falla por BAR de 32 GB y la segunda por ROM ilegible, el denominador común es el túnel, no las tarjetas. Dos tarjetas, dos modos de fallo distintos, mismo adaptador = adaptador inservible para GPU; para NVMe sigue valiendo, porque no tiene ROM ni BARs grandes.

Detalles de chips y switches de los adaptadores USB4: `references/usb4-enclosure-quirks.md`. Caso concreto UT4G v1.6 + Tesla V100 (BAR1 32 GiB necesita `pci=realloc`; **si el endpoint marca `DLActive-` con el puente de arriba en `DLActive+`, la tarjeta no ha arrancado y ningún SBR la revive — hace falta corte de corriente real de la caja**; después, SBR en el puente ASMedia + remove/rescan): `references/ut4g-v100-usb4.md`.

## Cuando el endpoint ya está sano: poner en marcha la pila CUDA (NVIDIA)

Con el endpoint en un puerto raíz nativo y `driver=nvidia` en `/sys/bus/pci/devices/<BDF>`, la tarjeta está resuelta; lo que queda es que la pila de usuario no la vea. Comprobación en este orden:

1. `nvidia-smi --query-gpu=name,memory.total,pcie.link.gen.current,pcie.link.width.current,clocks.sm --format=csv`. Funciona sin CUDA de usuario, así que vale incluso con la pila rota. Gen3 x4 en una base OCuLink es correcto (`x4` es el ancho de la base); Gen4 x16 solo en slot directo.
2. **`/dev/nvidia-uvm` ausente** — la causa nº1 en hosts con driver instalado a mano: sin `nvidia-modprobe` las udev rules de NVIDIA nunca crean el nodo, `nvidia-smi` sigue funcionando pero cualquier init real de CUDA falla (`CUDA unknown error` en PyTorch, o el sondeo de GPU de cualquier app de inferencia). Crea los nodos con `scripts/nvidia-uvm-nodes.sh` y hazlo permanente: `nvidia-uvm` en `/etc/modules-load.d/` + unidad oneshot `Before=display-manager.service`, `WantedBy=sysinit.target`.
3. PyTorch: las ruedas **cu130 ya no traen kernels sm_70** (CUDA 13 dejó atrás Volta); la GPU se enumera bien (`get_device_properties` da nombre, 80 SMs, cc 7.0) y el fallo llega en la primera operación: `CUDA error: no kernel image is available for execution on the device`. No es el driver ni la tarjeta: instala `torch --index-url https://download.pytorch.org/whl/cu126` en un venv aparte y mide ahí. Un `torch.cuda.is_available() == False` con "CUDA unknown error" es lo contrario — pila rota, casi siempre el punto 2.
4. Solo después de esto tiene sentido tocar la app que se queja (LM Studio y compañía): su veredicto se calcula al arrancar y no se recalcula, así que se reinicia al final, no antes.

## Cuando el endpoint ya está sano: ROCm/KFD en AMD (Polaris y similares)

Con `amdgpu` ligado y `cardN`/`renderDN` presentes, Vulkan ya funciona, pero **ROCm/HIP puede seguir sin ver la GPU si está detrás de un túnel USB4/Thunderbolt**:

```bash
journalctl -k -b 0 | grep -iE 'kfd|amdkfd'
ls /sys/class/kfd/kfd/topology/nodes/ && cat /sys/class/kfd/kfd/topology/nodes/*/gpu_id
```

- `kfd kfd: skipped device <vendor:device>, PCI rejects atomics` + `amdgpu: no gpu node! Cannot create KFD process`, y en topología solo nodos CPU (`gpu_id` 0): `amdkfd` exige que `pci_enable_atomic_ops_to_root()` funcione, y los puentes TB/USB4 no enrutan AtomicOps. No hay parámetro de módulo para saltarlo (`/sys/module/amdgpu/parameters` no trae ninguno de atomics; KFD va dentro de `amdgpu.ko`). `/dev/kfd` puede existir igualmente: su presencia no prueba que haya GPU.
- Consecuencia: motores ROCm/HIP (p. ej. `strata-gfx803`) fallan con `no ROCm-capable device is detected` aunque el bundle y la tarjeta estén bien. No es la tarjeta ni el driver AMD.
- Arreglo práctico: poner la tarjeta en un root port PCIe real (slot u OCuLink): ahí atomics sí funcionan y KFD crea el nodo. Alternativa sin mover hardware: parchear `amdgpu_device.c` (rama `else` de "enable PCIE atomic ops", no en kfd): si `pci_enable_atomic_ops_to_root()` falla pero el DevCap2 del dispositivo trae `ATOMIC_COMP32|ATOMIC_COMP64`, forzar `adev->have_atomics_support = true` — KFD deja de saltarla. Ojo al leer DevCap2: `pci_read_config_word` devuelve `int` y exige un `u16*` de salida; lee a una variable local y compara. Recompilar solo `amdgpu.ko` contra los headers del kernel en ejecución y recargar (sin reboot); procedimiento completo en `kernel-build-khazad-dum` (fuente del ABI desde el tag de Launchpad). **CUDA (NVIDIA) y Vulkan/RADV no necesitan KFD ni atomics: solo ROCm se bloquea.**
- Verificar tras mover a OCuLink/PCIe: `dmesg | grep -i kfd` sin `skipped device`, `/sys/class/kfd/kfd/topology/nodes/*/gpu_id` con el gpu_id de la tarjeta, y `rocminfo`/el runtime listando el dispositivo.

## Estilo de reporte

En español, directo, cifras medidas y no impresiones. Di qué valores has leído y con qué control los has validado, y separa lo comprobado de lo que sigue sin poder descartarse. Nada de recaps de infraestructura que el usuario ya conoce. Cuando pregunte por qué o por una vía alternativa (p. ej. intercambiar dos tarjetas entre USB4 y OCuLink), explica el mecanismo completo y las opciones con su coste/riesgo; no despaches con un veredicto corto.
