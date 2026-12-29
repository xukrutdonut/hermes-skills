#!/usr/bin/env python3
"""Localiza el tacometro y detecta pines anomalos entre TODOS los GPIO del Pi.

Cuando los pines candidatos asumidos (p.ej. GPIO12 PWM / GPIO23 tac) dan cero
flancos, no adivines mas: usa esto para mapear de verdad el cableado.

- Cuenta transiciones del registro GPLEV0/GPLEV1 de todos los pines (0-27)
  durante N segundos -> el pin con decenas/cientos de flancos coherentes con
  el rpm del ventilador es el tacometro.
- Vuelca funcion/pull/nivel de cada pin -> un pin clavado en 'lo' mientras el
  PWM deberia estar flotando al 100 % es el que mantiene el ventilador bajo
  (cable azul aterrizado en el pin equivocado).
- SOLO LEE registros con /dev/gpiomem y pinctrl; no cambia mux ni pulls, no
  toca buses ni salidas. Corre como root:  sudo python3 tach-scan-all.py [seg]

Uso: sudo python3 tach-scan-all.py [segundos]   (defecto 3.0)
"""
import mmap
import os
import subprocess
import sys
import time
import re

GPLEV0 = 0x34
GPLEV1 = 0x38
DUR = float(sys.argv[1]) if len(sys.argv) > 1 else 3.0

fd = os.open("/dev/gpiomem", os.O_RDWR | os.O_SYNC)
mem = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)


def rd(off):
    return struct.unpack_from("<I", mem, off)[0]


# --- conteo de flancos en los 28 pines a la vez (una pasada por iteracion)
edges = {p: 0 for p in range(28)}
prev = ((rd(GPLEV1) & 0xffffffff) << 32) | (rd(GPLEV0) & 0xffffffff)
t0 = time.perf_counter()
end = t0 + DUR
while time.perf_counter() < end:
    val = ((rd(GPLEV1) & 0xffffffff) << 32) | (rd(GPLEV0) & 0xffffffff)
    diff = prev ^ val
    for p in range(28):
        if diff & (1 << p):
            edges[p] += 1
    prev = val
dt = time.perf_counter() - t0
mem.close()
os.close(fd)

print(f"muestreo {dt:.1f}s. Pines CON flancos:")
for p in sorted(edges):
    if edges[p]:
        print(f"  GPIO{p}: {edges[p]} flancos  (~{edges[p]/dt:.0f} Hz)")

# --- volcado de funcion/pull/nivel de cada pin (pinctrl, un pin por llamada)
print("\nEstado por pin (pinctrl get):")
for p in range(28):
    try:
        out = subprocess.run(
            ["pinctrl", "get", str(p)], capture_output=True, text=True).stdout
    except OSError as e:
        print(f"GPIO{p}: pinctrl no disponible ({e})")
        continue
    print(f"GPIO{p:>2}: {' '.join(out.split())}")
