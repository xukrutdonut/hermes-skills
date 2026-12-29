# Adaptadores USB4 para eGPU

## Chips

- **ASM2464PD** es el cerebro de los ADT-Link UT3G y UT4G (entre otros). No es un repetidor pasivo: mantiene una copia del config space del endpoint y hace traducción de direcciones en el túnel. De ahí salen los dos modos de fallo típicos: extendido que no se reenvía y ventanas de memoria que no se enrutan.
- El enlace del endpoint queda en **PCIe Gen3 x4** en USB4 20 Gb/s. `LnkSta: 8GT/s x4 (downgraded)` es el techo normal, no un problema.
- El UT3G/UT4G no traen fuente: el slot y la tarjeta se alimentan de una ATX externa. Sin PSU puenteada (PS_ON) la tarjeta no arranca el core aunque el enlace entrene.

## Switches del UT4G (FAQ oficial de ADT-Link)

- **SW1**: arranque de la alimentación de la GPU. 1 = automático, 2 = forzado. Recomiendan 1.
- **SW2**: apagado forzado de los 5 V del USB. 1 = automático, 2 = forzado. Recomiendan 1.
- SW1 en 2 es la variante a probar cuando el arranque automático no da el pulso que la tarjeta necesita; es reversible.

## Hot reset del botón vs corte de alimentación (medido)

El botón de reset del UT4G **no es un ciclo de alimentación**: asserts de PERST y reconexión del router, sin cortar los rieles de la tarjeta ni los 5 V del slot. Efectos observados con una RX480 que venía de un arranque fallido:

- El router se va y vuelve (`thunderbolt 0-3: device disconnected` → `new device found ... ADTLINK UT4G`) y los puentes se reconfiguran (`bridge configuration invalid ([bus 00-00]), reconfiguring`).
- El endpoint **no** se reenumera: el `pci_dev` sigue siendo el del arranque anterior, sin driver, con `enable=0` y las BARs en `[disabled]`.
- El enlace puede mejorar de aspecto (de `2.5GT/s x1` a `8GT/s x4`) sin que eso signifique nada: el endpoint sigue con `DLActive-` y el MMIO de su BAR en `0xffffffff`.
- Un `bind` manual de `amdgpu` sobre ese nodo reproduce el mismo `-110` en un segundo y no cuelga: sirve como prueba de que el estado de la tarjeta no ha cambiado.

Conclusión práctica: si el síntoma es warm-boot (VRAM leída como `0xffffffff`), el botón no sirve; hay que cortar la PSU o el PD del enclosure ~10 s. Y antes de cortar, retira los nodos rancios (`remove` de las funciones del endpoint) para que la reconexión enumere de cero.

## Sospechosos por tipo de tarjeta

- Tarjetas con **BARs enormes** (32 GB de framebuffer) y sin option ROM/UEFI GOP, como las de cómputo tipo Tesla, son las que peor se llevan con estos túneles: el firmware del adaptador a veces enumera el endpoint pero nunca enruta su ventana de memoria.
- Con la tarjeta detrás de un túnel, el header de config puede leerse perfecto desde la caché del router aunque el ASIC no esté arrancado. Por eso la prueba de MMIO manda sobre la de config.

## Qué entrega y qué no el ASM2464 (medido)

- **UT3G (ASM2464PD) con Tesla V100 32 GB**: entrega header, BAR0 de 16 MB y enlace x4, pero el config extendido sale a cero, BAR1 (32 GB) y BAR3 no se asignan nunca y la lectura MMIO da `0xffffffff` en todos los offsets. El `NVRM: VC save buffer size does not match @0x100` es la consecuencia, no la causa.
- **UT4G v1.6 (ASM2464PD) con Tesla V100 32 GB**: reenvía config extendido (capacidades en 0x100 no nulas) y, con las ventanas de los puentes reprogramadas a mano y BAR0 asignada, responde por MMIO: `PMC_BOOT_0` en offset 0 (`0x140000a1`) y `0xBAD00200` (centinela propio de NVIDIA) en el resto — memoria enrutada y ASIC vivo. Lo que falla es la asignación automática: la ventana prefetch del puerto raíz USB4 era de 8 GiB y la BAR1 de 32 GiB no cabía, y el enlace del endpoint entrenó a `2.5 GT/s x1` (revisar alimentación auxiliar / corte real de PSU).
- **Option ROM**: con una RX480 (BARs normales: 256M + 2M + 256K, enlace x4, función de audio incluida) la BAR6 se asigna y se habilita, y aun así devuelve `0xffffffff`. `amdgpu` muere en `Unable to locate a BIOS ROM`. Sin ROM no hay init posible en AMD Polaris ni en NVIDIA, porque ninguno tiene camino alternativo.

Moraleja: que el endpoint enumere no dice nada del túnel, y la revisión/firmware del adaptador cambia el veredicto (UT3G y UT4G v1.6 no se comportan igual con la misma V100). Comprueba siempre con MMIO después de programar las ventanas de los puentes a mano; no heredes el veredicto de otra revisión. Para NVMe siguen valiendo (sin ROM, sin BARs grandes), con la salvedad de que **el NVMe solo es fiable cuando el enlace entrena a x4.** Si el túnel renegocia a x1, el probe del NVMe muere igual que el de una GPU (`-ENODEV`, `enable=0`) porque el Identify nunca completa. No lo uses como disco de arranque en ningún caso: una caída del túnel en caliente con la raíz encima es `panic`/fs corrupto, no un repo que se remonta. Repo de datos con `nofail` tolerable; root jamás.

## Cajas NVMe USB4 (ASM2464PD): LED y modo del enlace (medido, Khazad-dum + caja Gewokliy)

En cajas NVMe USB4 con ASM2464PD el LED del cable/caja indica el modo negociado, y es la primera señal de diagnóstico:

- **Blanco = modo USB** (el chip expone el NVMe por uas a 20 Gbps, `sdd ASM246X`). Operativo.
- **Verde = thunderbolt** (el host crea el túnel PCIe; el NVMe queda detrás a `2.5GT/s x1`, `enable=0`, probe `-ENODEV` con `Unable to change power state from D3cold to D0`). Muerto.

La secuencia blanco→verde al enchufar es el patrón clave: el chip **arranca en USB y el host fuerza el túnel TB ~15 s después** (log: `thunderbolt 0-1: new device found`). No es el chip el que elige mal — es la política del controlador USB4/TB del host. Por eso no lo arreglan: `pcie_aspm=off`, `pcie_port_pm=off`, `d3cold_allowed=0` en toda la cadena (`power/control=on`), ni `echo 0 > authorized` (desautorizar TB no hace caer el enlace a USB; el túnel ya creado persiste). La negociación fluctúa entre boots/reconexiones: a veces gana USB (blanco), a veces TB (verde) — mismo cable, mismo puerto, mismo kernel.

La caja puede entrenar x4 con otros NVMe (p. ej. Kingston KC3000 en Mac) — el fallo es la combinación disco↔chip concreta, no el túnel del host ni el disco (que da 20 Gbps en modo USB y 800 MB/s por adaptador M.2→USB3). Cajas así son marca blanca (p. ej. Gewokliy): sin firmware público ni tool de flasheo; no pierdas tiempo buscándolo.

Vías que sí resuelven: BIOS con tunneling PCIe/USB4 off, adaptador M.2→USB3 estable, u OCuLink directo.

En el **GEEKOM GT2 Mega** la opción de tunneling no está visible en la UEFI estándar: hay que abrir el menú oculto de la BIOS antes. Método y flag (CMOS[0x20]=0xAA, volátil por arranque) en el skill `geekom-bios-flash` (sección "GT2 Mega: desbloqueo del menú oculto"). El mismo chip ASM2464PD está en la base ADT-Link UT3G/UT4G y en la caja NVMe Gewokliy, así que el fix de BIOS cubre a todos si están en este host.

**Caveat al tunneling off (medido, Khazad-dum):** desactivar "PCIe tunneling" en la BIOS elimina el túnel de raíz — el NVMe deja de colgar de un BDF de túnel (el `04:00.0` del disco pasa a ser otro dispositivo, p. ej. la NIC Ethernet) y la fluctuación desaparece: la caja que monta lo hace en modo USB estable (`sdd ASM246X`, driver uas, LED blanco fijo) y el `D3cold→D0`/`-ENODEV` nunca vuelven. Pero el controlador USB4 de ese puerto queda **inerte** (no enruta ni el túnel ni su lado USB): el disco solo se enumera vía los hubs USB normales y puede caer en un bus USB 2.0 (45 MB/s). Para velocidad plena hay que conectar la caja en un bus SuperSpeed/USB4 distinto y verificar que negocia 20G — el tunneling off no garantiza 20 Gbps por sí solo.

**Trampa del hub DisplayLink etiquetado "USB azul" (medido):** cuando el usuario cree tener la caja en un puerto USB3 y aun así siga a 480M/45 MB/s con el cable USB4 nativo, sospecha de un **hub/adaptador intermedio de DisplayLink** (el que acompaña a un monitor externo y lleva un conector azul). Ese adaptador no es un puente USB3 de datos: sus puertos internos solo enrutan **USB 2.0**, y por ahí el ASM2464 cae a `high-speed` (480M) pase lo que pase. Distínguelo del puerto nativo del chasis: el kernel lo muestra como camino USB2 (`usb 3-5.x`) aunque el conector parezca azul USB3. Confirma con `lsusb -t` contra qué bus cae la caja y con `journalctl -k | grep 'usb X-Y'` si la línea de enumeración dice `high-speed` (=480M) o `SuperSpeed`. El cable no es el culpable (un USB4 nativo por un hub USB2 solo entrega 2.0); la solución es sacar la caja del hub y conectarla directa a un puerto del chasis.

**Ante un bus USB4 con el túnel inerte, las dos vías rápidas fallan y no por el cable:** si el usuario prueba el USB4 del chasis y da "no detecta" (porque con tunneling off el ASM2464 insiste en túnel y no cae a USB3 — el host lo rechaza y queda invisible), y a la vez el único "USB3" que conecta es un hub DisplayLink que solo da 480M, la caja se queda clavada en 45 MB/s sin importar el cable. Antes de culpar al cable o proponer comprar otro, pregunta: ¿sale el cable directo del chasis o pasa por algún adaptador/hub de unas pantallas externas?

**Caveat al reenchufar en otro puerto (medido):** al pasar el disco de un puerto a otro, el kernel renumera el nodo (`sdd` → `sde`). Un automount/autofs (`mnt-data.automount`) que ya apuntaba al nodo viejo se queda señalando un `/dev/sdX` fantasma: el mount queda en estado `shutdown` y cualquier proceso que lo lee (p. ej. un contenedor de modelos servidos, rustingstrata) dispara `EXT4-fs EIO` a cada segundo. Recuperación limpia: detener el contenedor que lee el mount, `umount -l /mnt/data`, `systemctl restart mnt-data.automount`, y reconectar la caja — el autofs vuelve a montar bajo el nodo nuevo. Verificar bajo qué bus cae y a qué velocidad con `lsusb -t` / `lsblk -o NAME,TRAN,MODEL` antes de dar por bueno el montaje.

## Banco de pruebas con un host reducido (Pi5)

Un Pi5 con base M.2/OCuLink sirve para separar tarjeta de enclosure, pero solo para eso:

- Enumera y entrena a **Gen2 x1**, que es el techo del BCM2712; la tarjeta anunciará x16 Gen3 y aparecerá `(downgraded)`.
- La ventana prefetchable del BCM2712 ronda los 14 GB (`root bus resource [mem 0x1800000000-0x1b7fffffff pref]`), así que una BAR1 de 32 GB nunca entra: `BAR 1 [mem size 0x800000000 64bit pref]: can't assign; no space`. Y una Tesla no tiene Resizable BAR para encogerla.
- Los kernels arm64 de 16K páginas no admiten el módulo propietario de NVIDIA.

Conclusión: en un Pi5 solo se puede leer BAR0 y el config extendido para decidir si el ASIC vive. Para que la tarjeta funcione hace falta un x86 con slot x16 y Above-4G decoding.

## OCuLink como referencia de "PCIe de verdad"

OCuLink (SFF-8611) es PCIe directo: sin ASM2464, sin túnel y sin traducción de BARs. Es el mejor contraste para separar tarjeta de enclosure, a costa de quedarse en x4 (Gen4 x4 ≈ 8 GB/s, de sobra para inferencia: el cuello es el ancho de banda de la memoria, no el enlace).
