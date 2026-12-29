---
name: homelab-system-troubleshooting
description: "Use when Linux freezes, panics, or disks/GPUs fail."
version: 1.2.1
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [system, troubleshooting, kernel, gpu, pci, freeze, lockup, hardware, homelab]
    category: devops
    requires_toolsets: [terminal]
---

# Homelab System Troubleshooting

Diagnóstico y reparación de problemas de sistema Linux: congelaciones de sesión,
hard LOCKUPs de kernel, fallos de GPU, bus PCI, hardware en arranque, discos y
red. Detalle largo en `references/`; aquí disparadores, comandos y trampas.

## Disparadores → referencia
- Panic kernel/reinicio inexplicable: `kernel-panic-postmortem.md` (pstore en `/var/lib/systemd/pstore/<epoch>/`, no journalctl). FS dañado montado (-EIO, jbd2 en D): `offline-fsck-external-disk.md`. Firmware bloqueado (fwupd/LVFS, snap `firmware-updater`, UEFI dbx): `firmware-updates-fwupd.md`. Halt sin rastro (sin panic/pstore/vmcore, 0 D-tasks en freeze-watch): `silent-halt-no-panic.md` — kdump armed-and-silent, snapshot 15 s antes, rankear C-states/RAM/energía.
- Carcasa USB3 (bridge ASM/JMicron/Realtek) reinicia la máquina en bucle solo conectada: `nvme-usb-bridge-boot-loop.md` — identificar bridge con `udevadm` antes de tocar cmdline. NVMe por túnel USB4 tras reboot/hot-plug: misma ref, §Healthy-link — LnkSta 16 GT/s x4, AER 0, dd direct ≈2.4 GB/s escritura / ≈3.0 GB/s lectura en caja 40G.
- Tirones de escritorio desde arranque, load alto con CPU idle, `gjs`/`conky` en D-state `autofs_wait`, `nautilus` respawn: falta `/mnt/data` (NVMe USB4 falla probe D3cold→D0), automount fstab caduca cada 30 s. Misma ref, §USB4 box fails probe; §Boot-time race (pre-tunnel firmware vs reset router `thunderbolt`), recuperación caliente (quitar upstream bridge del túnel + rescan root port USB4), fix candidato `thunderbolt.host_reset=0` en GRUB (verificar tras reboot).
- Disco conectado que nunca monta (`mount: not found in /etc/fstab`, sin unidad automount, `df` muestra root en esa ruta): línea UUID + `fstab-automount-external-disk.md` — tras `daemon-reload` la unidad `.automount` NO arranca sola (`systemctl start`); cwd de shell dentro del mountpoint hace `umount` fallar "busy" con fuser vacío.
- Freeze sostenido sin panic, thermald en bucle start-limit-hit: `freeze-diagnosis.md` (5 pasos, thermald desktop-incompatible → enmascarar, cascada térmica medida). Freeze de sesión tras login / hard LOCKUP por watchdog.
- Disco SATA-HAT caído del bus (SError/BadCRC, `I/O error`, fs read-only) y a punto de `reboot`: `sata-phy-link-failure-recovery.md`. Warm reboot puede volver con enlace PCIe del HAT caído (`brcm-pcie ... link down`) y TODOS sus discos ausentes, sanos incluidos; recuperar uno puede costar el nodo hasta power cycle físico. No heredar "NCQ off" (`queue_depth=1`) de fe: ~6x IOPS aleatorios (4.3k → 27.4k QD32, secuencial igual) y los discos cayeron igual.
- Mover OS a segundo disco para liberar único slot M.2 / "clona y arranca de ahí": `os-clone-to-second-disk.md`. Nunca borrar/clonear antes de verificar datos del destino en otro sitio; `rsync -an --itemize-changes` dice si la copia ya existe.
- Disco/SSD sospechoso (velocidad degradada, SMART): `disk-health-check.md`. Nunca dd/fio raw a /dev/sdX no confirmado vacío — offset 0 destruye particiones y superblock. Disco USB con "I/O error", EXT4 `shutdown requested` o servicio en D-state: puede ser caída de bus USB: `usb-disk-bus-recovery.md` (rescan SCSI, remount por UUID) antes de declararlo muerto.
- GPU que falla init con timeouts; GPU muerta bajo inferencia (device lost, ring hang, re-probe amdgpu), o host que pinguea pero no sirve tras crash: clasificar muerto vs saturado ANTES de tocar red, journald persistente ANTES de reproducir — `amdgpu-gpu-stability.md`. Probe amdgpu/radeon/i915 (-110, -ENOMEM…). Hot-plug GPU. GPU crasheada a mitad de operación (device lost, D-state, contenedores inmatables, endpoints que listan modelos pero timeout). Conky sin stats de GPU tras crash (circuit breaker, reset manual): `conky-amdgpu-circuit-breaker-dstate.md`. Inferencia por lotes sobrecargando RX 480 → redirigir a Intel Arc.
- Nodo LAN (RPi/NUC) sale de red, `Down` en Swarm, recupera tras reboot: `node-drops-off-network.md` — `journalctl -b -1 | grep "network is unreachable"`, dhclient huérfano con la IP. Ethernet con NIC Intel `igc` (I225/I226): `ethernet-nic-flap-diagnosis.md`. Picos de latencia SOLO al gateway `.1` reproducibles desde otro host = router; cortes reales: `journalctl -k | grep 'NIC Link'`; `ethtool`/`lspci` con `pkexec` (sin root: `netlink error: Operation not permitted`).
- RAID0 con pérdida de datos, migración data-root Docker, limpieza mdadm/fstab, repropósito de disco. GlusterFS (health check, heal atascado, réplicas divergentes, réplica → distribute): `glusterfs-offline-brick-recovery.md` + `scripts/gv-healthcheck.sh <vol> <node>...`. IP errónea tras crear VMs QEMU/libvirt: bridge wizard de virt-manager cambió NM de estática a DHCP — `virt-manager-bridge-br0-dhcp-static-ip.md`. SD RPi/embebido que no arranca tras corte/update interrumpido (vfat corrupto, ext4 rootfs, firmware viejo, config.txt/cmdline.txt desajustados entre copias vfat/ext4 de /boot): `sd-card-boot-repair-raspberry-pi-embedded-linux.md`. FS que crece rápido (`df` subiendo GB/min) o servicio muere SIGSEGV/ENOSPC con archivo de datos inflándose: sección "Disk Filling Fast" — escritor con dos lecturas `stat`, no `du` completo.
- Hard freeze sin evidencia (journal cortado, pstore vacío, sin oops/MCE): `hard-freeze-forensics.md`. §0 primero: probar si murió la sesión del agente o la máquina (journal tail, sampler, `state.db` + SSE de `agent.log`). Si culpan a script/conky propio: §7b (DRM-client + git config + firma de freeze). §7c: RAPL solo root (sin root falla a 0 W en silencio). Kernel nuevo que congela → bajar: más viejo del pool, GRUB default, apt blindado (hold+pin); o quitar el nuevo dejando el en ejecución (metas hold, purge con dpkg, hang-watchdog): `kernel-rollback-apt-pin.md`. Inestabilidad que NO sea Docker/servicio (para Swarm: `docker-swarm-repair`).
## RPi: arranque fallido por volumen LVM/RAID muerto en fstab (CRITICAL)

> `rpi-boot-failure-from-a-dead-lvmraid-volume-in-fstab-critical.md`. RPi (o host
> systemd) puede colgarse indefinidamente al arrancar con volumen LVM/RAID muerto
> en fstab.

## SD Card Boot Repair (RPi / Linux embebido)

> `sd-card-boot-repair-raspberry-pi-embedded-linux.md`.

## Layer 0: aislamiento GPU vía ICD Vulkan (dual-GPU)

Con dos GPUs (iGPU Intel Arc + dGPU RX 480), procesos del host abren la misma GPU
por Vulkan → contención → "device lost from bus". Fix: host solo iGPU con
VK_ICD_FILENAMES; dGPU en exclusiva a un contenedor (ICD de la dGPU dentro). 5
sitios pueden fijar VK_ICD_FILENAMES (profile.d, bashrc, profile, environment.d,
servicio systemd) — TODOS deben cambiarse. Ollama: OLLAMA_IGPU_ENABLE=1 (descarta
iGPUs por defecto). Device mapping de contenedor con rutas directas /dev/dri/, no
symlinks by-path (cgroup de Docker no los sigue). Detalle:
`gpu-isolation-vulkan-icd-separation.md`.

## Pitfall: comprobar qué usa el hardware antes de deshabilitarlo

Antes de blacklistear driver, bind vfio-pci o quitar dispositivo PCI, comprobar
dependencias: contenedores con `--device /dev/dri` o `/dev/kfd`; cómputo
Vulkan/ROCm/OpenCL; salidas de display; sesión de escritorio (Wayland/Xorg).

```bash
docker inspect <container> --format '{{json .HostConfig.Devices}}'
lsof /dev/dri/renderD* /dev/kfd 2>/dev/null
cat /sys/class/drm/card*/device/boot_vga  # 1 = boot VGA
```

Deshabilitar driver del que depende un contenedor lo rompe en silencio. Si el
usuario dice que algo no se usa, créelo.

## Procedimiento de diagnóstico

> `diagnostic-procedure.md`. Sandbox de terminal del WebUI corre como
> `hermeswebui` y monta solo el workspace.

## Recuperación PCI (patrón seguro)

Tras warm boot fallido, remove + rescan dirigido puede recuperar la GPU.
**NUNCA rescan de todo el bus.** Xid 79 con enlace caído NO es este caso:
`current_link_width` 63/0x3f, `current_link_speed` `Unknown`, header `0x7f` o
`nvidia-smi` `No devices found` → no unbind/remove/reset sysfs ni SBR de root
port (se bloquean en D-state; unbind avisa usage count no cero); solo cold
reboot/power cycle. Ver `nvidia-gpu-riser-link-freeze.md`.

**V100 que cae del bus caliente sin Xid**: no es riser ni driver. Comprobar
refrigeración: sonda `:9101/temp` del host vista DESDE el Pi y firewall del host
para `9101/tcp`. El controlador del ventilador del Pi interpreta "sin telemetría"
como host muerto y deja duty mínimo/0; UFW bloqueando la sonda cose la GPU. Ver
skill `rpi-fan-control`.

### PELIGRO: `echo 1 > /sys/bus/pci/rescan`

Escanea TODOS los buses, bloquea todos los CPUs segundos, causa hard LOCKUPs que
congelan la sesión. **No usar.** Rescan dirigido al bridge padre.

### Seguro: rescan dirigido al bridge

```bash
# GPU 0000:2e:00.0 -> bridge padre 0000:2d:00.0 (class debe ser 0x060400)
cat /sys/bus/pci/devices/0000:2d:00.0/class
echo 1 > /sys/bus/pci/devices/0000:2e:00.0/remove
sleep 2
echo 1 > /sys/bus/pci/devices/0000:2d:00.0/rescan
# Fallback si el bridge no soporta rescan:
echo 1 > /sys/bus/pci/devices/0000:2d:00.0/pci_bus/0000:2e/rescan
sleep 3
sleep 5  # esperar bind del driver
```

### Salir pronto si el hardware está ausente

```bash
if ! lspci -s "2e:00.0" >/dev/null 2>&1; then
    echo "GPU not present — nothing to do."
    exit 0
fi
```

## Secciones con detalle en references/
- Config space 0xff (GPU en `lspci`, todo config 0xff): `config-space-0xff-hardware-not-responding.md`. GPU enumerada pero muerta (config space OK, BAR MMIO 0xffffffff): `gpu-enumerated-but-dead-config-space-ok-bar-mmio-0xffffffff.md`. Hot-plug GPU con udev: `hot-plug-gpu-recovery-with-udev.md`. Polaris Vulkan máx 3B (RX 480 gfx803): `polaris-vulkan-compute-model-size-limit-3b-max.md`. eGPU OCuLink PERST# reset: `oculink-egpu-perst-hardware-reset.md`. Arrow Lake iGPU i915→xe (Khazad-dum Arc Pro 130T/140T 8086:7d51): `intel-arrow-lake-igpu-gpu-hangs-con-i915-cambiar-a-xe.md`. ARL + xe TLB fence timeout (ARL-P 7.3.0-9 GuC 70.53.0): `arl-xe-tlb-invalidation-fence-timeout-y-freezes-duros-sin-traza.md`.
- Disk Filling Fast: `disk-filling-fast-find-the-runaway-writer-not-the-biggest-directory.md`. Known Hardware Quirks (warm boot Polaris): `known-hardware-quirks.md`. IO stall un solo disco (Khazad-dum UN SATA M.2 con /, /home, docker, `~/workspace` 107 GB): `io-stall-on-a-single-disk-recursive-grep-over-workspace.md`. DMAR "Access beyond MGAW" (IOMMU `intel_iommu=on iommu=pt`): `dmar-access-beyond-mgaw-kernel-panic-iommu-dma-fault.md`. Polaris "last message was failed": `amd-polaris-last-message-was-failed-pcie-communication-loss.md`. Ring comp_1.2.0 → Bad Page Map cross-GPU → freeze (cuarto patrón RX480, 2026-09-23): `ring-comp-120-timeout-cross-gpu-bad-page-map-system-freeze.md`. Watchdog v5.5 fuser D-state en GPU zombie (quinto patrón, 2026-09-23/24): `watchdog-v55-fuser-d-state-hang-on-zombie-gpu.md`. Watchdog v5.6 RADV_PERFTEST=sam + SBR + auto cold-reboot (sexto patrón, 2026-09-24): `watchdog-v56-radv-perftest-sam-root-cause-sbr-recovery-auto-cold-reboo.md`.
- App escritorio "no arranca" (fallos .desktop silenciosos): `desktop-app-doesnt-start-silent-desktop-failures.md`. apt flota (update-all.sh multi-host): `fleet-wide-apt-updates-across-homelab-hosts.md`. "apt-fast error" (paquete a medio configurar): `apt-fast-error-half-configured-package.md`. NVIDIA datacenter en riser (freeze enlace intermitente): `nvidia-datacenter-gpu-on-a-riser-intermittent-link-fail-freeze.md`.
## Checklist freeze de sesión

0. ¿Qué se congeló: sesión del agente o máquina? `journalctl --list-boots`, cola
   de cada boot, último bloque del sampler (`/var/log/freeze-watch.<boot_id>.log`
   del boot muerto, o `freeze-watch.prevboot.log`), `~/.hermes/state.db`
   (`sessions.last_activity_at`, última fila `messages`). Ver
   `hard-freeze-forensics.md` §0.
1. `journalctl -b -k`: hard LOCKUP / soft lockup / hung task.
2. `grep -r pci /etc/systemd/system/`: servicios PCI.
3. Scripts autostart que sondean hardware.
4. `ps aux --sort=-%cpu | head -10`.
5. `dmesg`: probe failures en bucle de recuperación.
6. Ningún script con `echo 1 > /sys/bus/pci/rescan` (causa #1 de freezes de
   arranque en dual-GPU).
7. `hexdump -C .../config | head -1`: todo 0xff = GPU no responde, probe → timeout.

## Hardware watchdog iTCO_wdt alimentado por systemd

Objetivo "la caja nunca queda congelada": watchdog TCO del chipset alimentado por
PID 1, no `softdog` (kernel thread que muere con el kernel; iTCO es timer real
del chip). Receta: `hardware-watchdog-itco-systemd.md`. Cuatro trampas:

1. Drop-in debe ser archivo regular; `mkdir -p` crea
   `/etc/systemd/system.conf.d/watchdog-hardware.conf/` como directorio →
   `Failed to open ...: Is a directory`, corre sin watchdog. Verificar con
   `file`/`ls -ld`, no `cat`.
2. `/etc/modules-load.d/` no carga `iTCO_wdt` en Ubuntu (blacklist kmod,
   "deny-listed"): `/sbin/modprobe iTCO_wdt` explícito en oneshot
   `DefaultDependencies=no`, `Before=sysinit.target`,
   `ConditionPathExists=!/dev/watchdog0`, + `ExecStartPost=/bin/systemctl
   daemon-reexec` para que PID 1 reabra y alimente.
3. Verificar quien alimenta: `fuser -v /dev/watchdog0` = PID 1; `wdctl` con
   timeout y "time left" vivos. Sin proceso abierto, el módulo no protege.
4. Cargar módulo no arma el timer (nowayout=0): unidad rota no causa boot loop,
   solo deja sin watchdog — verificar tras reboot real.

Límite: cubre stalls kernel/PID1 y shutdown colgado (`RebootWatchdogSec`);
compositor colgado o driver GPU con PID 1 vivo NO dispara reset — necesita la
capa userspace.

### Pitfall: `sudo tee <<'EOF'` filtra contraseña al archivo

Heredoc por `echo PASS | sudo -S tee /etc/...` escribe stdin en el archivo;
wrapper que destroza redirecciones deja la contraseña como contenido (visto en
`wc.conf` roto, `zz-*.conf` con `«redacted:secret-source»`, `*.rules`). Usar
`write_file` en scratch + `install -m 644 -o root -g root src dst`. Igual con
`echo PASS | sudo -S -p '' python3 - <<'EOF'`: heredoc es stdin, sudo lo consume
como contraseña ("Autentificación fallida" ×3) y el script nunca corre — escribir
a archivo y `sudo python3 /tmp/x.py`, o `-c`.

### Pitfall: checks de existencia con tubería mienten

`cmd 2>&1 | head -1 && echo OK`: exit status es el del último comando, `head`
sale 0 con entrada vacía → `OK` aunque docker no exista. Usar `command -v docker`
o el exit code propio sin tubería.

### Pitfall: sshd `Permission denied (publickey)` sin prompt

Con `ssh -o PreferredAuthentications=password,keyboard-interactive
-o PubkeyAuthentication=no`, si el servidor rechaza sin ofrecer `[Pp]assword:`
nunca, tiene password auth desactivada — los flags no son el problema. Dejar de
iterar usuarios×hosts×flags; verificar política real del sshd (o llave instalada)
una vez; identificar host por banner sshd antes de gastar credenciales.

## Watchdogs de userspace no detectan hard lockups de kernel

Watchdog userspace (p.ej. `gpu-watchdog.service`) sondeando `gpu_busy_percent` es
inútil contra hard lockup: todo el kernel se congela, el watchdog también; freeze
indefinido hasta reboot físico. **Síntoma**: log del watchdog con mensaje de
arranque y ningún aviso antes de hueco de horas; reboot fue manual.

**Fix — 3 capas** (config verificada: `kernel-softdog-panic-autoreboot.md`):

1. **Kernel softdog** (`/dev/watchdog0`): `softdog-feeder.service` alimenta cada
   N s; kernel congelado → feeder para → softdog fuerza reboot tras
   `soft_margin` s (defecto 60). Dispara aunque userspace esté congelado.
2. **Sysctl** (`/etc/sysctl.d/99-gpu-hardlockup.conf`): `kernel.panic=10`,
   `hardlockup_panic=1`, `softlockup_panic=1`, `hung_task_panic=1`,
   `hung_task_timeout_secs=60`. Sin `hardlockup_panic=1` el kernel detecta pero
   no rebootea.
3. **Userspace** (`gpu-watchdog.service`): mata procesos de inferencia ANTES del
   hard lockup — capa preventiva; softdog+sysctl son red de seguridad.

Complementarias: 3 previene, 2 asegura panic en vez de cuelgue, 1 fuerza reboot
si el kernel está demasiado congelado.

### Pitfall: ruta hwmon cambia entre boots

`/sys/class/drm/card1/device/hwmon/hwmonN/temp1_input` tiene `hwmonN` dinámico
(hwmon1 un boot, hwmon3 otro). Hardcodear falla en silencio; `$(cmd || echo "0")`
produce `0\n0` multi-línea → error aritmética bash. Fix: glob
`hwmon/hwmon*/temp1_input` sin comillas + `tr -d '[:space:]'` + regex antes de
comparar.

## Referencias

- `kernel-rollback-apt-pin.md` — rollback kernel: image+modules `--force-depends`, headers common `_all.deb` (sin él no hay `scripts/`, DKMS muere), hold paquetes+metas, pin 1001/100 preferences.d, GRUB_DEFAULT del submenu advanced, driver in-tree antes DKMS, postinst iF si módulo custom no compila.
- `ethernet-nic-flap-diagnosis.md` — NIC `igc` I226-V br0: medidas base, picos al router reproducibles desde otro host, `NIC Link is Down`, root con `pkexec`, ASPM L1/EEE, preguntar síntoma real antes de cambiar.
- `nvidia-gpu-riser-link-freeze.md` — riser x4/x8 pérdida intermitente: bucle
  amplificador nvidia-cdi-refresh, punto ciego `pci=noaer`, reconciliación
  clean-shutdown.
- `os-clone-to-second-disk.md` — mover OS en marcha a segundo disco (M.2 SATA
  2242): pre-flight (datos verificados, `du -sx` vs `df` hardlinks docker), orden
  parada/desmontaje/guarda, layout EFI+root, rsync `-aHAXS --numeric-ids` +
  exclusiones, fstab UUID nuevos, chroot + `grub-install --no-nvram`, entrada
  `efibootmgr` nueva delante/vieja detrás rollback, verificación de tamaños.
- `kernel-build-distro-config.md` — kernel distro con parches: `linux-source` +
  serie en orden + `bindeb-pkg`; pitfalls `MODULE_SIG_ALL`, paquete `-dbg`,
  `pkill -f` sobre tu ssh; verificación/instalación/rollback.
- `hard-freeze-forensics.md` — cuelgue duro sin rastro: árbol decisión post-mortem (nodo o red, boot limpio o abrupto), contadores por boot, sampler fsync + `SyncIntervalSec`, potencia baja carga (§7c RAPL root `power-watch`; consumo sí, voltaje brick no), periférico señalado vs journal boot muerto, escalada firmware/memoria (memtest86+ GRUB un solo uso, BIOS/EC fabricante).
- `bios-update-from-linux-usb.md` — BIOS/EC desde Linux: BIOS-only/combo/EC-only
  según `dmidecode`, enlaces del centro descargas (sub-tabs jQuery +
  `vfm-downloader.php?q=…&h=…`, curl sin cookies, hashes caducan), USB FAT32,
  `startup.nsh`/`Afu64.nsh`, SecureBoot/BitLocker/`efibootmgr`, post-flash.
- `kernel-softdog-panic-autoreboot.md` — config 3 capas: softdog +
  softdog-feeder.service, sysctl hardlockup/softlockup panic, fix glob hwmon.
- `pcie-dead-endpoint-mmio.md` — config space intacto, BAR MMIO 0xffffffff:
  alimentación (3.3 V slot vs 12 V aux), probe `PMC_BOOT_0` mmap, sondeo tamaño
  BAR (16 vs 32 GB mismo PCI ID), ventanas root complex (`root bus resource`),
  `remove` con driver bound → panic `pci_device_remove`, parar bucle udev/modprobe
  con `driver_override=none`, recuperación tras ciclo 12 V, lectura cruzada host
  PCIe nativo: tarjeta muerta vs túnel USB4 sin enrutar endpoint (marcadores
  `0xbadf` ASIC vivo, config extendido a cero = firma túnel).
- `amdgpu-pci-rescan-lockup.md` — warm-boot VRAM RX 480, hard LOCKUP de
  gpu-recovery.sh, rescan dirigido al bridge, comprobar deps Docker GPU antes de
  deshabilitar.
- `gpu-hotplug-udev-setup.md` — regla udev hot-plug, config 0xff, script unificado boot+hot-plug con reinicio contenedores, cold-boot obligatorio Polaris.
- `amdgpu-runtime-crash-dstate.md` — ring sdma1 timeout, device lost, recovery
  -19; backend D-state, contenedor inmatable, lmlink LM Studio, routing nombre
  modelo impide fallback OpenVINO.
- `amdgpu-dmar-mgaw-iommu-panic.md` — IOMMU + máscara DMA 40-bit RX480: IOVA
  excede MGAW, DMA bloqueado, ring timeout, hung_task panic. Fix
  `intel_iommu=off iommu=off`. Detección stuck-at-value watchdog v3.
- `gpu-isolation-vulkan-icd-separation.md` — Layer 0: host iGPU VK_ICD_FILENAMES, dGPU exclusiva contenedor; 5 env-files, OLLAMA_IGPU_ENABLE, by-path Docker, verificación.
- `amdgpu-watchdog-v53-last-message-failed.md` — "last message was failed ret
  is 0" PCIe loss; docker stop inmediato (exec falla en reset GPU), cooldown por
  timestamp, gpu_bus_remove() último recurso; secuencia 2026-09-09, tabla hasta
  v5.3.
- `conky-amdgpu-circuit-breaker-dstate.md` — circuit breaker `get_amdgpu_val.sh`
  mata conky_khazaddum en D-state; flag `/tmp/conky_amdgpu_hung`,
  `start_all_conky.sh`, recuperación manual (flag, display X11, lockfile viejo,
  reinicio), artefacto gpu_busy_percent=100% residual.
- `polaris-model-size-limit-oculink-perst-reset.md` — comp_1.1.0 timeout modelos
  7B+: listas seguras/bloqueadas (máx 3B), cadena crash, delegación multi-agente
  Hermes RX480 sin fallback, PERST# pin A1 (interruptor momentáneo, switch+24-pin,
  relé GPIO), pinout y recuperación.
- `amdgpu-ring-timeout-bad-page-map-cross-gpu.md` — comp_1.2.0 → device lost →
  BUG "Bad page map" (gem wait i915 en munmap) → freeze; GRUB gpu_recovery=1 y
  lockup_timeout=10000 no previenen caída PCIe; watchdog no actúa en sub-segundo;
  wp-translator como disparador; timeline y comandos.
- `amdgpu-watchdog-v55-fuser-dstate-oops.md` — fuser open() renderD128 zombie →
  D-state → oops (GPF, puntero 0x9000000000004); 5 bugs: safe_fuser,
  gpu_bus_remove antes de reset, timeout sysfs_write, --from-watchdog, contenedor
  lms-amd-rx480→ia-gpu-amd-rx480; tabla hasta v5.5.
- `amdgpu-radv-sam-watchdog-v56-sbr.md` — v5.6: RADV_PERFTEST=sam (SAM/ReBAR
  Polaris riser x4 → ring timeout), quitar ppfeaturemask=0xffffffff, conflicto
  modprobe.d, SBR setpci (Bridge Control 0x3E bit 6), auto cold-reboot tras 3
  ciclos fallidos.
- `scripts/gpu-watchdog-v56.sh` — SBR (setpci) primera estrategia, remove sysfs
  fallback, auto cold-reboot último recurso; sbr_reset(), attempt_recovery().
- `scripts/pci_mmio_probe.c` — probe MMIO BAR sin driver: `gcc -O2`, mmap
  `resourceN`, 4 dwords desde offset; validado contra CAP NVMe e iGPU; usar en
  vez de one-liner Python.
- `scripts/gv-healthcheck.sh` — GlusterFS solo lectura: peers, `Type` real,
  capacidad por brick, heal pendiente (`heal info`, no `info summary` que
  cuelga), velocidad heal con `du` a 60 s; no cambia topología.
- `scripts/power-watch.py` — RAPL (package+psys), temp CPU, load, UPS cada 0.5 s, fsync 2 s, servicio systemd root para atravesar cuelgue baja carga (§7c hard-freeze-forensics).