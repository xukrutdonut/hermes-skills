---
name: kernel-build-khazad-dum
category: devops
description: Use when recompiling Khazad-dum kernel or its modules.
---

# Kernel de Khazad-dum

## Anclaje: 7.0.0-61 (regla dura)
- La máquina va anclada al kernel Ubuntu **7.0.0-61-generic**: los 7.3.x daban freezes y el kernel custom `7.3.1-khazad-dum-xe-npu-usb4` se eliminó por completo (árbol, /boot, /lib/modules, debs, symlinks vmlinuz/initrd.img y entrada grub de 40_custom). No reinstales ni reconstruyas ningún 7.3 sin que el usuario lo pida explícitamente.
- Vía por defecto para cambiar una cosa del kernel: **recompilar SOLO el módulo afectado** contra los headers del kernel en ejecución y recargarlo (`rmmod`+`modprobe`) — sin reboot. El build completo de kernel es la excepción congelada (sección final).

## Fuente exacta de un ABI viejo
- El archivo solo trae el último ABI (`linux-source-7.3.0`); los ABI viejos (p. ej. 7.0.0-61) no están ni en apt ni en /usr/src. Sácalos del git de Launchpad de la serie que los construyó:
  ```bash
  git ls-remote https://git.launchpad.net/~ubuntu-kernel/ubuntu/+source/linux/+git/<serie> | grep Ubuntu-<abi>
  git clone --depth 1 --branch Ubuntu-7.0.0-61.61 https://git.launchpad.net/~ubuntu-kernel/ubuntu/+source/linux/+git/<serie> <dir>
  ```
- La serie NO es la del OS actual: 7.0.0-61 se construyó en `resolute` aunque el OS sea 26.10 (stonking). Prueba series hasta encontrar el tag.
- El tag lleva el punto de revisión: `Ubuntu-7.0.0-61.61` corresponde a la imagen `7.0.0-61.61`.
- Si de verdad hace falta el paquete source 7.3.0: dpkg puede creerlo instalado con los ficheros borrados; sin `--reinstall` dice "0 nuevos" y no trae nada: `sudo apt-get install --reinstall linux-source-7.3.0` + `tar xjf /usr/src/linux-source-7.3.0.tar.bz2 -C /home/arkantu/kernel/`.

## Recompilar un módulo (vía por defecto)
1. Clona el tag del ABI en ejecución (sección anterior) en `/home/arkantu/kernel/linux-<abi>`.
2. Aplica el parche al .c correspondiente.
3. Config = la del kernel en ejecución: `cp /boot/config-$(uname -r) .config && make olddefconfig`. Ojo: la config de Ubuntu trae `CONFIG_SYSTEM_TRUSTED_KEYS="debian/canonical-certs.pem"`, fichero que NO existe en el árbol git de Launchpad → `make modules` muere en certs con "No rule to make target 'debian/canonical-certs.pem'" (y el error no se ve en el log paralelo). Vacíalo antes de olddefconfig: `sed -i 's|^CONFIG_SYSTEM_TRUSTED_KEYS=.*|CONFIG_SYSTEM_TRUSTED_KEYS=""|' .config`. Build: **`make -j16 modules` completo** (genera Module.symvers y el .ko de una vez). NO uses build externo ni in-tree de solo el directorio tras `make modules_prepare`: sin Module.symvers modpost falla con cientos de símbolos sin resolver (`vzalloc_noprof` undefined, ~1000 warnings suprimidos) y el síntoma es `LD [M] .../amdgpu.o` + `amdgpu.mod` pero **ningún .ko**; los headers del kernel en ejecución tampoco traen Module.symvers que se pueda copiar.
4. Instala el .ko en su ruta de `/lib/modules/$(uname -r)/kernel/...` (Ubuntu lo guarda zstd: `amdgpu.ko.zst` → zstd el .ko), `depmod -a`, `rmmod`+`modprobe`.
- En 7.0.0-61 **KFD va dentro de amdgpu.ko** (no existe amdkfd.ko): un parche de KFD se compila en amdgpu.ko. Comprueba símbolos con `sudo grep <simbolo> /proc/kallsyms` (debe salir `[amdgpu]`).
- El parche conocido de atomics de la RX480 por USB4 está documentado en `pcie-egpu-diagnostics`, sección ROCm/KFD.

## Build completo de kernel custom (excepción congelada)
Solo si el usuario lo pide. Recetas que funcionaron en el 7.3.1 anterior (árbol ya borrado; recupéralo con el paquete source):

## Nombre de release (pitfall critico)
- El nombre va SOLO en el archivo `localversion` del arbol (una linea, `-khazad-dum-xe-npu-usb4`). NUNCA en CONFIG_LOCALVERSION: el KERNELVERSION del make absorbe CONFIG_LOCALVERSION y setlocalversion la re-anade -> duplica el sufijo. archivo+CONFIG tambien duplica.
- El Makefile 7.3 (Ubuntu source) tiene el filechk con KERNELVERSION contaminado: hay que dejar forzado `filechk_kernel.release = KERNELVERSION=7.3.1 $(srctree)/scripts/setlocalversion $(srctree)` (parche ya aplicado en el arbol; reverificar si se regenera el arbol).
- `make kernelrelease` LEE include/config/kernel.release (no recalcula). Tras tocar localversion: `rm -f include/config/kernel.release` y regenerar con make. Verificar `UTS_RELEASE` en include/generated/utsrelease.h (regenerar con `make include/generated/utsrelease.h`).
- Comprobacion rapida: `KERNELVERSION=7.3.1 bash scripts/setlocalversion .` debe dar el release limpio (una sola vez).

## Instalacion
1. `make -j16 bzImage modules`
2. `sudo make modules_install`
3. `sudo make install` copia vmlinuz+System.map pero FALLA SIEMPRE en postinst dkms (nvidia): "dkms apport: kernel package linux-headers-... is not supported" (apport solo acepta kernels Ubuntu) y aborta ANTES de initrd+grub. Completar a mano:
   - `sudo ln -sfn /home/arkantu/kernel/linux-source-7.3.0 /lib/modules/<k>/build` y `/source`
   - `sudo update-initramfs -c -k <k>`
   - `sudo update-grub`
4. nvidia DKMS tampoco compila por el guard apport. Compilar manual desde `/usr/src/nvidia-580.178.04`: `make -j16 module SYSSRC=/lib/modules/<k>/build KERNEL_UNAME=<k> IGNORE_XEN_PRESENCE=1 IGNORE_CC_MISMATCH=1 LD=/usr/bin/ld.bfd CONFIG_X86_KERNEL_IBT=` e instalar nvidia*.ko en /lib/modules/<k>/updates/dkms/ + depmod -a <k>.
   - Pitfall BTF en modulos externos: kbuild espera un wrapper `$M/pahole.sh` junto al modulo (el arbol fuente NO lo tiene, solo el binario pahole v1.31 del sistema). Crear el wrapper: `#!/bin/sh\nexec pahole "$@"` + chmod +x; sin el, gen-btf.sh falla con "pahole.sh: not found" y make borra los .ko tras LD.
   - No usar `${PIPESTATUS[0]}` en `sh -c` (dash lo rechaza con Bad substitution); usar `$?` contee.
5. El arranque del kernel nuevo lo dispara el usuario (sudo es interactivo). USB4: verificar tras boot `dmesg | grep thunderbolt` (router ASMedia 246x) y `lspci -s 2d:00.0` (el tunel debe estar a x4, no a 2.5GT/s x1; si queda x1, cortar corriente a la caja y reinsertar).
   - La caja ASM2464PD con NVMe Wodposit 2TB puede negociar a 2.5GT/s x1 (enable=0, sin driver, nvme list vacio) — observado, pero NO permanente: el 2026-12-20 la misma caja entreno a 16GT/s x4 y dio 2.4 GB/s escritura / 3.0 GB/s lectura (dd direct). No concluyas "siempre x1 / nada lo cura" con una medida mala: revisa el boot order de la BIOS (un disco USB primero en el orden causaba boot loop en esta maquina), cortacorriente a la caja, y vuelve a medir enlace+throughput antes de culpar al kernel o al cable. Receta de verificacion de enlace sano: skill homelab-system-troubleshooting, referencia nvme-usb-bridge-boot-loop (seccion Healthy-link verification).

sudo: contraseña interactiva -> `echo <pass> | sudo -S <cmd>`.