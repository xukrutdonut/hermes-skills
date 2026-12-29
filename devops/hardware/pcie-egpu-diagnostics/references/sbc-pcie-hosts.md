# Hosts SBC con PCIe propio (Raspberry Pi 5 / BCM2712 y similares)

Notas para cuando alguien plantea colgar una GPU de verdad (no un NVMe) de un SBC por M.2 + adaptador OCuLink.

## Topología del Pi 5

```
0002:00:00.0  PCI bridge: Broadcom BCM2712 PCIe Bridge (rev 21)
0002:01:00.0  Ethernet controller: RP1 PCIe 2.0 South Bridge
```

- Un único lane. El "M.2" de la Pi 5 es un solo carril PCIe; con `dtparam=pciex1_gen=3` se fuerza Gen3 x1 (~1 GB/s teóricos, menos en la práctica).
- El RP1 (USB, Ethernet, GPIO) cuelga del MISMO puente, así que un dispositivo que no entrene también puede arrastrar periféricos.
- Cuando no hay nada pinchado en el M.2, `lspci` solo muestra esos dos; la ausencia de la GPU no distingue "no enchufada" de "no enumerada".

## Qué falla con una GPU grande

- **BAR1 de VRAM completa**: una Tesla/Quadro de datacenter publica un BAR1 del tamaño de su memoria (32 GiB en la V100 PCIe). El root complex del BCM2712 no tiene ventana de salida para eso: `BAR 1: can't assign; no space`, y el bus acaba mostrando `0xffffffffffffffff`.
- `dtoverlay` con `ranges`/`dma-ranges` no lo arregla: el tamaño lo fija el controlador. Varias configuraciones probadas, todas fallidas.
- Aun con hueco no habría driver: los módulos NVIDIA arm64 se distribuyen para plataformas SBSA/Jetson, no para el kernel `rpt-rpi-2712`; sin `libcuda` no hay backend CUDA que abrir, y el kernel `nvidia` lo necesitan incluso los runtimes de contenedor.
- El coste físico remata: alimentación auxiliar (8-pin), 250-300 W y x16 físico no son cosa de una Pi.

## Qué sí funciona en ese M.2

- NVMe (sin BARs grandes ni option ROM), tarjetas de red, controladores SATA/USB. Ahí el x1 es limitación de ancho de banda, no de direccionamiento.
- GPUs modestas con BARs pequeñas y driver en mainline (algunas AMD/Intel) pueden enumerar, pero siguen con x1 y sin soporte real de cómputo en arm64 de este kernel.

## Cómo cerrar la pregunta con el usuario

Comprobación en 30 s sobre el propio SBC: `lspci -nn`, `lspci -xxxx -s <bdf> | head`, y `journalctl -k -b 0 | grep -i 'can.t assign'`. Si la tarjeta ni aparece, la explicación útil es el techo de ventana del root complex + la ausencia de driver arm64, no el adaptador OCuLink. La GPU se queda en el host x86 con ranura real; el SBC pasa a ser cliente del endpoint HTTP (lo mismo que ya hace con cualquier servicio de la LAN).
