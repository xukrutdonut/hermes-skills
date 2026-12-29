# Polaris eGPU (RX 480) en Khazad-dum: recuperación tras cold boot

Síntoma: `0000:2e:00.0` se enumera (link 8GT/s x4) pero `amdgpu` falla con `bad vram size 0xffffffff`,
`Wait for MC idle timedout`, `Timeout wait for RLC serdes`, `probe -110`. MMIO de BAR0/BAR5 devuelve 0xff
con decode activado (`setpci -s 2e:00.0 4.w=0006`), y el ROM BAR da `Invalid PCI ROM header signature
... got 0xffff` → el kernel cae al VBIOS del VFCT y nunca repostea la GPU.

## Lección 1: cortar la corriente de la caja NO basta

Un corte de alimentación del dock (el dispositivo Thunderbolt `0-3` desaparece y vuelve en ~12 s) hace que
el kernel reconfigura los puentes `2c:00.0`/`2d:00.0` pero **reutiliza el nodo PCI del endpoint** y no vuelve
a postear la tarjeta: mismo fallo, MMIO 0xff. Hay que forzar una enumeración nueva del subárbol.

## Lección 2: receta que sí funciona (con las rails frescas)

Con el corte de corriente ya hecho (10-15 s sin alimentación en la caja):

    sudo modprobe -r amdgpu amdxcp          # refcnt 0 en este host; iGPU es i915, V100 es nvidia
    echo 1 | sudo tee /sys/bus/pci/devices/0000:2c:00.0/remove   # se va todo el subárbol 2c/2d/2e
    echo 1 | sudo tee /sys/bus/pci/devices/0000:00:07.1/rescan   # root port USB4 (TB)
    # sin driver: comprobar salud antes de cargar nada
    setpci -s 2e:00.0 4.w=0006; mmap de resource5/resource0     # debe devolver datos, no 0xff
    sudo modprobe amdgpu

Resultado bueno en el log: `GPU posting now...`, `VRAM: 8192M GDDR5`, `Detected VRAM RAM=8192M, BAR=8192M`,
`Display Core v3.2 initialized on DCE 11.2`, `UVD/VCE initialized`, 36 CU, aparece `card3`/`renderD130`,
driver `amdgpu` enlazado y enlace subido a 8GT/s x4.

Hacer la comprobación de MMIO **antes** de `modprobe`: es la diferencia entre un init que funciona y 4 minutos
de timeouts. El rescan es seguro con el módulo descargado; con `amdgpu` cargado y VRAM a 0xffffffff el probe
se cuelga en `Wait for MC idle timedout`.

## Lección 4: vía rápida en runtime — reprogramar ventanas y BARs desde /sys

Tras el corte de corriente la tarjeta vuelve a enumerarse (link 8GT/s x4) pero el kernel deja a 0 las ventanas
IO/mem/prefetch de los puentes ASMedia `2c:00.0`/`2d:00.0` y los BARs del endpoint: BAR0/BAR2/BAR5 leen
`0xffffffff` y el ROM ilegible (`-22` en el probe). Escríbelos de vuelta por `/sys/bus/pci/devices/<bdf>/config`
(no setpci ni mmap sobre la tarjeta muerta) y bindea:

- Puente `2c:00.0`: ventana IO `0x5000-0x5fff`, mem `0x8c000000-0x8c0fffff`, prefetch `0x5820000000-0x58301fffff`;
  el puente `2d:00.0` con los mismos rangos.
- Endpoint `2e:00.0`: BAR0 `0x5820000000` (256 MB), BAR2 `0x5830000000` (2 MB), BAR4 I/O `0x5000`,
  BAR5 `0x8c000000` (256 KB), ROM `0x8c040000`; habilita el ROM BAR y comprueba lectura `55aa`.
- Después `echo <bdf> > /sys/bus/pci/devices/0000:2e:00.0/driver_override` / `.../drivers/amdgpu/bind` (o
  `echo 1 > .../drivers_probe`): `amdgpu` hace probe con VBIOS `115-D000PIL-100`, `8192M` VRAM, 36 CU y crea
  `cardN`/`renderD*`. No hace falta un segundo corte de corriente ni remove/rescan del subárbol.

La reprogramación es de runtime, no persistente: tras cada corte de alimentación hay que repetirla (o dejar la
receta en un script de arranque). Ver también el skill `rx480-polaris-ops` para el uso con Vulkan/RADV una vez viva.

## Lección 3: init correcto != tarjeta usable

Tras inicializar bien, el primer submit real (vulkaninfo/clinfo) cuelga: `ring sdma1 timeout, signaled
seq=21`, reset → `atombios stuck in loop for more than 20secs` → `BACO reset` → `GPU Recovery Failed: -22`,
y la tarjeta deja de responder a MMIO (0xff otra vez). Los procesos quedan en estado `D` en
`dma_fence_default_wait` y **no se pueden matar** → hace falta reboot.

Señales a vigilar en el mismo arranque: mensajes SMU con `response is 65535`
(0x170/0x171/0x200/0x201/0x282) = DPM/SMU muerto (la tarjeta se queda a clocks de arranque), y
`suspend of IP block <vce_v3_0> failed -110`. El init no falla por ellos, pero el DPM no funciona.

Diagnóstico pendiente de separar: cargar con `amdgpu.dpm=0` (y opcionalmente `amdgpu.aspm=0`) para
distinguir «SMU/DPM roto» de «alimentación/enlace inestable bajo carga».
