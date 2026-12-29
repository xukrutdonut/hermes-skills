# Re-test sostenido de una GPU que wedgea (amdgpu Polaris, en contenedor)

Para validar una GPU que **se cuelga con cómputo sostenido** sin volver a
dejarla wedgeada. Caso de referencia: RX 480 (Polaris10) en Khazad-dum, que
wedgeaba tras ~10-13 min de inferencia Vulkan. Cuando wedgea, `unbind`/SBR **no**
recuperan (el ATOM BIOS no reinicializa) ⇒ **cold boot físico obligatorio**: caro
y solo lo puede hacer el usuario. Todo el diseño del test va orientado a abortar
ANTES de llegar ahí.

## 1. Instrumentar el kernel log es obligatorio, no opcional

Sin señal de kernel log, un watchdog es decorativo: el test puede wedgear la
tarjeta a ciegas. Comprobarlo ANTES de lanzar nada.

- Dentro de un contenedor **no hay `journalctl`** (imágenes sin systemd) y
  `dmesg` devuelve EPERM porque Docker no concede `CAP_SYSLOG` por defecto
  (mirar `CapEff` en `/proc/self/status`).
- Fix mínimo en el servicio (`docker-compose.yml`), luego **recrear** el
  contenedor (cambiar caps exige `docker compose up -d`, no basta un restart):

```yaml
services:
  mi-servicio-gpu:
    cap_add:
      - SYSLOG              # habilita dmesg dentro del contenedor
    devices:
      - /dev/kmsg:/dev/kmsg # lectura directa del ring buffer
    volumes:
      - /var/log/journal:/host-journal:ro   # journal del host, por si hay journalctl
```

- Verificación: `docker exec <c> sh -lc 'dmesg -T | tail -3'` debe devolver
  líneas, y el baseline de eventos fatales debe salir a 0 antes de empezar.

## 2. Orden de candidatos para leer el kernel log

1. `journalctl -k -b --no-pager` (host sin sudo si el usuario está en `adm`).
2. `journalctl -D /host-journal -k -b --no-pager` (anfitrión montado en ro).
3. `dmesg -T`.
4. `sudo -n dmesg -T`.

El código debe tratar "klog no accesible" como **aviso degradado**, no como
error: si no hay log, el canary de un chunk corto hace de prueba de vida y el
watchdog cae a centinelas alternativos (`devcoredump` + chunk colgado).

## 3. Watchdog correcto = baseline + delta, nunca match absoluto

Un `grep` sobre el buffer del kernel produce **falsos positivos** desde el primer
segundo. Patrón que funciona:

- Al arrancar el test, contar ocurrencias de cada patrón fatal (baseline).
- Durante el test, recontar cada ~1-1,5 s y disparar **solo si `delta > 0`**.
- Patrones fatales reales: `ring .* timeout`, `Disabling VM faults`,
  `GPU reset`, `[gfxhub] Page fault`.
- Para mensajes que se repiten en bucle al morir la SMU (`failed ret is 65535`)
  usar un umbral de spam (>N líneas nuevas), no el primer match.
- **Falso positivo clásico**: `GPU recovery disabled.` es ruido de INIT cuando
  el driver arranca con `gpu_recovery=0` (política deliberada para no empeorar
  hangs de Polaris). Sale 1-2 veces justo antes de
  `hwmgr_sw_init smu backed is polaris10_smu`. NO es fatal y no debe aparecer en
  el patrón de preflight ni en el watchdog.

Detalle importante de contabilidad: si el ring buffer del kernel da la vuelta y
pierde líneas antiguas, los conteos solo pueden **bajar**, nunca subir solos, así
que el delta positivo sigue siendo fiable.

## 4. Semántica de aborto y códigos de salida

- Abortar al primer evento fatal nuevo; **nunca reintentar** (cada submission
  nueva re-expira el ring timeout).
- Abortar también por degradación: `tg` por debajo del ~50 % de la referencia
  durante 2 chunks seguidos.
- Chunk colgado / la GPU no suelta el contexto ⇒ marcar wedge y exigir cold boot.
- Códigos: `0` ok · `2` abortado (timeout / degradación / evento de GPU) ·
  `3` wedge (cold boot) · `4` preflight sucio · `5` otro test en marcha (flock).

## 5. Preflight del sistema antes de tocar la GPU

- `journalctl -k -b` limpio: 0 `ring .* timeout` / `Disabling VM faults` /
  `GPU reset` / page faults de gfxhub.
- `devcoredump` vacío (`/sys/class/drm/card*/device/devcoredump/`).
- `pp_dpm_sclk` poblado (si está vacío, la SMU está muerta → cold boot).
- GPU libre: desalojar servidores de inferencia antes de medir.
- **Prohibido `vulkaninfo`** en una máquina con este historial: un
  `vulkaninfo --summary` fue lo que disparó el PRT → wedge. Nunca "comprobar"
  con él.
- Con la SMU muerta, las lecturas de hwmon (temp/fan/potencia) devuelven basura
  o spam; usar solo atributos DRM (`/sys/class/drm/.../mem_info_vram_used`,
  `pp_dpm_sclk`) por sysfs. `gpu_busy_percent` miente (0 %) en cómputo Vulkan
  Polaris; para carga real, `radeontop` y solo con la GPU sana.
- Un contenedor atascado con un proceso en estado `D` sobre el ioctl de la GPU
  no se puede parar ni recrear (`did not receive an exit event`); se limpia solo
  con cold boot. No perder tiempo con `docker stop/rm -f`.

## 6. Carga del test sostenido

- Reproducir el disparador documentado: **submits largos y frecuentes**, p.ej.
  chunks `-p 512 -n 1024 -r 1` en bucle hasta agotar los minutos pedidos, con
  cooldown corto entre chunks (3 s). Contraste con el bench normal de "carga
  mínima" (`-p 64 -n 32 -r 1 -b 64 -ub 16`), que por diseño NO ejercita el fallo.
- Documentar las mitigaciones activas en el entorno (`GGML_VK_MAX_NODES_PER_SUBMIT=1`,
  `GGML_VK_DISABLE_ASYNC=1`) y dejar el test paramétrico para poder hacer ablation.

## 7. Honestidad del veredicto (importante para el usuario)

"Aguantó N minutos **con** mitigación" **no** prueba que la mitigación sea la
causa de que aguante. Si el test pasa por encima del umbral documentado, el
veredicto correcto es "no reproducida con la config actual", y hay que decir
explícitamente que la **ablation** (repetir sin las variables de mitigación)
queda pendiente y que un fallo en ella exige cold boot. Presentarlo como decisión
del usuario, no lanzarla por iniciativa propia: el coste del fallo es un reinicio
físico.

## 8. Evidencia mínima a guardar

- Informe máquina-legible por corrida (`.json`) + un `.md` legible, más un
  `.jsonl` acumulativo para comparar entre corridas.
- Métricas: `pp`/`tg` primer chunk vs último (deriva térmica esperada ~5-10 %),
  VRAM pico, rango de `sclk` bajo carga, nº de eventos fatales, temp/fan al final.
- Comprobación post-test: kernel limpio, `devcoredump` vacío, SMU viva,
  contenedor `healthy`.
