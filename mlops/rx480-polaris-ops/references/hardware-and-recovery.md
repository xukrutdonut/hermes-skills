# Hardware, conexión y recuperación de la RX 480 en Khazad-dum

Triple estado a comprobar: **enlace** (`LnkSta` del root port), **posteo** (VBIOS + VRAM real) y **driver**
(`amdgpu` bindeado, `cardN`/`renderD*` en `/dev/dri`). Un fallo puede quedar en cualquier nivel.

## USB4 (ADTLINK UT4G, ASM2464PD)

Topología: `00:07.x` (USB4 Type-C root port) → ASMedia `2b:00.0`/`2c:00.0`/`2d:00.0` → `2e:00.0`
(`1002:67df`) + `2e:00.1` (audio HDMI). Enlace sano: 8 GT/s x4.

Síntomas de tarjeta muerta: `bad vram size 0xffffffff`, `Wait for MC idle timedout`,
`Timeout wait for RLC serdes 0,0`, probe `-110`/`-22`, MMIO de BAR0/BAR5 a `0xff`, ROM ilegible
(`Invalid PCI ROM header signature ... 0xffff`).

- Un corte de alimentación del dock NO basta: el kernel reconfigura los puentes pero reutiliza el nodo
  PCI del endpoint y no repostea la GPU → hace falta forzar enumeración nueva del subárbol, con
  `amdgpu` descargado y rails frescas (10–15 s sin alimentación):

  ```bash
  sudo modprobe -r amdgpu amdxcp
  echo 1 | sudo tee /sys/bus/pci/devices/0000:2c:00.0/remove   # se va todo el subárbol 2c/2d/2e
  echo 1 | sudo tee /sys/bus/pci/devices/0000:00:07.1/rescan
  # sin driver: comprobar salud con setpci/mmap antes de cargar nada
  sudo modprobe amdgpu
  ```

- Alternativa de runtime tras el corte: tras reenumerar, el kernel deja a 0 las ventanas IO/mem/prefetch
  de `2c:00.0`/`2d:00.0` y conserva los BARs de firmware del endpoint (BAR0 `0x5a00000000`, BAR2
  `0x5c00000000`, BAR4 I/O `0x5000`, BAR5 `0x8c000000`, ROM `0x8c040000`). Como `amdgpu` usa el mapa de
  recursos cacheado (no el config space vivo), la vía corta es programar las ventanas de los dos puentes
  para cubrir esas direcciones y bindear — secuencia verificada en «Refresco manual tras corte de
corriente» más abajo. Tras el bind, `amdgpu` hace probe (VBIOS `115-D000PIL-100`, 8192M, 36 CU).
- Tras un init "bueno" puede faltar DPM: mensajes SMU `response is 65535` (0x170/0x171/0x200/0x201/0x282)
  y `suspend of IP block <vce_v3_0> failed -110`; el init no falla pero la tarjeta se queda a clocks de
  arranque. Para separar SMU/DPM roto de alimentación/enlace: `amdgpu.dpm=0`.

### Refresco manual tras corte de corriente (quirks verificados)

Tras un ciclo de corriente el kernel reenumerar el subárbol pero **deja las ventanas de los puentes a
cero** y restaura los BARs de firmware del endpoint (`0x5a00000000`/`0x5c00000000`/`0x8c000000`/ROM
`0x8c040000`) en cada rescan. `pci=realloc` está activo pero no repostea los puentes: hay que programar
las ventanas a mano.

**Clave:** `amdgpu` lee los BARs del mapa de recursos cacheado por el kernel
(`/sys/bus/pci/devices/<bdf>/resource`), NO del config space vivo. Reprogramar los BARs del endpoint con
`setpci` es inútil (el probe ignora lo escrito); lo que hay que programar son las **ventanas de los dos
puentes** (`2c:00.0` y `2d:00.0`) para que cubran las direcciones cacheadas.

Secuencia fiable (todo en un mismo `sudo bash -c`):

1. `echo 1 > /sys/bus/pci/devices/0000:2e:00.0/remove; sleep 1; echo 1 > /sys/bus/pci/rescan; sleep 3`.
2. Programar **ambos puentes** (no basta con uno), command register `0x0007`:
   - no-prefetchable: base `0x20=0x8c00`, límite `0x22=0x8c05` (cubre BAR5 `0x8c000000` + ROM
     `0x8c040000`);
   - prefetchable: base baja `0x28=0x00000000`, límite baja `0x2c=0xffffffff`, base alta `0x38=0x5a`,
     límite alta `0x3c=0x5c` (cubre BAR0 `0x5a00000000` + BAR2 `0x5c00000000`).
   Los registros altos del prefetch se leen clampados (`0x5a`→`0x00`, `0x5c`→`0x15c`) pero la cobertura
   se mantiene: verificar por cobertura, no por lectura.
3. Bind: `echo 0000:2e:00.0 > /sys/bus/pci/drivers/amdgpu/bind`.

Con esto el ROM se lee bien (desaparece `Invalid PCI ROM header signature ... 0xffff`). El fallo que
queda es el **bug warm-boot de Polaris**: VRAM a `65535M` (0xffffffff), `Wait for MC idle timedout`,
`ring gfx test failed (-110)`, `gfx_v8_0 hw_init -110`. Cura: corte de corriente real a la caja (20 s,
LED de alimentación apagado), no un reinicio del host. Tras el corte, reenumeración sola en ~15 s y
repetir la secuencia.

Helper conservador: `/usr/local/sbin/rx480-recover.sh` (solo lecturas sysfs; se niega a operar si la
tarjeta está presente sin driver) y `rx480-verify.sh` para comprobar estado.
- Un primer submit real (vulkaninfo/clinfo) tras init aparentemente bueno puede colgar: `ring sdma1 timeout`
  → `atombios stuck in loop` → `BACO reset` → `GPU Recovery Failed: -22`, procesos en D irrecuperables.
- **Bug warm-boot de Polaris**: tras un reinicio del host la tarjeta no vuelve a inicializar; necesita
  ciclo de corriente real. El botón reset del ADTLINK solo hace hot reset (PERST#) sin cortar los rieles.
- Con `amdgpu` cargado y VRAM a `0xffffffff`, un rescan del puente padre congela la máquina en
  `Wait for MC idle timedout`; un mmap de BAR0/BAR5 tras setpci también. Única cura: corte de corriente a la caja.

## OCuLink

- Root port PCIe real (M.2 del GT2 Mega → `00:1c.0`, bus `a9`; la V100 se vio por OCuLink en `00:06.0`).
  Ventaja: amortiza el doble menos latencia y `amdkfd` acepta la tarjeta (enraiza atomics) → ROCm gfx803.
- Enlace ausente = `LnkSta 2.5GT/s x0` y `SltSta PresDet-` en el root port; no hay nada que rescanear.
  Causas típicas: BIOS que no entrena Gen4 sobre adaptador/GPU Gen3 (POST hang o puerto gated),
  alimentación de la GPU/adapter, PERST# sospechado.
- **PERST# (OCuLink pin A1, activo bajo)** es la única señal que resetea el endpoint colgado (config space
  `0xff`). Con la tarjeta en ese estado TODOS los resets software fallan/CUELGAN: `remove`, rescan global,
  `bind`, `reset_subordinate` (EIO), secondary bus reset (`setpci 3E.w=0040`), link retrain
  (`setpci 50.w=2040`), script `gpu-recovery.sh`.
- Solución hardware: botón momentáneo (NC) en PERST# → pulsar 2 s, soltar, esperar 5 s, rescan del root
  port y bind. Alternativa: relé por GPIO para reset automático. Un corte del 24-pin sin tocar PERST# NO
  vale si el cable OCuLink mantiene 3.3Vaux y REFCLK.
- No confundir "la tarjeta se va del bus" (mode B: `lspci` sin `1002:67df`, sysfs vacío, sin segundo
  `PCI CONFIG reset`) con device-lost recuperable (mode A: `PCI CONFIG reset` + `GPU posting now...`,
  VRAM a ~5 MiB y vuelve). En mode B solo vale el corte/PERST#.

## Cable/placa

En Pi 5 + ATG-4/OCuLink: x1 Gen2 (5 GT/s) esperado con `dtparam=pciex1_gen=2`; leer `LnkSta` en el bridge,
no en la tarjeta (la tarjeta imprime siempre "downgraded"). Si no entrena, `gen=1`. Un cap de 300 MHz de
sclk es una protección anti-freeze deliberada en esa configuración (47 pp / 13 t/s vs 160 pp): no confundir
con enlace roto. Detalle: `lm-studio-ops/references/rx480-egpu-stability.md`.
