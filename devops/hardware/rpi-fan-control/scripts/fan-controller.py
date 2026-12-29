#!/usr/bin/env python3
"""Controlador de ventilador de 4 hilos desde un Raspberry Pi (PWM0 + tacometro).

Diseno validado con un ARCTIC S12038-8K (4 hilos: negro GND, rojo +12 V,
amarillo tacometro open-collector, azul PWM de 5 V con pull-up interno):

  PWM  -> GPIO12 (pin fisico 32), hardware PWM0, 25 kHz, mux alt0
  TACH -> GPIO23 (pin fisico 16), leido por mmap en /dev/gpiomem

REGLA DE DISENO (la importante): el controlador NUNCA aplica PWM sin haber
verificado el tacometro. Sin masa comun entre Pi y ventilador, la senal PWM
del Pi no tiene referencia electrica y el ventilador NO la obedece: se queda
mas lento que a 100 %. Medido: empujando PWM la GPU subia a 86 C con
throttling 0x20 y clocks a 135 MHz; dejando el pin en alta impedancia (manda
el pull-up interno del ventilador) la GPU se estabilizo en 62-65 C a 1380 MHz
sin throttling. Por eso:

  - MODO SEGURO (sin pulsos de tacometro): el pin PWM queda en alta
    impedancia y el canal PWM apagado -> el ventilador va al 100 %. Hay mas
    ruido, pero la GPU no se calienta.
  - MODO PWM (el tacometro responde): se regula por temperatura con lazo
    cerrado por RPM, al minimo duty util.

El paso de uno a otro es automatico: basta con poner la masa comun.

Variables de entorno (todas opcionales):
  V100_PWM_PIN=12        GPIO del PWM (solo 12/13/18/19 hacen PWM por hardware)
  V100_TACH_PIN=23       GPIO del tacometro
  V100_PWM_HZ=25000      25 kHz para 4 hilos
  V100_TELEMETRY=...     JSON remoto con temp/power/sm_mhz/throttle_mask
  V100_INTERVAL=2.0      segundos entre iteraciones
  V100_HTTP_PORT=9102    endpoint local de estado (/state, /rpm, /duty)
  V100_PWM_INVERT=1      1 si hay MOSFET open-drain sobre la linea de 5 V
  V100_RPM_FLOOR=2500    rpm minimo util; por debajo se sube el duty
  V100_TACH_PULSES=2     pulsos por vuelta del tacometro

Override manual:  echo <0-100> > /run/v100-fan/duty   (borrar para soltar)
Estado:            /run/v100-fan/state.json
"""
import json
import logging
import mmap
import os
import struct
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PWMCHIP = "/sys/class/pwm/pwmchip0"
PWM = PWMCHIP + "/pwm0"
PWM_HZ = float(os.environ.get("V100_PWM_HZ", "25000"))
PERIOD_NS = int(round(1e9 / PWM_HZ))
URL = os.environ.get("V100_TELEMETRY", "http://192.168.0.100:9101/temp")
INTERVAL = float(os.environ.get("V100_INTERVAL", "2.0"))
MANUAL = "/run/v100-fan/duty"
STATE = "/run/v100-fan/state.json"
HTTP_PORT = int(os.environ.get("V100_HTTP_PORT", "9102"))

PWM_PIN = int(os.environ.get("V100_PWM_PIN", "12"))
TACH_PIN = int(os.environ.get("V100_TACH_PIN", "23"))
PULSES_PER_REV = int(os.environ.get("V100_TACH_PULSES", "2"))
PWM_INVERT = int(os.environ.get("V100_PWM_INVERT", "0"))
RPM_FLOOR = float(os.environ.get("V100_RPM_FLOOR", "2500"))

MIN_DUTY, MAX_DUTY = 30, 100        # un 4 hilos no arranca por debajo de ~25 %
STEP_UP, STEP_DOWN = 10, 5
FAIL_WARN, FAIL_MAX = 3, 15         # ticks sin telemetria -> 70 % -> 100 %
TACH_MIN_RPM = 100.0
TACH_GRACE = 25
SAFE_RELOG = 60
DETECT_WINDOW = 20.0

# (temp_c, duty_pct, rpm_objetivo)
CURVE = [(40, 30, 2200), (50, 33, 2500), (58, 40, 3200),
         (64, 50, 4200), (68, 60, 5200), (72, 72, 6400),
         (76, 88, 7400), (80, 100, 8200)]

THERMAL_BITS = 0x8 | 0x20 | 0x40 | 0x80

log = logging.getLogger("fan")


def w(path, val):
    with open(path, "w") as f:
        f.write(str(int(val)))


# --------------------------------------------------------------------- PWM
_applied = {"duty": -1, "safe": False}


def pwm_hw_ready():
    """Exporta el canal si no existe y deja el PWM listo (periodo primero)."""
    if not os.path.isdir(PWM):
        try:
            w(PWMCHIP + "/export", 0)
        except OSError as e:
            log.error("export pwm0: %s", e)
        time.sleep(0.3)
    w(PWM + "/enable", 0)
    w(PWM + "/period", PERIOD_NS)     # el duty debe ser <= period
    w(PWM + "/duty_cycle", 0)


def mux_pwm():
    try:
        subprocess.run(["pinctrl", "set", str(PWM_PIN), "a0"],
                       capture_output=True, text=True, timeout=5)
    except Exception as e:
        log.warning("pinctrl mux GPIO%d: %s", PWM_PIN, e)


def mux_release():
    """Alta impedancia real: 'ip' + 'pn' (pull none). 'ip' a secas conserva el
    pull anterior; 'off' no existe como pull en esta version de pinctrl.
    El canal PWM se apaga para que el hardware no siga driveando el pad."""
    try:
        subprocess.run(["pinctrl", "set", str(PWM_PIN), "ip", "pn"],
                       capture_output=True, text=True, timeout=5)
    except Exception as e:
        log.warning("pinctrl release GPIO%d: %s", PWM_PIN, e)
    try:
        w(PWM + "/enable", 0)
    except OSError:
        pass
    _applied["duty"] = -1


def set_duty(pct):
    """Con MOSFET open-drain (V100_PWM_INVERT=1) el MOSFET conduce el tiempo
    que el ventilador debe estar parado: el duty PWM es el complementario."""
    pct = max(0, min(MAX_DUTY, pct))
    want = (100 - pct) if PWM_INVERT else pct
    duty = int(PERIOD_NS * want / 100.0)
    if duty == _applied["duty"] and not _applied["safe"]:
        return
    w(PWM + "/duty_cycle", duty)
    if _applied["duty"] <= 0:
        w(PWM + "/enable", 1)
    _applied["duty"] = duty
    log.info("duty %3d%% (pwm %d%%)", pct, want)


def enter_safe(reason):
    if _applied["safe"]:
        return
    mux_release()
    _applied["safe"] = True
    log.warning("MODO SEGURO (%s): pin PWM en alta impedancia, ventilador al 100%%",
                reason)


def exit_safe():
    if not _applied["safe"]:
        return
    mux_pwm()
    pwm_hw_ready()
    _applied["safe"] = False
    log.info("tacometro verificado: PWM activo")


# -------------------------------------------------------------------- tach
class Tach:
    """Contador de flancos del tacometro por mmap de /dev/gpiomem."""

    GPFSEL = 0x00
    GPLEV0 = 0x34
    GPPUD = 0x94
    GPPUDCLK0 = 0x98

    def __init__(self, pin):
        self.pin = pin
        self.rpm = 0.0
        self.hz = 0.0
        self._fd = os.open("/dev/gpiomem", os.O_RDWR | os.O_SYNC)
        self._mem = mmap.mmap(self._fd, 4096, mmap.MAP_SHARED,
                              mmap.PROT_READ | mmap.PROT_WRITE)
        self._setup_input()

    def _rd(self, off):
        return struct.unpack_from("<I", self._mem, off)[0]

    def _wr(self, off, val):
        struct.pack_into("<I", self._mem, off, val)

    def _setup_input(self):
        reg = self.GPFSEL + (self.pin // 10) * 4
        sh = (self.pin % 10) * 3
        self._wr(reg, self._rd(reg) & ~(7 << sh))       # entrada
        self._wr(self.GPPUD, 2)                         # pull-up
        time.sleep(0.0002)
        self._wr(self.GPPUDCLK0 + (self.pin // 32) * 4, 1 << (self.pin % 32))
        time.sleep(0.0002)
        self._wr(self.GPPUD, 0)
        self._wr(self.GPPUDCLK0 + (self.pin // 32) * 4, 0)

    def sample(self, dur=1.0):
        mask = 1 << self.pin
        last = bool(self._rd(self.GPLEV0) & mask)
        edges = 0
        t0 = time.perf_counter()
        end = t0 + dur
        while time.perf_counter() < end:
            v = bool(self._rd(self.GPLEV0) & mask)
            if v != last:
                edges += 1
                last = v
        dt = time.perf_counter() - t0
        self.hz = edges / dt if dt > 0 else 0.0
        self.rpm = self.hz * 60.0 / PULSES_PER_REV
        return self.rpm

    def close(self):
        try:
            self._mem.close()
            os.close(self._fd)
        except OSError:
            pass


def detect_tach_pin(candidates, window=DETECT_WINDOW):
    """Escucha a la vez los pines candidatos y devuelve el que pulsa.
    Sirve para averiguar fisicamente que cable es el tacometro."""
    tachs = []
    for p in candidates:
        try:
            tachs.append((p, Tach(p)))
        except OSError as e:
            log.warning("no se pudo leer GPIO%d: %s", p, e)
    if not tachs:
        return None, []
    log.info("detectando pin de tacometro en %s (%.0f s)...",
             [p for p, _ in tachs], window)
    counts = {p: 0 for p, _ in tachs}
    end = time.time() + window
    while time.time() < end:
        for p, t in tachs:
            counts[p] += t.sample(0.5)
    best = max(counts, key=lambda p: counts[p])
    if counts[best] == 0:
        log.warning("ningun pin da pulsos: sigue sin masa comun Pi<->ventilador")
        for p, t in tachs:
            t.close()
        return None, []
    log.info("tacometro detectado en GPIO%d (%d flancos en %.0f s)",
             best, counts[best], window)
    for p, t in tachs:
        if p != best:
            t.close()
    return best, [t for p, t in tachs if p == best]


# ------------------------------------------------------------------- curva
def curve(temp):
    """(duty_pct, rpm_objetivo) para una temperatura de GPU."""
    if temp is None:
        return None, None
    if temp <= CURVE[0][0]:
        return CURVE[0][1], CURVE[0][2]
    if temp >= CURVE[-1][0]:
        return CURVE[-1][1], CURVE[-1][2]
    for (t0, d0, r0), (t1, d1, r1) in zip(CURVE, CURVE[1:]):
        if t0 <= temp <= t1:
            f = (temp - t0) / (t1 - t0)
            return d0 + (d1 - d0) * f, r0 + (r1 - r0) * f
    return CURVE[-1][1], CURVE[-1][2]


def thermal_alert(mask):
    try:
        return bool(int(str(mask), 0) & THERMAL_BITS)
    except (TypeError, ValueError):
        return False


def telemetry():
    try:
        with urllib.request.urlopen(URL, timeout=3) as r:
            j = json.load(r)
        return j if j.get("ok") else None
    except Exception as e:
        log.debug("telemetria: %s", e)
        return None


def manual_duty():
    try:
        with open(MANUAL) as f:
            return max(0, min(MAX_DUTY, float(f.read().strip())))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ estado
_state = {"duty": 100, "target": 0, "rpm": 0.0, "hz": 0.0, "temp": None,
          "mode": "iniciando", "source": "init", "tach_pin": None,
          "throttle": None, "ts": 0.0}


def publish():
    try:
        with open(STATE, "w") as f:
            json.dump(_state, f)
    except OSError:
        pass


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/state", "/"):
            body = json.dumps(_state).encode()
        elif p == "/rpm":
            body = json.dumps({"rpm": _state["rpm"], "hz": _state["hz"]}).encode()
        elif p == "/duty":
            body = json.dumps({"duty": _state["duty"], "target": _state["target"],
                               "mode": _state["mode"]}).encode()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_http():
    def run():
        try:
            ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), H).serve_forever()
        except Exception as e:
            log.warning("http :%d: %s", HTTP_PORT, e)
    threading.Thread(target=run, daemon=True).start()


def main():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%H:%M:%S")
    os.makedirs("/run/v100-fan", exist_ok=True)

    # Arranque en MODO SEGURO: ventilador al 100 % hasta que el tacometro
    # demuestre que hay referencia electrica con el Pi.
    mux_release()
    pwm_hw_ready()
    _applied["safe"] = True
    log.info("iniciando: %s, periodo %d ns (%.0f kHz), pwm=GPIO%d tach=GPIO%d",
             URL, PERIOD_NS, PWM_HZ, PWM_PIN, TACH_PIN)

    tach = None
    tach_pin = TACH_PIN
    start_http()

    target, fails, last = MIN_DUTY, 0, None
    start = time.time()
    last_safe_log = 0.0
    verified = False
    detecting = True

    while True:
        man = manual_duty()
        j = telemetry()
        temp = (j or {}).get("temp")
        if man is not None:
            target, source = man, "manual"
            fails = 0
        elif j is None:
            fails += 1
            source = "fallo(%d)" % fails
            if fails >= FAIL_MAX:
                target = MAX_DUTY
            elif fails >= FAIL_WARN:
                target = max(target, 70)
            log.warning("sin telemetria (%d): duty objetivo %d%%", fails, target)
        else:
            fails = 0
            source = "temp"
            last = j
            d, _ = curve(temp)
            if d is not None:
                target = d
            if thermal_alert(j.get("throttle_mask")):
                target = MAX_DUTY

        if detecting:
            detected, tachs = detect_tach_pin([TACH_PIN, PWM_PIN])
            if detected is not None:
                tach = tachs[0]
                tach_pin = detected
                verified = True
                exit_safe()
            detecting = False

        rpm, hz = 0.0, 0.0
        if tach is not None:
            rpm = tach.sample(1.0)
            hz = tach.hz
        elif not verified and (time.time() - start) > 300:
            detecting = True          # reintento de deteccion
            start = time.time()
        if not verified and rpm >= TACH_MIN_RPM:
            verified = True
            exit_safe()
        elif verified and rpm == 0.0 and (time.time() - start) > TACH_GRACE:
            verified = False
            enter_safe("tacometro sin pulsos")

        if not verified:
            mode = "seguro (ventilador 100%)"
            new = None
            if (time.time() - last_safe_log) > SAFE_RELOG:
                last_safe_log = time.time()
                log.warning("MODO SEGURO: sin tacometro -> ventilador al 100%%; "
                            "falta masa comun Pi<->ventilador")
        else:
            mode = "pwm"
            _, rpm_obj = curve(temp)
            if rpm_obj and source == "temp":
                if rpm > rpm_obj * 1.08:
                    target = max(MIN_DUTY, target - 4)
                elif rpm < rpm_obj * 0.92:
                    target = min(MAX_DUTY, target + 4)
            if RPM_FLOOR > 0 and 0 < rpm < RPM_FLOOR:
                target = max(target, MIN_DUTY)
            cur = _applied["duty"]
            cur_pct = 0 if cur < 0 else cur * 100.0 / PERIOD_NS
            if PWM_INVERT:
                cur_pct = 100 - cur_pct
            delta = target - cur_pct
            if abs(delta) <= 1:
                new = target
            else:
                new = cur_pct + (min(STEP_UP, delta) if delta > 0
                                 else max(-STEP_DOWN, delta))
            set_duty(new)

        _state.update(duty=round(new, 1) if new is not None else 100,
                      target=round(target, 1), rpm=round(rpm, 1), hz=round(hz, 1),
                      temp=temp, mode=mode, source=source, tach_pin=tach_pin,
                      throttle=(last or {}).get("throttle_mask"),
                      ts=time.time())
        publish()
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()