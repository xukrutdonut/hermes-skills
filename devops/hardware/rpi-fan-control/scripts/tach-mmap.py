#!/usr/bin/env python3
"""Cuenta flancos en un GPIO por mmap en /dev/gpiomem y calcula RPM.

Cambia el mux y el pull del pin indicado: no lo uses en GPIO ocupado o en una
linea de tension incompatible con el Pi. Una linea plana no identifica PWM.

Uso:  sudo python3 tach-mmap.py <pin> <segundos> [up|down|off]
      sudo python3 tach-mmap.py 23 5 up

RPM asume 2 pulsos por vuelta (lo normal); imprime tambien la hipotesis de 1
pulso/vuelta para descartar el orden de magnitud contra la etiqueta del fan.
"""
import mmap, os, struct, sys, time

if len(sys.argv) < 3:
    sys.exit("Uso: tach-mmap.py <gpio> <segundos> [up|down|off]")
PIN = int(sys.argv[1])
DUR = float(sys.argv[2])
PULL = sys.argv[3] if len(sys.argv) > 3 else "up"
if not (0 <= PIN <= 27 and 0 < DUR <= 60 and PULL in ("up", "down", "off")):
    sys.exit("GPIO, duración o pull no válidos")

GPFSEL = 0x00 + (PIN // 10) * 4      # GPFSEL0..5, 3 bits por pin
SHIFT = (PIN % 10) * 3
GPLEV0 = 0x34
GPPUD = 0x94
GPPUDCLK0 = 0x98 + (PIN // 32) * 4

fd = os.open("/dev/gpiomem", os.O_RDWR | os.O_SYNC)
mem = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)


def rd(off):
    return struct.unpack_from("<I", mem, off)[0]


def wr(off, val):
    struct.pack_into("<I", mem, off, val)


# pin como entrada (000 en los 3 bits de GPFSEL) y pull-up/down pedido
sel = rd(GPFSEL) & ~(7 << SHIFT)
wr(GPFSEL, sel)
pud = {"off": 0, "down": 1, "up": 2}[PULL]
wr(GPPUD, pud)
time.sleep(0.0002)
wr(GPPUDCLK0, 1 << (PIN % 32))
time.sleep(0.0002)
wr(GPPUD, 0)
wr(GPPUDCLK0, 0)

mask = 1 << PIN
last = bool(rd(GPLEV0) & mask)
edges = 0
samples = 0
t0 = time.perf_counter()
end = t0 + DUR
while True:
    v = bool(rd(GPLEV0) & mask)
    samples += 1
    if v != last:
        edges += 1
        last = v
    if time.perf_counter() >= end:
        break
dt = time.perf_counter() - t0

print(f"pin={PIN} pull={PULL} nivel={'alto' if last else 'bajo'} flancos={edges} en {dt:.2f}s")
print(f"muestreo {samples / dt / 1000:.0f} kS/s  ->  {edges / dt:.1f} transiciones/s")
print(f"RPM (2 pulsos/vuelta) = {edges / dt * 15:.0f}   |   RPM (1 pulso/vuelta) = {edges / dt * 30:.0f}")
mem.close()
os.close(fd)
