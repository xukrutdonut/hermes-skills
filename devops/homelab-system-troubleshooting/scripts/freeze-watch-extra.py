#!/usr/bin/env python3
"""Extras para freeze-watch: atribucion de IO, tareas en D y disparo de sysrq-w.

Instalar en /usr/local/sbin/freeze-watch-extra.py (root, 755) y llamarlo desde
snapshot() de freeze-watch.sh. Emite lineas con prefijo (disk:/dstate:/io-top:/
STALL:) que quedan en /var/log/freeze-watch.log junto al resto del snapshot.

Mantiene estado en /run/freeze-watch/ para calcular deltas entre ejecuciones
(el intervalo real es el del snapshot, ~15 s).

Por que existe: el snapshot original no decia QUIEN generaba el IO ni que
tareas estaban bloqueadas, asi que un atasco de disco parecia un cuelgue
misterioso. Con esto, el ultimo bloque del log dice si fue IO y de quien.

sysrq-w: vuelca al journal los stacks de las tareas en D-state (lo mismo que
'INFO: task ... blocked for more than N seconds' pero sin esperar 120 s).
Requiere /proc/sys/kernel/sysrq != 0 y se limita a 1 volcado cada 5 min.
"""
import os
import re
import time

STATE = "/run/freeze-watch"
os.makedirs(STATE, exist_ok=True)
DISK = os.path.join(STATE, "diskstat")
PROC = os.path.join(STATE, "procio")
STALL = os.path.join(STATE, "last_sysrq")
INTERVAL = 15


def read_disks():
    out = {}
    try:
        for line in open("/proc/diskstats"):
            f = line.split()
            name = f[2]
            if re.match(r"^(sd[a-z]+|nvme\d+n\d+|mmcblk\d+|dm-\d+|md\d+)$", name):
                out[name] = (int(f[3]), int(f[5]), int(f[9]))  # reads, sectors_read, sectors_written
    except Exception:
        pass
    return out


def read_procs():
    out = {}
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            kv = dict(l.split(": ") for l in open(f"/proc/{p}/io").read().strip().split("\n"))
            cmd = open(f"/proc/{p}/comm").read().strip()
            out[p] = (int(kv.get("read_bytes", 0)), int(kv.get("write_bytes", 0)), cmd)
        except Exception:
            pass
    return out


def prev(path):
    try:
        d = {}
        for line in open(path):
            k, *v = line.split()
            d[k] = tuple(int(x) for x in v)
        return d
    except Exception:
        return {}


def save(path, d):
    try:
        with open(path + ".new", "w") as f:
            for k, v in d.items():
                f.write(" ".join([k] + [str(x) for x in v]) + "\n")
        os.replace(path + ".new", path)
    except Exception:
        pass


def main():
    disks = read_disks()
    procs = read_procs()
    pd, pp = prev(DISK), prev(PROC)
    save(DISK, disks)
    save(PROC, procs)

    parts = []
    for name, (r, rs, ws) in disks.items():
        if name in pd:
            dr = (r - pd[name][0]) / INTERVAL
            drs = (rs - pd[name][1]) * 512 / INTERVAL / 1048576
            dws = (ws - pd[name][2]) * 512 / INTERVAL / 1048576
            if dr or drs or dws:
                parts.append(f"{name} {dr:.0f}iops R{drs:.1f}MB/s W{dws:.1f}MB/s")
    print("disk: " + (" | ".join(parts) if parts else "idle"))

    ds = []
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            st = open(f"/proc/{p}/stat").read().split()[2]
            if st == "D":
                ds.append(f"{open(f'/proc/{p}/comm').read().strip()}({p})")
        except Exception:
            pass
    print("dstate: " + (f"{len(ds)} -> " + ",".join(ds[:10]) if ds else "0"))

    rows = []
    for p, (r, w, cmd) in procs.items():
        if p in pp:
            rows.append((r - pp[p][0] + w - pp[p][1], r - pp[p][0], w - pp[p][1], cmd, p))
    rows.sort(reverse=True)
    top = [f"{cmd}({p}) R{r//1024}K W{w//1024}K" for tot, r, w, cmd, p in rows[:3] if tot > 1048576]
    print("io-top: " + (" | ".join(top) if top else "nada>1MB"))

    try:
        m = re.search(r"full avg10=([\d.]+)", open("/proc/pressure/io").read())
        full = float(m.group(1)) if m else 0.0
        last = 0.0
        try:
            last = float(open(STALL).read().split()[0])
        except Exception:
            pass
        if full > 40 and time.time() - last > 300:
            with open(STALL, "w") as f:
                f.write(f"{time.time()} {full}")
            try:
                with open("/proc/sysrq-trigger", "w") as f:
                    f.write("w")
                print(f"STALL: io full avg10={full} -> sysrq-w volcado (stacks en journal)")
            except Exception as e:
                print(f"STALL: io full avg10={full} (sysrq-w fallo: {e})")
    except Exception:
        pass


if __name__ == "__main__":
    main()
