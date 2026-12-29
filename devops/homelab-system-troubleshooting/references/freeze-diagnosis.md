# Freeze diagnosis — procedimiento rápido y patrones observados

Portado de `homelab-system-freeze-analysis` (fusionada 2026-12-18). Para el diagnóstico
en profundidad (pstore, C-states, RAM/IMC, USB4) ver `silent-halt-no-panic.md` y
`silent-halt-gt2.md`.

## Procedimiento (5 pasos)

1. Estado de servicios fallidos: `systemctl list-units --type=service --all | grep '● .*failed'`
2. Logs de freeze-watch: `/var/log/freeze-watch.log` (snapshot cada 15 s del estado pre-freeze)
3. Rangos de temperatura (>85 °C indica problema térmico):
   `sensors 2>/dev/null | grep -E 'Package id|Tctl|Composite'`
4. Patrones de carga y eventos kernel/audit:
   `cat /proc/loadavg` · `dmesg | grep -i -E 'freeze|hang|wait|interrupt'`
   · `journalctl -p err --since '<fecha>'`
5. Cascadas de servicios correlacionadas con el onset del freeze

## Patrones observados (medidos, no teóricos)

- **therald start-limit-hit ↔ escalada térmica a 89 °C**: correlación observada.
- **therald es incompatible con plataformas de escritorio**: diseñado para móviles/laptops;
  en desktop sale con `'Non mobile platform, exiting'` + `'THD engine init failed'` y entra en
  bucle restart-limit-hit. Fix: **enmascarar el servicio** (`systemctl mask thermald`).
  Tras enmascarar: bucle parado, temperaturas estables bajo umbral.
- **Crash de ninfer-serve** desplaza carga y exacerba el problema térmico.
- Picos >85 °C sin protección térmica disparan resets del sistema.
- Cascada típica: fallo de thermald → sobrecalentamiento → crash de otros servicios →
  freezes sostenidos.
- Referencias térmicas por hardware y patrones de cascada: los archivos
  `thermal-thresholds.md` y `service-cascade-patterns.md` que citaba la skill origen
  **nunca existieron**; este archivo es la fuente viva.

## Pitfalls

- RPi3B (.102/.104) SIN dbus: `systemctl` falla con 'Failed to connect to system scope
  bus'; usar dmesg/journal directamente.
- DietPi: `/var/log` es tmpfs — no hay forense de crashes en disco (ver
  `silent-halt-no-panic.md`, paso 9 de reparación de SD).
