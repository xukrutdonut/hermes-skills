# Control del ventilador de la V100 (rpi3b-1 .101)

El ventilador de la V100 lo gobierna un Pi aparte, no Khazad-dum: rpi3b-1
(`192.168.0.101`). El host de la GPU solo publica telemetria.

## Piezas

| pieza | ruta |
|---|---|
| servicio | `v100-fan.service` en .101 (systemd, root; `sudo` sin password para `arkantu`) |
| controlador | `/opt/v100-fan/fanctl.py` |
| entorno | `/etc/default/v100-fan` (unica fuente de tuning; `V100_*`) |
| estado | `/run/v100-fan/state.json` (duty, target, temp, temp_ema, mode, source, throttle, pwm_driver) |
| override manual | `/run/v100-fan/duty` (`echo <0-100> \| sudo tee ...`; existe -> `source=manual`, borrar para soltar) |
| telemetria GPU | `http://192.168.0.100:9101/temp` -> `{ok,temp,mem_temp,power_w,sm_mhz,util,throttle_mask,mem_used_mib}` |
| PWM hardware | `/sys/class/pwm/pwmchip0/pwm0/` (overlay `pwm-2chan`, GPIO12, 25 kHz = period 40000 ns, push-pull, polaridad normal) |

Tras `systemctl restart v100-fan` los primeros 25 s (`TACH_GRACE`) el servicio
esta en modo seguro con el PWM al 100 %. `/run/v100-fan` es `RuntimeDirectory`:
se limpia en cada reinicio (el override manual desaparece).

Ventilador actual: **Noctua NF-F12 industrialPPC-3000 PWM** (3000 rpm). El
tacometro (GPIO23) no da pulsos con este cableado: `V100_TACH_ENABLE=0`, no hay
lazo por rpm; el control es temperatura -> duty. `rpm`/`hz` en `state.json`
salen 0 y no son un fallo.

## Reglas de control (lazo por temperatura objetivo)

La rampa fija vieja (`TEMP_QUIET`/`TEMP_HOT`) pedia ~62 % a 68 °C y dejaba el
ventilador en ~79 % (~2400 rpm) para mantener 68-70 °C. El controlador ahora
busca el **duty minimo que sostiene la temperatura**:

- `V100_TEMP_TARGET` (obs. 75 °C), `V100_TEMP_BAND` (2.0) sobre
  `max(temp, mem_temp)`; `V100_TEMP_CRIT` (81) escala a 100 %.
- Media exponencial `V100_TEMP_EMA` (0.2 por ciclo de 2 s) antes de decidir:
  **sin EMA el lazo bombea** (duty 43 -> 100 en ciclos alternos) porque la
  telemetria salta +-2-4 °C entre muestras y el escalon sube rapido / baja lento.
- Sube proporcional al exceso (`V100_FAN_KP`, tope `V100_SLEW_UP_MAX` por
  ciclo) y baja despacio (`V100_SLEW_DOWN` 0.5 %/ciclo) cuando sobra margen.
- Suelo `V100_DUTY_MIN=20` (~600-700 rpm). Escaladas de seguridad que mandan
  sobre el ruido: bits termicos de `throttle_mask` -> 100 %, perdida de
  telemetria -> 70/100 %, host caido en frio -> duty 0, `host_muerto` -> min.
- No dispares `TEMP_CRIT` con una sola muestra cruda cerca del umbral de
  throttle: provoca saltos a 100 % y sobreenfriado; el bit 0x20 de throttle ya
  escala.

## Curva real medida (carga ~120 W, util 95-100 %)

| duty PWM | temp GPU resultante | notas |
|---|---|---|
| 20 % | sube a 81-82 °C | sin carga (42 W) se queda en 64-65 °C y es inaudible |
| 30 % | ~81-82 °C | throttle SW activo, SM baja a ~900 MHz |
| ~50 % | 77-79 °C | roza throttle |
| ~55-60 % | ~76 °C | equilibrio util |
| 74 % | 72-74 °C | estable |
| 100 % | 68-70 °C | techo de enfriamiento |

**Esta V100 hace throttle termico (SW, bit `0x20`) a 79-80 °C**, no a 85 °C:
para sostener relojes hay que mantenerla <= ~77 °C. `mem_temp` va +1-3 °C por
encima de `temp` y puede marcar picos de 83 °C. `0x4` (SW power cap) no es
temperatura y no debe usarse como disparo de seguridad.

## Pitfalls de medicion

- La constante termica es lenta (1-3 min). No juzgues un duty con <2 min: el
  mismo 70 % parece malo tras 75 s y se estabiliza en ~73 °C tras 2-3 min.
- La carga de la GPU varia (`power_w` 40-135 W, `util` con caidas): anota
  potencia/utilizacion junto a la temperatura o atribuiras a la temperatura la
  variacion de carga.
- `duty` en `state.json` es el aplicado; en lazo por temperatura el objetivo
  ya viene limitado por `target_duty()` y el slew exterior solo se aplica a
  override manual/telemetria (no duplicar la rampa).
- El aviso de tacometro sin pulsos estaba escrito cada ciclo (cada 2 s) y
  llenaba el journal; limitado a una linea cada 300 s.
