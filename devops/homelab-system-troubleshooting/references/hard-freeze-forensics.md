# Hard freeze forensics (no trace, no logs, dead for hours)

Use when a machine froze hard: journal cut mid-sentence, no oops/MCE/panic,
`pstore` empty, and it stayed dead until someone power-cycled it. Goal is
(a) decide what layer failed, (b) make sure the NEXT freeze leaves evidence.

## 0. ¿Se colgó la sesión del agente o la máquina entera?

La pregunta del usuario («se congeló la sesión anterior / me encontré el equipo
congelado») son dos fallos distintos y se contestan con datos distintos ANTES
de diagnosticar hardware. No respondas "sin evidencia de bloqueo" sin haber
mirado el reloj de los tres registros: journal, sampler y sesión del agente.

```bash
date; uptime; who -b                       # boot actual
journalctl --list-boots --no-pager | tail -10   # 'last' puede no existir en Ubuntu
journalctl -b -1 -o short-iso --no-pager | tail -5 | cut -c1-160
grep -a "^=====" /var/log/freeze-watch.prevboot.log | tail -3
ls -la /var/log/freeze-watch.*-*.log 2>/dev/null   # archivo por boot (preferido)
```

Tres relojes, y el orden importa:

1. **Journal del boot muerto**: si la última línea es chat normal (CRON, 
   `ssh: connect ... No route to host`, peticiones GIN de ollama) y no hay
   `systemd-shutdown`/`Journal stopped`, murió en vuelo.
2. **Sampler** (`/var/log/freeze-watch.<boot_id>.log` del boot muerto, o
   `freeze-watch.prevboot.log` en instalaciones viejas): su último bloque lleva
   `date`,
   `up=` y hace fsync, así que **acota el instante del cuelgue mejor que el
   journal** — suele ser 5–20 s posterior a la última línea del journal. Ese
   timestamp es el que se le da al usuario. Si el fichero del boot muerto no
   existe, es que un segundo reset lo pisó: dilo (§6.3) en vez de concluir que
   no había sampler.
3. **Sesión de Hermes**: `~/.hermes/state.db` (tablas `sessions` con
   `started_at`/`last_activity_at` y `messages.timestamp`) dice si la sesión
   anterior terminó con respuesta final o se quedó a medias. Lee con python
   (`sqlite3` CLI no siempre está instalado):

```python
c=sqlite3.connect('/home/arkantu/.hermes/state.db')
c.execute("select id,started_at,last_activity_at,end_reason,substr(title,1,40) from sessions order by started_at desc limit 8")
c.execute("select role,substr(content,1,120),timestamp,tool_name from messages where session_id=? order by timestamp desc limit 4",(sid,))
```

Si el último mensaje de esa sesión es un `assistant` con respuesta completa,
la sesión **no** se colgó: terminó, y el cuelgue posterior es de la máquina. Si
el último es un `tool` cuyo output dice `exit_code: -15` / SIGTERM o no hay
mensaje final, sí hubo corte en vuelo.

Heartbeat indirecto del proceso del agente en `~/.hermes/logs/agent.log`
(binario para grep: usa `grep -a`): los keepalive SSE al MCP son un POST cada
3 min a `127.0.0.1:<puerto>/messages/`. Una cadena ininterrumpida de esos POST
hasta pocos segundos antes del cuelgue y **cero** entradas que no sean
`httpx2` en esa franja significan agente vivo pero **ocioso**: ninguna tool en
vuelo, así que el cuelgue no se puede atribuir a lo que estaba haciendo el
agente. Dilo explícitamente; es la diferencia entre "falló mi trabajo" y "la
plataforma se cayó sola".

## 1. Rule out "generalized" before touching the frozen host

When the user says the whole thing went down, check the other nodes first:

```bash
for ip in 101 105 193 80; do
  echo -n "192.168.0.$ip: "; ping -c1 -W1 192.168.0.$ip >/dev/null 2>&1 && echo OK || echo FAIL
done
ssh <node> 'uptime; who -b'
```

Multi-day uptimes on the rest = a single-host crash, not a power/network event.
Say so explicitly; it changes the whole diagnosis.

## 2. Classify every boot: clean or abrupt

```bash
journalctl --list-boots --no-pager | tail -10
for b in -6 -5 -4 -3 -2 -1; do
  echo -n "boot $b: "; journalctl -b $b --no-pager -n 1 | sed 's/.*hostname //' | cut -c1-80
done
```

A boot whose last line is `systemd-journald: Journal stopped` /
`systemd-shutdown` ended cleanly. A boot whose last line is ordinary chat
(`bash[...]: ssh: connect ... No route to host`, CRON, snapd) died in flight.
That single check tells you how many real events you are dealing with.

PITFALL que da una tabla falsa: contar `grep -c "Reached target.*Shutdown"`
para decidir si un boot fue limpio. El `shutdown.target` también aparece al
cerrar una **sesión de usuario** (`systemd-logind: Removed session N`), así que
todos los boots salen con 3 coincidencias y los abruptos parecen limpios.
Clasifica mirando el **tail** del boot (`journalctl -b N -o short-iso | tail -5`),
nunca por la presencia de palabras de apagado en cualquier parte del log.

Cuenta además cuántos boots terminan así: cinco boots seguidos con la misma
cola de chat no son cinco cuelgues distintos que investigar por separado, es
un solo patrón recurrente y lo que hay que reportar es la frecuencia
(«1–2 al día desde el día X»), no el evento suelto.

Un boot que dura **1–2 minutos** y muere en medio del arranque de contenedores
es otro evento, no un reinicio fallido del usuario: míralo como cuelgue propio
(últimas líneas de kernel contadas en segundos antes del corte) y ten en cuenta
que ese segundo arranque sobrescribe la evidencia del primero si el sampler
solo guarda `.prevboot` (§6.3). Antes de dar por bueno el parte, comprueba
cuántos boots de la lista tienen final abrupto y con qué duración.

**La duración NO clasifica el boot; la cola sí.** Un boot de 19 s que termina en
`Journal stopped` / `Received SIGTERM from PID 1 (systemd-shutdow)` /
`dnsmasq[...]: exiting on receipt of SIGTERM` es un apagado pedido — reinicio
del usuario, sesión en el menú de BIOS, cambio de placa — por corto que sea, y
no cuenta como cuelgue. Suma solo los boots de cola abrupta: mezclar los dos
tipos infla el parte (medido: 8 boots «sospechosos» de una semana eran 4
cuelgues + 4 reinicios durante trabajo de firmware).

## 3. Per-boot symptom counters (before/after a change)

```bash
for b in -6 -5 -4 -3 -2 -1; do
  ini=$(journalctl -b $b -o short-iso --no-pager | head -1 | cut -d' ' -f1)
  fin=$(journalctl -b $b -o short-iso --no-pager | tail -1 | cut -d' ' -f1)
  ker=$(journalctl -b $b -k --no-pager | grep -m1 -o "Linux version [0-9][^ ]*")
  n=$(journalctl -b $b -k --no-pager | grep -c "<symptom pattern>")
  last=$(journalctl -b $b -k -o short-iso --no-pager | grep "<symptom pattern>" | tail -1 | cut -d' ' -f1)
  printf "%s | %s -> %s | %s | n=%s | last=%s\n" "$b" "${ini:0:16}" "${fin:0:16}" "$ker" "$n" "${last:0:16}"
  done
```

This is how you prove a workaround did or did not take effect: same kernel,
same symptom count; new kernel, zero. Comparing "last symptom time" against
"boot end time" also shows whether the symptom clusters in the final minutes
(causal) or is unrelated background noise.

### Sweep the WHOLE dead boot for precursors before calling it "no trace"

A hard halt usually leaves nothing, but it sometimes leaves one event minutes
earlier that gets lost when you read only the last seconds. Before writing "sin
rastro", walk the dead boot looking for hardware events:

```bash
journalctl -b -1 --no-pager | grep -iE "NVRM|Xid|fallen off|AER|blk_update|I/O error|link is down|reset|thermal" | tail -20
```

A GPU Xid / PCIe link fall **minutes** before the cut (measured: 3 min 48 s) is
the only prior evidence a silent halt ever gives, and the §3 counter is what
correlates it (last symptom vs boot end). Two rules when reporting it: check
whether the same event also appears in boots that SURVIVED (it did — a boot with
the same Xid ran a full day and shut down cleanly), so it is the strongest lead
for *that* halt and not the explanation of all of them; and name the plausible
mechanism instead of only the symptom (a CPU wedged on a non-posted access to a
dead endpoint fits the total silence, because not even the error handler gets to
run).

## 4. Rule out what would have left a record

```bash
journalctl -b -1 -k --no-pager | grep -icE "mce|machine check|Hardware Error"
journalctl -b -1 -k --no-pager | grep -iE "lockup|panic|oops|BUG:|hung task"
sudo ls -la /sys/fs/pstore/      # root only; needs the efi_pstore module
cat /proc/sys/kernel/nmi_watchdog
sysctl kernel.panic kernel.hung_task_panic kernel.softlockup_panic kernel.hardlockup_panic kernel.panic_on_oops
```

Empty `pstore` + zero MCE + zero lockup/oops means the kernel never ran again
after the freeze instant — nothing was logged because nothing executed. Do not
keep grepping the same journal hoping to find the last message; there is none.

## 5. Watchdog test: did the safety net actually work?

```bash
systemctl show -p RuntimeWatchdogUSec -p RebootWatchdogUSec
fuser -v /dev/watchdog0          # must list PID 1 (systemd)
wdctl                            # timeout + live time-left
systemd-analyze cat-config systemd/journald.conf | grep -i sync
```

Armed + fed + still no reboot after hours ⇒ the hang is below the OS (SMM/ME),
or this board's TCO reset does not take. That is a platform/firmware conclusion,
not something more kernel tuning fixes. Watchdog sysctls only convert
*detected* lockups into panics; they cannot help a CPU that stopped executing.

### Baseline ya descartado en Khazad-dum (GEEKOM GT2 Mega, Arrow Lake + Arc iGPU)

Estado medido 2026-12-07 tras el enésimo cuelgue en reposo: `intel_idle.max_cstate=2`,
`pcie_aspm=off`, `pcie_port_pm=off`, `intel_iommu=off`/`iommu=off`, `xe.force_probe=7d51`,
BIOS 0.12 (la última del lote), kernel propio 7.3.1-khazad-dum-xe-npu-usb4, kdump
`active` + `/sys/kernel/kexec_crash_loaded=1`, iTCO_wdt armado a 60 s por systemd.
Y **sigue colgándose ~1,4 veces/día** (~11 cortes abruptos en 8 días), siempre en
reposo (load <0,6; 37/94 GB; 51 °C; `dstate: 0` en el último bloque del sampler;
0 MCE, 0 oops, 0 `hard LOCKUP`, 0 vmcore en `/var/crash`). No perder tiempo
reproponiendo C-states/ASPM/IOMMU ni BIOS: ya están puestos y no lo evitan
(el cap efectivo `intel_idle.max_cstate=1` se aplicó y verificó después, y
también falló en esta máquina — ver `silent-halt-gt2.md`; no proponer ni el
uno ni el otro). Lo que
queda en pie: entrega de energía a baja carga (PSU/VRM), firmware por debajo
del SO (SMM/ME/PCH) y la capa fuera de banda.

**PITFALL — no persigas la vía de alimentación/UPS sin verificar que el SAI
existe y está conectado a ese host.** Antes de culpar al suministro eléctrico o
proponer una mitigación basada en UPS, comprueba la presencia física: `lsusb`
debe mostrar un dispositivo HID de ups y `upsc <nombre>` debe devolver datos.
Un driver NUT configurado (p. ej. `mi_sai`) que rebota con "No matching HID
UPS found / insufficient permissions" significa que el SAI no está en ese
equipo — es instrumentación ausente, no una anomalía de alimentación, y no
aporta nada al diagnóstico. Y el `upspeed`/`downspeed` de un conky son la
velocidad de subida/bajada de red, no una lectura de UPS de batería: no los
confundas con una lectura de SAI. **La memoria NO: ya se hizo un
memtest86+ completo y pasó limpio — no propongas memtest ni el A/B de módulos.**
Regla general antes de proponer cualquier test de hardware: comprueba primero
si ya se hizo. Un pase de memtest son ~2 h de máquina ocupada; repetirlo sin
motivo nuevo es tiempo perdido y el usuario lo va a corregir.

Son dos preguntas distintas y hay que separarlas al responder: (a) el cuelgue
—sin rastro, por debajo del SO— y (b) las 1,5–4 h de equipo muerto hasta que
alguien lo enciende, que es lo único que un enchufe conmutable resuelve.

Consecuencia práctica, y hay que decírsela al usuario en la primera respuesta:
sin reset automático la máquina se queda muerta hasta que alguien la apaga a
mano (medido: 37 min y 3 h 38 min en dos eventos del mismo día). La única capa
que cierra ese hueco es **fuera de banda**: el host colgado no puede
recuperarse a sí mismo. Propón un enchufe conmutable (Home Assistant / relé)
controlado desde OTRO nodo que haga ping al host y corte la corriente tras N
minutos sin respuesta, y dilo como mitigación, no como diagnóstico.

## 6. Capture the next freeze: state sampler + journal sync

The journal can lose its last seconds to page cache, so a hard freeze truncates
exactly the part you need. Two cheap fixes:

1. `journald` drop-in with `SyncIntervalSec=5s` (default 5m):

```bash
sudo mkdir -p /etc/systemd/journald.conf.d    # PITFALL: the dir often does not exist
# write the file with write_file into scratch, then:
sudo install -m 644 /path/scratch/zz-sync.conf /etc/systemd/journald.conf.d/zz-sync.conf
sudo systemctl restart systemd-journald
```

`install` into a missing `/etc/systemd/journald.conf.d/` fails with
`objetivo no válido` / `Invalid target` — create the directory first.

2. A sampler service that fsyncs a small state block every 15 s. Last block of
the file = the state at the instant of the freeze.

```bash
# /usr/local/sbin/freeze-watch.sh  (systemd unit: Type=simple, Restart=always,
#  Nice=15, After=multi-user.target, WantedBy=multi-user.target)
LOG=/var/log/freeze-watch.log
while true; do
  { echo "===== $(date '+%F %T') up=$(cut -d' ' -f1 /proc/uptime)s ====="
    echo "load: $(cut -d' ' -f1-3 /proc/loadavg)"
    echo "psi: $(tr '\n' ' ' < /proc/pressure/cpu) $(tr '\n' ' ' < /proc/pressure/io)"
    echo "mem: $(free -m | awk '/^Mem:/{print $3"/"$2}')"
    echo "top-cpu: $(ps -eo pcpu,comm --sort=-pcpu --no-headers | head -5 | tr -s ' ' | tr '\n' '|')"
    for f in /sys/class/drm/card*/device/tile*/gt*/freq0/cur_freq; do
      [ -r "$f" ] && echo -n "${f#/sys/class/drm/}=$(cat $f) "
    done
    echo "vms: $(virsh list --name --state-running 2>/dev/null | tr '\n' ',')"
    journalctl -k -n 12 --no-pager -o short-iso | cut -c1-200 | sed 's/^/  /'
    echo
  } >> "$LOG"
  sync -d "$LOG" 2>/dev/null || sync      # fsync, or page cache dies with the box
  trim                                     # ver "recorte" abajo: NUNCA por lineas
  sleep 15
done
```

Verify it is really writing (`systemctl is-active`, then two blocks with 15 s
apart timestamps) — a sampler that silently stopped is worse than none.

**PITFALL — un contenedor en bucle de reinicio se come el journal.** Un
servicio que reinicia cada ~60 s escribe decenas de líneas por minuto de churn
de red de Docker (`veth*`/`br-*`, `dockerd`, `containerd`, scopes) y desplaza lo
útil fuera de cualquier `tail`: el final del boot muerto queda enterrado bajo
ruido de contenedores y el corte parece «sin causa». Cuéntalo antes de
instrumentar: `docker ps --format '{{.Names}} {{.Status}}' | grep -i restarting`
y `docker inspect <c> --format '{{.RestartCount}}'` — cientos de reinicios
describen un servicio muerto (p. ej. un bind-mount de modelos que se vació y ya
no encuentra su config) que se arregla o se retira antes de esperar el próximo
cuelgue.

**PITFALL que invalida todo el montaje: recortar por líneas.** `tail -1500`
sobre un log de ~22 líneas por bloque deja ~17 min de historia, así que el
recorte periódico cae justo encima de los bloques previos al cuelgue y los
borra: instalas la forense, hay otro cuelgue, y no hay nada que leer. Dos
reglas:

1. El tope se cuenta en **bloques** (`grep -c '^===== '`), no en líneas, y el
   recorte tiene que dejar historia de sobra (≥1200 bloques ≈ 5 h) volcando lo
   descartado a un `.old` en vez de tirarlo.
2. Al **arrancar**, si el log pertenece a otro boot (`boot_id` guardado en el
   header de cada bloque ≠ `/proc/sys/kernel/random/boot_id`), copia su cola a
   `freeze-watch.prevboot.log` *antes* de seguir escribiendo. Es la única
   forma de que el último bloque del boot muerto sobreviva al ciclo de
   escritura del boot nuevo.
3. `.prevboot` **solo** no basta: es un fichero único y cada arranque lo pisa.
   Con dos resets el mismo día, el segundo arranque borra la evidencia del
   primer cuelgue (pasó: se perdió el estado de las 15:58 al reiniciar a las
   16:43). Archiva **por boot id** y conserva los N últimos:

```bash
PREV=/var/log/freeze-watch.prevboot.log
boot_id() { cat /proc/sys/kernel/random/boot_id; }
# al inicio del script
if [ -s "$LOG" ]; then
    last_boot=$(grep -m1 -o 'boot=[0-9a-f-]*' "$LOG" | head -1 | cut -d= -f2)
    if [ -n "$last_boot" ] && [ "$last_boot" != "$(boot_id)" ]; then
        tail -n 3000 "$LOG" > "$PREV"
        cp -f "$PREV" "/var/log/freeze-watch.$last_boot.log"   # nunca se pisa
        sync -d "$PREV"; : > "$LOG"
        ls -t /var/log/freeze-watch.*-*.log | tail -n +6 | xargs -r rm -f  # 5 últimos
    fi
fi
# recorte por bloques, con archivo de lo descartado
trim() {
    [ "$(grep -c '^===== ' "$LOG")" -le 2000 ] && return
    local s; s=$(grep -n '^===== ' "$LOG" | tail -n 1200 | head -1 | cut -d: -f1)
    head -n $((s-1)) "$LOG" >> "$LOG.old"; tail -n +"$s" "$LOG" > "$LOG.new" && mv -f "$LOG.new" "$LOG"
}
```

Verifica la cobertura en vez de suponerla: el primer `=====` del archivo tiene
que ser anterior al arranque del boot en curso (o existir `.prevboot`). Si el
primer bloque es más reciente que el boot, la forense no cubre el cuelgue y
hay que corregirla antes de esperar el siguiente.

## 7. Freeze in idle vs under load decides the next suspect

```bash
LC_ALL=C sadf -d /var/log/sysstat/sa$(date +%d) -- -u -r -q | tail -20
```

The last real sample before the boot's restart marker bounds the death (10-min
granularity). Low load + flat CPU means it died idle: suspect memory
controller/DIMMs, package power states and firmware — not the workload.
Dying mid-inference/mid-transcode points back at the GPU/driver.

PITFALL: `sar -f saXX` concatena las secciones de todos los boots que ese día
escribieron en el fichero, y las lista por tipo de actividad, no en orden
cronológico. Verás horas posteriores al cuelgue que pertenecen al boot
siguiente y te creerás que la máquina seguía viva. Usa el marcador de
reinicio como frontera:

```bash
LC_ALL=C sadf -d /var/log/sysstat/sa$(date +%d) -- -q | tail -20
# una fila ";-1;<fecha>;LINUX-RESTART" = arranque del boot nuevo
# las filas por encima son del boot muerto; la última = cota del cuelgue
```

## 7b. "Fue un script/conky nuestro": prove it before agreeing

When the user is sure a recent change of theirs (a conky widget, a monitoring
script, a new daemon) caused a freeze, do NOT take it on faith and do NOT
reject it on faith — check with data, because the same symptom usually predates
"the thing they just added":

1. **Check the sampler's last block** (before the freeze) for the contender in
   `top-cpu` and whether its output file is fresh. If the panel/daemon was
   sampling normally right up to the freeze, it was alive and idle, not the
   one beating the machine.
2. **Check what currently opens the GPU device** — a monitoring script that
   opens `/dev/dri/renderD*` is a real freeze vector on i915/xe (see below);
   one that only reads `/proc/*/fdinfo` or a cached status file is not.
   Enumerate DRM clients: `for p in /proc/[0-9]*; do readlink $p/fd/* 2>/dev/null | grep -E "dri/renderD" && echo $(cat $p/comm); done | sort -u`.
   Normal compositor stack (gnome-shell/mutter/Xwayland/Xorg) always appears;
   the question is whether the monitoring script does.
3. **Check git history of the config dir.** If the conky/monitoring config is
   git-tracked, `git log --oneline` around when symptoms started tells you what
   actually changed and whether the GPU-probing code was already replaced by a
   passive reader. A docstring that says "replaced X because it gave TLB fence
   timeouts" is adversarial evidence the old mechanism is already gone.
4. **Correlate the freeze signature with history**: same no-MCE/no-oops/
   watchdog-not-rescuing signature from months ago means it is the same
   platform-level hang (SMM/firmware/MEM), not whatever was edited yesterday.
   Frequency worsening (event gaps shrinking) is still the same root cause.

**PITFALL — gputop/intel_gpu_top-style polling opens the DRM device and
hangs the desktop on i915/xe.** A conky/monitoring daemon that shells out to
`gputop -d 1 -n 1` (or otherwise opens `/dev/dri/renderD*`) to read GPU
counters triggers repeated "TLB invalidation fence timeout" in the xe driver,
blocking the compositor for minutes and eventually freezing the whole desktop.
Fix: replace it with a **passive** daemon that reads only `/proc/*/fdinfo`
(per-process DRM counters) and writes a status file conky reads — it never
opens the device. When diagnosing an idle freeze, first rule this out by
listing DRM clients (step 2) before escalating to memory/firmware.

**Same rule for a peripheral the user points at** («puede ser el SAI/USB,
¿no?»): verify against the dead boot before agreeing or dismissing — `lsusb`
(is it even enumerated, on which bus/port), its monitoring daemon's state,
and above all the dead boot's journal: zero peripheral activity after boot
and zero daemon events near the freeze window rules it out. A clean `upsc`
(OL CHRG, stable `input.voltage`, 0 battery events) rules out mains quality
but says nothing about a brick downstream of the UPS.

## 7c. Medir potencia a baja carga: qué puede y qué no el SO

When the freeze dies at idle and power delivery (brick/PSU/VRM) is a
suspect, separate consumption from supply quality before promising a verdict:

- **What a mini-PC exposes**: RAPL (`/sys/class/powercap/intel-rapl/intel-rapl:0/energy_uj`
  = package, `:1` = psys), coretemp, eGPU hwmon (`vddgfx`/PPT). **What it does
  NOT expose**: DC-input/brick voltage, CPU VRM rails, EC (no `ectool`). A
  UPS with NUT only sees the mains — a brick failing downstream is invisible
  to it.
- **PITFALL — RAPL `energy_uj` is root-only** (`-r-------- root root`). A
  non-root read fails *silently*: empty string → arithmetic yields "0 W". A
  0 W reading while the machine is loaded is a permissions failure, not a
  measurement. Verify with `ls -l` + a raw `cat` before trusting any power
  number.
- **Recipe — root systemd sampler** (`scripts/power-watch.py` + unit, installed
  with `pkexec install`, `enabled` so it survives reboots): RAPL deltas every
  0.5 s + coretemp + loadavg, `upsc` every ~10 s, `fsync` every 2 s so the
  last lines survive the hang. After the next freeze, tail
  `/var/log/power-watch.log`: the timestamp gap pins the death instant, and if
  hangs consistently land at very low `pkg_w` (deep idle, <5 W) that supports
  low-load instability. Reading notes: `pkg_w` pinned at
  `constraint_0_power_limit_uw` = PL1 cap reached (normal under load, not an
  anomaly); `psys` can read near-zero on some platforms (quirk, ignore).
- **Honest limit — say it in the first reply**: RAPL characterizes
  *consumption*; it cannot prove the brick is unstable. Definitive isolation
  is physical: swap the brick (same voltage, ≥ amperage, same polarity) and
  see if hangs stop, or a scope/logging multimeter on the DC output during
  idle looking for drops or ripple. Software telemetry supports the
  hypothesis; a hardware substitution tests it.

## 8. Hardware/firmware escalation

- **Memory test, one-shot, no menu hunting**: `apt install memtest86+`
  installs `/boot/mt86+x64` plus a GRUB entry whose id is `memtest86+`
  (`grep -A6 'menuentry.*[Mm]emtest' /boot/grub/grub.cfg`). Prime it with
  `sudo grub-reboot memtest86+`, verify with `sudo grub-editenv list`
  (`next_entry=memtest86+`), then reboot. If you prime it but do NOT reboot,
  clear it with `sudo grub-editenv - unset next_entry` or the next unrelated
  reboot lands in the test by surprise. memtest86+ does not return to Linux by
  itself: exit with Esc and reboot, and budget ~1.5–2 h per pass on 96 GB.
  Prime it by **entry id or exact title**: the Debian snippet generates
  `Memory test (mt86+x64)` (EFI x64) with id `memtest86+`, so verify with
  `grep -F "Memory test (" /boot/grub/grub.cfg` before `grub-reboot`; a wrong
  title leaves `next_entry` empty and the reboot lands silently in the normal
  kernel. Copy `/boot/grub/grubenv` aside before priming. `GRUB_DEFAULT=0`
  does NOT block `grub-reboot` — Debian's `00_header` honours `next_entry`
  unconditionally, so do not switch to `GRUB_DEFAULT=saved`. And check first
  whether a full pass was ALREADY done (see §5): if it passed, memtest is not
  a suspect any more, it is a 2 h detour.
- **BIOS/EC**: check the vendor's support site for the exact model before
  blaming drivers; a below-the-OS hang in idle is the classic case where only
  a BIOS/EC update fixes it. Vendor file-manager download links are often
  session-bound and expire (`link_expired`) when re-fetched programmatically —
  do not burn calls scraping them, hand the user the support-page path and the
  flash requirements (FAT32 USB, files in the root, Secure Boot off, boot from
  USB).
- **Memory config above the vendor's validated spec** (e.g. 2 × 48 GB
  dual-rank at 5600 MT/s when the vendor spec sheet says "up to 64 GB") is a
  legitimate idle-freeze suspect. DDR5 speed is **BIOS-only**: there is no
  sysfs/MSR/software interface, so the "drop to 4800 and wait" A/B cannot be
  driven from the agent — either the BIOS setup exposes a frequency option
  (often hidden on mini-PCs) or the change is gated behind a Windows-only
  vendor unlock tool, or it is not possible at all. The one in-band A/B the
  agent can actually do is **remove a stick** (run single-channel at JEDEC):
  if the hang was the dual-rank pair at 5600, a single stick at 4800 usually
  stabilises, and it is reversible without touching firmware. Reads the real
  topology before proposing anything — `sudo dmidecode -t 17 | grep -E 'Size|Locator|Rank|Speed|Type:'`
  gives populated channels, `Rank: 2` (dual-rank) and `Configured Memory
  Speed`.
- **Read the ACTUAL installed firmware before proposing an update** —
  `sudo dmidecode -t bios | grep -iE 'Version|Release Date|Firmware Revision'`
  and `-t baseboard | grep -i 'Product Name'`. A memory note that says "the
  box has BIOS X" can be stale; the machine this session cited as on 0.11
  already ran 0.12+EC 1.10 (the latest for its batch). If the installed
  version is already the newest the batch supports, say "firmware front
  closed" and move on; do not leave it as an open suspect.
- **Mini-PC BIOS versions are batch-locked** (GEEKOM example): a version like
  0.12 may only exist for newer manufacturing batches, the older batch tops
  out earlier and refuses the update, and upgrades are step-locked
  (0.11→0.12 only). The official download domain can even be parked/for sale
  while the forum lives on. Before promising "there must be a newer BIOS,"
  check the model's community forum for what the user's batch supports — do
  not assume a universal latest exists or that a file-manager link is still
  served.
- **Reversible A/B of a boot-time change (driver or kernel swap) lives in GRUB,
  never in the live system.** To test e.g. "does GPU driver xe vs i915 (or a
  stock vs a custom kernel) stop the hang" without risking the working boot:
  1. Read the current entry with `sudo sed -n 'N, Mp' /boot/grub/grub.cfg` to
     copy the exact `linux ... root=UUID=...` and `initrd` lines (uid, hints,
     crashkernel etc. must match).
  2. Append a clone `menuentry '... test' { ... }` to `/etc/grub.d/40_custom`
     (back up it first), differing only in the parameter you are testing.
  3. `sudo update-grub`, then `grep -n 'test' /boot/grub/grub.cfg` to confirm
     the entry landed; leave `GRUB_DEFAULT=0` intact so the normal boot is
     unchanged.
  4. The user selects the entry from the GRUB menu when they can be at the
     machine (a failed headless GPU swap may not come back without a manual
     power cycle — say this before they reboot). Rollback = restore the
     40_custom backup + `update-grub`.
  Removing a failed lever from `GRUB_CMDLINE_LINUX_DEFAULT` is the inverse
  operation: timestamped backup of `/etc/default/grub`, surgical single-token
  removal (don't reformat the line), `pkexec update-grub`, and verify with
  `pkexec grep -c <token> /boot/grub/grub.cfg` — `grub.cfg` is root-only
  readable, and a non-root grep returns empty output that looks like "0
  matches" while proving nothing. Keep parameters other hardware depends on:
  before calling a surviving parameter "critical for X", re-verify which
  device actually uses it *now* — topology changes (an eGPU moving between
  docks/bases) and a stale justification makes you defend a flag nobody
  needs.
- **To test the OTHER GPU driver on an Intel Arc (Arrow Lake) iGPU: flip the
  force_probe, don't blacklist blindly.** These chips (e.g. 8086:7d51,
  "Arc Pro 130T/140T") bind to the `xe` driver, and the boot normally already
  pins that with `xe.force_probe=7d51 i915.force_probe=!7d51`. The i915-instead
  variant is the exact inverse: `i915.force_probe=7d51 xe.force_probe=!7d51`.
  Verify i915 even declares the device before offering the swap:
  `modinfo i915 | grep -E 'pci:v00008086d00007D5'` (or grep the
  `/lib/modules/$(uname -r)/modules.alias`) — the module must list the device
  id or the entry is dead on arrival. Expect this change NOT to fix a
  below-the-OS freeze (the watchdog signature proves the kernel stopped, so a
  userspace/kernel driver swap is orthogonal); frame it as evidence
  elimination, not a fix.
