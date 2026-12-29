#!/usr/bin/env python3
"""Muestreo pasivo de GPIO BCM seleccionados, sin cambiar mux ni pulls.

Uso: sudo python3 gpio-scan.py <segundos> <GPIO> [GPIO ...]
Asegura primero que las tensiones sean compatibles con el Pi y que los pines
estén reservados para la medición. Los resultados son transiciones, no pulsos;
una línea plana no basta para identificar una señal PWM o un tacómetro.
"""
import mmap
import os
import struct
import sys
import time

if len(sys.argv) < 3:
    sys.exit("Uso: gpio-scan.py <segundos> <GPIO> [GPIO ...]")
try:
    duration = float(sys.argv[1])
    pins = sorted(set(int(arg) for arg in sys.argv[2:]))
except ValueError:
    sys.exit("Duración y GPIO deben ser números.")
if not (0 < duration <= 60) or any(pin < 0 or pin > 27 for pin in pins):
    sys.exit("Usa una duración entre 0 y 60 s y GPIO BCM 0-27.")

mask = sum(1 << pin for pin in pins)
edges = {pin: 0 for pin in pins}
fd = os.open("/dev/gpiomem", os.O_RDONLY | os.O_SYNC)
try:
    with mmap.mmap(fd, 4096, flags=mmap.MAP_SHARED, prot=mmap.PROT_READ) as mem:
        def levels():
            return struct.unpack_from("<I", mem, 0x34)[0] & mask

        last = levels()
        samples = 0
        start = time.perf_counter()
        while time.perf_counter() - start < duration:
            value = levels()
            samples += 1
            changed = value ^ last
            while changed:
                bit = changed & -changed
                edges[bit.bit_length() - 1] += 1
                changed ^= bit
            last = value
        elapsed = time.perf_counter() - start
finally:
    os.close(fd)

print(f"Muestreo pasivo: {elapsed:.2f} s, {samples / elapsed / 1000:.0f} kS/s")
print("GPIO  nivel  transiciones/s  RPM estimadas (2 pulsos/vuelta)")
for pin in pins:
    transitions_per_s = edges[pin] / elapsed
    print(f"{pin:<5} {'alto' if last & (1 << pin) else 'bajo':<6} "
          f"{transitions_per_s:>14.1f}  {transitions_per_s * 15:>10.0f}")
