# AMD GPU PCI Rescan Hard LOCKUP / freeze — RX 480 en caja USB4 (Khazad-dum)

## Sintoma

Freeze duro del escritorio: la maquina deja de responder, el journal corta
en seco y hay que resetear a mano. `freeze-watch` escribio su ultimo
snapshot 13 s antes, sin nada raro (load 3,1; temp 87 C; psio normal).

## Cadena real (medida 2026-11-07 23:11:22, boot af70a73a)

```
23:10:37 sudo[178155] COMMAND=/usr/bin/sh -c echo 1 > /sys/bus/pci/devices/0000:2e:00.0/...
23:10:39 amdgpu: Detected VRAM RAM=65535M, BAR=8192M        <- VRAM ilegible
23:10:40 amdgpu: Wait for MC idle timedout ! (x2)
23:10:40 amdgpu: ring gfx test failed (-110) / Fatal error during GPU init
23:10:40 WARNING amdgpu_irq.c:670 amdgpu_irq_put, CPU#4: sh/178161   (x12)
23:10:40 amdgpu: probe with driver amdgpu failed with error -110
23:11:22 sudo[193050] COMMAND=/usr/bin/sh -c echo 1 > /sys/bus/pci/devices/0000:2d:00.0/rescan
23:11:22 amdgpu: Detected VRAM RAM=65535M, BAR=8192M
23:11:22 amdgpu: Wait for MC idle timedout !        <- ULTIMA LINEA DEL KERNEL
```

226 ms dentro del probe la maquina se colgo. No hubo watchdog, no hubo
panic: el CPU quedo atascado en la lectura MMIO non-posted del registro de
memoria de la GPU. `RuntimeWatchdogSec` estaba en `off`, asi que el freeze
era permanente.

## Que NO funciona

- **Rescan del puente padre (`2d:00.0/rescan`)**: es el camino que colgo el
equipo. La guia anterior lo recomendaba como "seguro" — no lo es.
- **Rescan completo del bus**: mismo probe, ademas bloquea todas las CPUs.
- **Repetir el probe**: con VRAM=0xffffffff el resultado es siempre -110.
- Reinicio caliente: la tarjeta mantiene el estado de VRAM corrupto.

## Que si funciona

1. **Cold power cycle**: apagar del todo y cortar corriente (o apagar y
   encender la caja de la eGPU). El siguiente probe lee `VRAM RAM=8192M`
   y amdgpu engancha. Verificado en los boots ea8899ac y 207273f8.
2. **Desconectar el endpoint antes del reinicio** (`gpu-powercycle.sh`),
   para que el arranque siguiente lo enumere desde cero.
3. **No volver a probar en el mismo arranque**: si ya fallo, se espera al
   cold boot.

## Herramientas en el host

- `/usr/local/sbin/gpu-recovery.sh` — lee el veredicto del probe de este
  arranque (`journalctl -k -b 0`) y **se niega** si la VRAM salio 65535M o
  hubo probe fallido. Sin tocar PCI. Solo con `--force-directed-rescan`
  hace un unico rescan del puente padre, con `timeout 20`.
- `/usr/local/sbin/gpu-powercycle.sh` + `gpu-powercycle.service`
  (`Before=shutdown.target`, `WantedBy=shutdown.target`, oneshot, 20 s de
  timeout) — unbind + remove del endpoint y de su audio HDMI antes de
  apagar. Localiza la tarjeta por **vendor:device 1002:67df**; la version
  vieja usaba `0000:01:00.0`, que hoy es la Tesla V100 (10de:1db6).
- `RuntimeWatchdogSec=90s` en `/etc/systemd/system.conf` con `iTCO_wdt`:
  un cuelgue duro ahora se resuelve con reset de plataforma (~1 min) en
  vez de freeze permanente.

## Topologia (USB4, no OCuLink)

```
0000:2c:00.0  ASMedia USB4 bridge (upstream)   [1b21:2461]
  └── 0000:2d:00.0  downstream port
        └── 0000:2e:00.0  RX 480 (1002:67df)  <- el que falla
              └── 0000:2e:00.1  audio HDMI (1002:aaf0)
```

Durante la enumeracion temprana el enlace se anuncia como Gen1 x1
("2.000 Gb/s ... limited by 2.5 GT/s PCIe x1"); no es el problema: luego
queda en Gen3 x4. La iGPU Intel Arc Pro 130T lleva el display; la V100
esta en `01:00.0` (slot nativo).
