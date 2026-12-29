# Desplegar un controlador de ventilador para GPU en dos hosts

Receta reutilizable: Pi (GPIO) como controlador, host de la GPU (telemetría) como
sensor. El ventilador es de 4 hilos y su línea PWM tiene pull-up de 5 V.

## 1. Sensor: exportador de telemetría en el host de la GPU

Un JSON con lo mínimo para decidir:

```json
{"ok": true, "ts": 1794328818.4, "temp": 68.0, "mem_temp": 67.0,
 "power_w": 44.38, "sm_mhz": 1230.0, "util": 0.0,
 "throttle_mask": "0x0000000000000000", "mem_used_mib": 28824.0}
```

- Origen: `nvidia-smi --query-gpu=temperature.gpu,temperature.memory,power.draw,
  clocks.sm,utilization.gpu,clocks_throttle_reasons.active,memory.used
  --format=csv,noheader,nounits`.
- Servidor HTTP en `:9101` con caché de 1 s. `ok:false` cuando el muestreo
  falla: el controlador lo trata como "sin telemetría".
- Servicio systemd con `ProtectSystem=strict`, `PrivateTmp=yes`.

## 2. Controlador en el Pi

Ficheros:

- `/opt/v100-fan/fanctl.py` (ver `scripts/fan-controller.py` de esta skill).
- `/etc/default/v100-fan`: parámetros leídos por `EnvironmentFile=-`.
- `/etc/systemd/system/v100-fan.service`:

```ini
[Unit]
Description=V100 fan controller (PWM0 GPIO12 25 kHz + tach GPIO23)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile=-/etc/default/v100-fan
ExecStart=/usr/bin/python3 /opt/v100-fan/fanctl.py
Restart=always
RestartSec=3
RuntimeDirectory=v100-fan
RuntimeDirectoryPreserve=yes
Nice=-5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

- `RuntimeDirectory=v100-fan` crea `/run/v100-fan` para el estado y el override;
  `RuntimeDirectoryPreserve=yes` lo sobrevive a reinicios del servicio.
- El estado se publica en `/run/v100-fan/state.json` (y en `http://<pi>:9102/state`
  solo con la variante `fan-controller.py`; la open-drain `fanctl-od.py` no
  implementa el servidor HTTP, lee el state.json por ssh).
- El override manual `/run/v100-fan/duty` es root por el RuntimeDirectory:
  escríbelo con `sudo -n sh -c 'echo 45 > /run/v100-fan/duty'`.

## 3. Política de seguridad eléctrica (lo que NO se negocia)

El controlador arranca en **modo seguro**: el pin PWM en alta impedancia y el
canal PWM apagado, de modo que manda el pull-up interno del ventilador y éste
corre al 100 %. Solo aplica PWM cuando el tacómetro responde.

Motivo medido: sin masa común, empujar PWM desde el Pi (3,3 V push-pull contra
una línea de 5 V con pull-up) deja el ventilador **más lento que a 100 %**:

| Estado del pin PWM | Temperatura GPU | Resultado |
|---|---|---|
| Pi empujando PWM | 86 C | throttling 0x20, clocks a 135 MHz |
| Alta impedancia | 62-65 C | 1380 MHz, sin throttling |

Reglas:

- Nunca pull-down sobre la línea PWM: es de 5 V, se ordenaría parada.
- `pinctrl set <pin> ip` **no** quita el pull: hay que añadir `pn` (pull none).
  `off` no es un valor de pull válido; `pn` es el correcto.
- El mux de PWM0 es `a0` (alt0). Con el pin en `ip` el pad no conmuta aunque
  escribas `duty_cycle`.
- El canal PWM debe existir: si `/sys/class/pwm/pwmchip0/pwm0` no está exportado
  (fichero ausente), re-exporta antes de escribir (`echo 0 > .../export`).

## 4. Red de seguridad en el host de la GPU

Un ventilador que no se puede regular no debe cocer la tarjeta. Guardián que
baja el límite de potencia cuando aparece throttling térmico:

- corte: `temp >= 78 C` o cualquier bit térmico de `throttle_mask`
  (`0x8` hw slowdown, `0x20`/`0x40` térmico sw/hw, `0x80` power brake) →
  `nvidia-smi -pl 120`
- recuperación: `temp <= 68 C` sin throttling → `nvidia-smi -pl 250`

Notas:

- `nvidia-smi -pl` necesita sudo y avisa de que la persistence mode está
  desactivada; activa `nvidia-smi -pm 1` para que el límite sobreviva.
- `clocks_throttle_reasons.active` devuelve bits, no una palabra: parsea con
  `int(x, 0) & máscara`.
- El guardián no sustituye al ventilador: es la red mientras el cableado no
  está listo.

## 5. Autodetección del pin de tacómetro

Si no sabes qué cable es el tacómetro, escucha los dos a la vez con el pin PWM
en alta impedancia (ventilador al 100 %, luego pulsará). El que da flancos a
25-270 Hz es el tacómetro; el otro es el PWM. Automatizable en el arranque del
controlador: 20 s de escucha, si ningún pin pulsa se queda en modo seguro.

## 6. Verificación (no vale "debería funcionar")

- GPU en carga sostenida y estable (no una lectura puntual): compara a misma
  carga y potencia, hasta plateau, con monitorización continua.
- Sin gpu-burn instalado, genera carga sostenida con el propio serving: bucle de
  peticiones consecutivas de decodificación larga (2048 tokens, 2 workers en
  cola) a la API OpenAI-compatible — reproduce el esfuerzo real que se protege.
- Lee `sm_mhz` junto a la temperatura: una GPU estrangulada por throttling
  muestra clocks muy por debajo del máximo aunque el consumo parezca alto.
- **No leas el pad para verificar el PWM**: con el pin muxed a `alt0`, `GPLEV0`
  no refleja la conmutación del PWM (devuelve 0 flancos o un nivel fijo).
  Verifica el efecto físico (rpm, o temperatura de la GPU bajo carga).
- Mide rpm antes y después de cada cambio de duty; el estado en sysfs solo
  prueba la orden.
- Confirma hash local/remoto del fichero, estado del servicio (`is-active`, no
  solo `is-enabled`) y el journal tras cada despliegue.
- Haz las esperas largas en segundo plano con notificación, o en lotes cortos:
  un bloque de varios minutos sin salida parece un cuelgue del agente.