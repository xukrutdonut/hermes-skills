#!/usr/bin/env python3
"""power-watch: registra RAPL (potencia), temp de CPU, load y UPS para diagnosticar
el cuelgue por alimentacion a baja carga. Corre como root via systemd
(power-watch.service). Salida: /var/log/power-watch.log

Lineas:
  P <ts> pkg_w=<W> psys_w=<W> load1=<n> cpu_c=<C> [ups_vin=<V> ups_status=<S>]

PITFALL: energy_uj es root-only; ejecutado sin root la lectura falla en
silencio y las potencias salen 0 con la maquina cargada.
Despliegue (Khazad-dum, 2026-12-22):
  pkexec install -m 0755 power-watch.py /usr/local/bin/power-watch.py
  pkexec install -m 0644 power-watch.service /etc/systemd/system/power-watch.service
  pkexec systemctl daemon-reload && pkexec systemctl enable --now power-watch.service
"""
import time, os, glob, subprocess

LOG = "/var/log/power-watch.log"
PKG = "/sys/class/powercap/intel-rapl/intel-rapl:0/energy_uj"
PSYS = "/sys/class/powercap/intel-rapl/intel-rapl:1/energy_uj"
RANGE = 262143328850          # max_energy_range_uj de package-0 (para wrap)
INTERVAL = 0.5                # segundos entre muestras
UPS_EVERY = 20                # muestrear UPS cada ~10 s
FSYNC_EVERY = 2.0             # fsync cada ~2 s (supervivencia ante hang/corte)
UPS_NAME = os.environ.get("POWER_WATCH_UPS", "mi_sai")


def rd(path):
    try:
        return int(open(path).read().strip())
    except Exception:
        return None


def find_hwmon(name):
    for d in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            if open(os.path.join(d, "name")).read().strip() == name:
                return d
        except Exception:
            pass
    return None


def watt(prev, cur):
    if prev is None or cur is None:
        return None
    d = cur - prev
    if d < 0:
        d += RANGE
    return round(d / 1e6 / INTERVAL, 2)


def ups_read():
    try:
        out = subprocess.run(["upsc", UPS_NAME], capture_output=True,
                             text=True, timeout=5).stdout
        vin = stat = ""
        for ln in out.splitlines():
            if ln.startswith("input.voltage:"):
                vin = ln.split(":", 1)[1].strip()
            elif ln.startswith("ups.status:"):
                stat = ln.split(":", 1)[1].strip()
        return vin, stat
    except Exception:
        return "", ""


def main():
    ct = find_hwmon("coretemp")
    ctp = os.path.join(ct, "temp1_input") if ct else None
    with open(LOG, "a", buffering=1) as log:
        log.write("# power-watch start %s coretemp=%s interval=%ss\n"
                  % (time.strftime("%Y-%m-%d %H:%M:%S"), ct, INTERVAL))
        prev_p, prev_s = rd(PKG), rd(PSYS)
        n = 0
        last_sync = time.time()
        while True:
            time.sleep(INTERVAL)
            cur_p, cur_s = rd(PKG), rd(PSYS)
            try:
                load = open("/proc/loadavg").read().split()[0]
            except Exception:
                load = "?"
            t = rd(ctp)
            cpu_c = round(t / 1000.0, 1) if t is not None else None
            line = "P %s pkg_w=%s psys_w=%s load1=%s cpu_c=%s" % (
                time.strftime("%Y-%m-%d %H:%M:%S"),
                watt(prev_p, cur_p), watt(prev_s, cur_s), load, cpu_c)
            if n % UPS_EVERY == 0:
                vin, stat = ups_read()
                line += " ups_vin=%s ups_status=%s" % (vin, stat)
            log.write(line + "\n")
            prev_p, prev_s = cur_p, cur_s
            n += 1
            now = time.time()
            if now - last_sync >= FSYNC_EVERY:
                try:
                    log.flush()
                    os.fsync(log.fileno())
                except Exception:
                    pass
                last_sync = now


if __name__ == "__main__":
    main()
