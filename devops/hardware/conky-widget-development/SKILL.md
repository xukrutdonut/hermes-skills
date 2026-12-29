---
name: conky-widget-development
description: Use when building/repairing Conky HUD widgets or ia panels.
---

# Conky desktop HUD widgets

Todos los widgets de este host (arkantu) siguen una arquitectura repetible: triple de ficheros en `~/.config/conky/` + tres puntos de conexión en `start_all_conky.sh`. Migrar un widget = copiar el triple, cambiar las API calls y re-wirear los tres puntos.

## Arquitectura 1: triple PNG (daemon + renderer + conf)

    fetch_<name>_stats.py   daemon: polls API cada POLL_INTERVAL (60s), escribe
                            /tmp/<name>_stats.json ATÓMICO (.tmp + os.replace)
    <name>_gen.py           renderer: lee JSON, dibuja PNG (PIL RGBA), escribe
                            /tmp/<name>_pie.png atómicamente
    conky_<name>.conf       título + ${execi 10 python3 <name>_gen.py}
                            + ${image /tmp/<name>_pie.png -s WxH}
    start_all_conky.sh      orquestador: flock, mapa CONKY_INSTANCES, lanza
                            `setsid conky -c <conf> &`, watchdog que relanza
                            daemons y widgets muertos (ambos iteran el mapa)

Layout para widget de 350px: `minimum_width 350` + `maximum_width 350`, `alignment = 'top_left'` (o `'bottom_left'`), `gap_x = <X_objetivo - primary_x + 4>` (se mide desde el origen del monitor PRIMARIO de X, no absoluto), `gap_y = 10`, PNG 350x230, `${image ... -s 350x230}`, `minimum_height` justo bajo el alto de contenido (es suelo, no tope; Conky crece solo).

Columna X en monitor derecho = `3490 - gap_from_right_edge`: gap 10→3480, 370→3120, 730→2760, 1090→2400, 1450→2040 → cinco columnas adyacentes 350px (x=2040/2400/2760/3120/3480) hasta el borde derecho.

NUNCA `alignment = '*_right'` + `xinerama_head` en esta caja: conky 1.22.3 bajo mutter/XWayland resuelve mal los heads (head #0 = monitor DERECHO @1920,0; head #1 = IZQUIERDO @0,0) y el cálculo de gap derecho lleva ~370px de offset (con head 1 toda la flota cayó al monitor IZQUIERDO; una sonda con head 1 quedó en x=6950, fuera de pantalla). `*_left` + `gap_x` absoluto se respeta exacto (gap_x 2400 → absX 2395).

## gap_x / gap_y desde el origen del monitor PRIMARIO de X

Conky 1.22.3 en mutter+XWayland coloca con offset fijo respecto al origen del PRIMARIO:

    X = primary_x + gap_x - 4   (medido: primario +1920, gap 125 → 2041;
                                 primario +0, gap 125 → 121)
    width = maximum_width + 8   (350 → 358)

Tope en el borde derecho y suelo en gaps pequeños (gap_x < ~29 cae al origen del primario). Y: con `gap_y = 10` la ventana cayó en Y=32 con primario en +1920 y en Y=6 cuando GNOME movió el primario a +0 — el strut de la barra superior entra en la cuenta; re-mide Y tras cada cambio de displays. Tabla medida (width 350 → ventana 358):

| gap_x | window X (primario +1920) | gap_y | window Y |
|---|---|---|---|
| 0 | 1916 | 0..35 | 32 |
| 25 | 1916 | 40 | 35 |
| 31 | 1947 | 50 | 45 |
| 100 | 2016 | 100 | 95 |
| 1565 | 3481 | 1000 | 995 |
| 1570 | 3481 (cap) | | |

Consecuencias:
- La geometría YA NO se edita a mano en los confs. Cada `conky_*.conf` declara su columna absoluta en `gap_x = N,   -- abs_x=NNNN`, y `start_all_conky.sh` genera copias de ejecución en `~/.cache/conky-run/` con `gap_x = abs_x - primary_x + 4` (el mapa `CONKY_INSTANCES` apunta a esas copias). El watchdog revisa `primary_x` cada 30 s; si cambia, regenera y relanza la flota. Para mover una columna: cambia solo el `-- abs_x` y relanza.
- Parsea el primario con `xrandr --listmonitors | awk '/\*/{print $3}'` (campo 3 = geometría `1920/340x1080/190+1920+0`; `$4` es el nombre y da vacío → primario 0). El `+X` final es el origen. El primario puede cambiar de monitor SOLO (visto: `*` saltó de +1920 a +0 sin tocar nada): re-mide.
- El layout depende de qué monitor es primario: mira `xrandr --listmonitors` ANTES de calcular/diagnosticar. Si el usuario arrastra pantallas en Ajustes el primario salta de +1920 a +0 y toda la flota se va al otro monitor (x = 121/481/841…). No es bug de conf: suma `primary_x` al gap_x de cada conf o resta el nuevo origen, y relanza.
- Ocho widgets con gap_x grandes clampan a la MISMA x y quedan a Y=32 con `gap_y=10` — el clásico "ocho paneles superpuestos", bug de config. Verifica con `xwininfo -id <wid>` (`Absolute upper-left X/Y`); `wmctrl -lG` duplica x/y en este XWayland y miente.
- Para colocar a un píxel objetivo: `gap_x = x - primary_x + 4`, `gap_y = y + 4` (gap_x >= ~30, tope `3840 - width - primary_x`). Columnas del monitor derecho con primario en +0: 2045/2405/2765/3125/3485.
- Columnas del monitor derecho con width 358: pitch mínimo 360 (2 px de hueco); filas y ≈ 6 / 400 / 760 según alto real (khazaddum ~898 px, rpi4 ~773).
- Tras cambiar gap_x/gap_y en un conf, reinicia ese widget (conky no recarga en caliente) y vuelve a medir con `xwininfo`; no confíes en los números del conf.

Mide con `xwininfo -id <wid>` (`Absolute upper-left X`). `wmctrl -lG` reporta x/y DOBLADOS (4790 para un real 2395). `xdotool search --class conky` → `xwininfo` para mapear id↔conf (las ocho ventanas comparten título `Khazad-dum conky`).

## Arquitectura 2: widgets remotos SSH (rpi4 / hailo)

    fetch_rpi_stats.sh      un SSH daemon para TODOS los RPis; por IP escribe
                            /tmp/conky_rpi/rpi_<ip_underscored>.dat como líneas
                            KEY:value + OFFLINE:0/1
    get_rpi_val.sh <ip> KEY awk extrae una clave para ${execi 30 ...}
    conky_rpi4.conf         valores instantáneos con execi get_rpi_val.sh;
                            barra instantánea ${execbar 4,W get_rpi_val.sh ...
                            KEY}; histórico ${execgraph ~/.config/conky/<name>_graph.sh
                            20,W 5af78e ff6e6e 100}
    <name>_graph.sh         wrapper: exec get_rpi_val.sh con IP+KEY correctos

Para AÑADIR una gráfica histórica bajo una barra instantánea (patrón NPU/GPU/Hailo en conky_khazaddum.conf): crea el wrapper de una línea, añade la línea `${execgraph ...}` justo bajo la `${execbar}`, chmod +x, commit, reinicia el conky de ese widget. Mismos colores/escala (`5af78e ff6e6e 100`).

## Arquitectura 3: widgets de log (sin daemon, sin JSON)

Cuando el dato ya existe en disco o en una API local viva, elimina el fetcher: el renderer recoge en cada tick. Sin proxy, sin SQLite, sin proceso que supervisar.

    <name>_gen.py      collect(): parsea líneas de log + sondea API local
                       render(): dibujo PIL → /tmp/<name>_activity.png
    conky_<name>.conf  ${execi 10 python3 <name>_gen.py}
                       ${image /tmp/<name>_activity.png -p 0,25 -s 350x230 -n}

Referencia Ollama (`ollama_graph_gen.py` + `conky_ollama.conf`): 24 barras apiladas horarias (chat/generate/embed) desde las líneas `[GIN]` de `journalctl -u ollama` (hora, ruta, estado, latencia); cabecera/pie desde `/api/version`, `/api/tags`, `/api/ps`. Ollama NO tiene endpoint de métricas (`/metrics`, `/api/usage`, `/api/stats` → 404); los tokens reales solo salen de `POST /api/generate` con `"stream": false` (`prompt_eval_count`, `eval_count`, `eval_duration`). Di que el histórico está limitado por la retención de journald — no hay serie almacenada.

## Migrar un widget a una fuente nueva (tarea común)

1. Lee `conky_<old>.conf`, `fetch_<old>_stats.py`, `<old>_gen.py` para copiar geometría y estilo PIL exactos.
2. Escribe el fetcher nuevo: mismo contrato de escritura atómica, mismos nombres de campo JSON donde posible + campos nuevos. Prueba standalone con importlib: `python3 -c "import importlib.util as u; s=u.spec_from_file_location('m','fetch_x.py'); m=u.module_from_spec(s); s.loader.exec_module(m); print(m.collect())"`.
3. Escribe el renderer copiando el viejo y cambiando textos/arcos.
4. Cablea `start_all_conky.sh` alrededor de `declare -A CONKY_INSTANCES`: (a) una entrada `[name]="$CONKY_DIR/conky_<name>.conf"` — el bucle de lanzamiento Y el watchdog iteran ese mapa, una entrada da lanzamiento + auto-reinicio; (b) línea de lanzamiento de daemon + línea de watchdog SOLO si hay daemon helper (un widget de log/API no necesita ninguno). Grep el nombre viejo para confirmar que nada más lo referencia.
5. `chmod +x` los dos .py nuevos; `git rm` los tres viejos.
6. Commit SOLO los ficheros que tocaste — el repo suele tener ficheros sucios no relacionados (containers_render.py, get_amdgpu_val.sh). Gate de sintaxis primero (`python3 -m py_compile`, `bash -n`), luego `git add`/`commit`/`push` SIN preguntar (preferencia del usuario: auto-push al terminar).

## Borrar un widget (migración inversa)

El panel Ollama Cloud se borró así (2026-11-15, "ya no lo uso"). Huella completa de un widget, todo vale un grep antes de darlo por muerto:

1. `start_all_conky.sh`: borra la entrada `[name]="$CONKY_DIR/conky_<name>.conf"` del mapa (una línea devuelve lanzamiento + watchdog).
2. `git rm` el triple trackeado (conf + renderer + fetcher/daemon).
3. Restos no trackeados: `conky_<name>.conf.bak-*`, `__pycache__/<name>*.pyc`, `/tmp/<name>*` PNG+JSON, `~/.local/share/conky/conky_<name>.log`, y cualquier `~/.venvs/<name>` dedicado (grep la ruta del venv primero — aquí solo los scripts de ollama lo referenciaban).
4. El watchdog vivo tiene el mapa VIEJO en memoria: tras borrar, mata el watchdog y relanza el orquestador (hace su propio `killall -9 conky` + pkill de daemons; un relanzamiento recarga todo). Cuidado con el pitfall del flock: el `sleep 30` del watchdog puede dejar el lock ocupado tras morir.
5. Verifica: `pgrep -af 'conky -c'` sin línea `<name>` y `grep -rn <name> ~/.config/conky --exclude-dir=.git` vacío; luego commit + push. El checkout vivo de github.com/xukrutdonut/conky-khazaddum es `~/.config/conky`; hay un clon viejo en `~/workspace/proyectos/conky` — edita el vivo, deja el otro.

## Reiniciar / verificar la flota viva

- Restart completo: `bash ~/.config/conky/stop_conky.sh` + `bash ~/.config/conky/start_all_conky.sh` (background=true). Ojo: stop_conky NO mata el watchdog huérfano que sostiene el flock — si el relanzar dice "Another start_all_conky script is already running", `pgrep -af start_all_conky` y mata ese PID. El script hace su propio `killall -9 conky` y lanza las 8 instancias con 0,5 s de stagger: tras relanzar espera ~10 s y cuenta `pgrep -x conky | wc -l` == 8 (khazaddum entra al final; no lo lances a mano ni antes de contar — produce duplicados).
- Antes de matar nada: `pgrep -af start_all_conky.sh`. El orquestador tiene watchdog que relanza widgets/daemons muertos; matar un conky y relanzarlo a mano da DOS instancias en geometría idéntica (y la huérfana conserva el window id que medías — los ids stale no llevan `_NET_WM_PID`). Mata el watchdog (o el script entero), mata todos los `conky` por pid, relanza UNA vez.
- Matar la flota limpia: `killall -9 conky` + `pkill -9 -f 'fetch_<a>[_]stats'` … (uno por daemon que gestiona el orquestador).
- Relanza con `terminal(background=true)`, comando `bash ./start_all_conky.sh >/tmp/conky_launch.log 2>&1`. NO hagas pipe de su salida (`| tail -3`) — el subshell watchdog huérfano hereda el extremo de escritura del pipe, la llamada nunca retorna y Hermes mata el grupo de procesos (exit 124), llevándose el watchdog.
- NO prefijes con `setsid`/`nohup`/`&` — el guard de terminal de Hermes los rechaza. `background=true` es la vía soportada.
- Cuando lances a mano, fija `HOME` explícito: los confs llaman `~/.config/conky/*.sh` y un env con HOME vacío hace que todos esos execs fallen con `not found` (panel en blanco, logs llenos de `not found`, nada parece bug de config).
- Verifica: `pgrep -af 'conky -c'` (una línea por widget), `pgrep -f 'fetch_<name>[_]stats'`, watchdog vivo (`ps -ef | grep -c '[s]tart_all_conky.sh'` == 1), y que el daemon refresca de verdad (`stat -c %Y /tmp/<name>_stats.json` dos veces ~60 s separadas → el mtime avanza).
- Verifica el RENDER primero (`scripts/png_ascii_dump.py`), luego prueba la COLOCACIÓN con captura de la ventana (`scripts/shot_conky_window.py`) — el PNG en disco prueba el dibujo, no que la caja caiga donde crees. Re-ejecuta el generador, espera un `update_interval` + el período `${execi}`, captura de nuevo: los píxeles deben cambiar; eso es "refresca".

## Inestabilidad sysfs/DRM (2026-10-06)

- Las actualizaciones de Ubuntu re-enumeran tarjetas DRM (card0/card1 intercambiadas, card2 desaparece) y índices hwmon (hwmon1 fue coretemp, luego amdgpu, luego coretemp). NUNCA hardcodees cardN/hwmonN en getters. Resuelve dinámicamente: match del basename de `/sys/class/drm/card*/device/driver` (i915/amdgpu) para tarjetas, `/sys/class/hwmon/hwmon*/name` (drivetemp/coretemp/amdgpu) para hwmon. Getters: `intel_freq.sh`, `gpu_info.sh`, `disk_temp.sh`, `fetch_containers_stats.py find_amdgpu_card()`.
- El disco del sistema es SATA (sda, NO NVMe): `modprobe drivetemp` (+ /etc/modules-load.d/drivetemp.conf) expone su temp vía hwmon `drivetemp`.
- Arc (driver Xe) y contenedores: `intel_gpu_top` es ciego. El kernel usa `xe`, que intel_gpu_top no lee: devuelve todo 0% con la GPU al 100%. Sustituto: `gputop` (paquete intel-gpu-tools), que sí parsea fdinfo de Xe. Además gputop solo ve procesos de tu UID: los contenedores corren como otros UIDs (p.ej. ovms como 5000) y no aparecen, se confunde con "la GPU no trabaja". Fix: `echo 'arkantu ALL=(root) NOPASSWD: /usr/bin/gputop' | sudo tee /etc/sudoers.d/gputop-monitor` (chmod 440, validar `visudo -c -f`) y lanza el daemon con `sudo -n gputop -d 1 -n 1`. Con root aparecen OVMS (27G MEM), llama-sycl, etc.
- Suma, no maxices, cuando hay varios procesos por motor. El panel debe sumar por motor (rcs/vcs/vecs/bcs/ccs) y capar a 100; quedarse con el máximo por proceso escondía actividad repartida entre varios clientes.
- Un solo escritor del .dat. Varios daemons leyendo/escribiendo `/tmp/conky_arc.dat` (uno viejo con intel_gpu_top en ceros, uno nuevo) hacen que el panel parpadee a 0 aunque lleguen buenas muestras. Corre el daemon como unidad systemd user (`arc-gpu-monitor.service`, `Restart=always`, `WantedBy=default.target`) y mata huérfanos por PID — `pkill -f` se mata a sí mismo (ver pitfall) y systemd adopta huérfanos con PPID 1/2866 que `systemctl restart` no toca.
- Reinstalar paquetes tira file capabilities: `intel_gpu_top` perdió cap_perfmon tras reinstalar intel-gpu-tools → arc-gpu-daemon en crash-loop 500+ reinicios. Fix: unidad oneshot `intel-gpu-top-cap.service` (`setcap cap_perfmon=ep /usr/bin/intel_gpu_top` en boot), enabled.
- Conky no recarga en caliente: tras editar un `.conf`, reinicia la unidad systemd del widget / relanza conky.

## Arquitectura 4: GPU locales (daemon systemd + getter + wrapper)

Las GPU de ESTE host no pasan por SSH: mismo esquema de caché, fuente local.

    <gpu>_stats.sh      daemon: 1 lectura de la fuente por ciclo (2 s), escribe
                        /tmp/conky_<gpu>.dat atómico (cat > .tmp; mv).
                        nvidia-smi tarda ~400 ms: llamarlo desde cada ${execi}
                        multiplica x20, así que se llama UNA vez.
    get_<gpu>_val.sh K  awk extrae una clave; texto (STATE/PSTATE/THROTTLE)
                        pasa tal cual, números filtrados a [0-9].
    <gpu>_util.sh       `exec get_<gpu>_val.sh UTIL` para ${execgraph}
    conky_<host>.conf   sección con ${execi 3 get_...}, ${execbar}, 2 graphs

Corre como unidad systemd --user (`Restart=always`, `WantedBy=graphical-session.target`), NO desde `start_all_conky.sh`: si el orquestador hace `pkill -f` del daemon y systemd lo relanza, hay dos escritores del mismo `.dat` (panel parpadeando a 0). En `start_all_conky.sh` solo se deja el `touch` del fichero.

Estado honesto cuando el hardware no arranca: el daemon publica `STATE:sin-driver` + enlace PCIe real y ceros en el resto, en vez de fingir métricas. Se rellena solo cuando el driver enlaza.

### RX 480 (Polaris) en conky_khazaddum.conf e iagpu containers

- Fuente sysfs en `0000:2e:00.0` (la BDF cambia; localiza por vendor `0x1002`): `gpu_busy_percent`, `mem_info_vram_used`/`mem_info_vram_total` (bytes), `hwmon/hwmonN/temp1_input` (mili°C), `hwmon/hwmonN/freq1_input` (Hz, sclk), `freq2_input` (mclk), `power1_input` (label `PPT`, microwatios → /1e6).
- `pp_dpm_sclk` marca el nivel activo con el `*` AL FINAL (`0: 300Mhz *`), no al principio: un `awk '/^\s*\*\s*[0-9]+:/{print $2}'` devuelve vacío y la aritmética de bash (`$(( $(...) / 1000000 ))`) mata el daemon en bucle (`Restart=always` → exit 1 cada 5 s, panel a ceros). Usa `freq1_input` para el reloj actual y `tail -1 pp_dpm_sclk | awk '{print $2}' | tr -dc '0-9'` para el máximo. `rx480_stats.sh` escribe `/tmp/conky_rx480.dat`; actívalo con `systemctl --user enable --now conky-rx480-stats.service` (venía disabled).
- Sección del HUD: `get_rx480_val.sh UTIL/TEMP/POWER/VRAMUSED/VRAMTOTAL/VRAMPCT/FREQ/FREQMAX/LINK/STATE` + `${execbar 4,344 ...}` + dos `${execgraph ... 20,170}` (`rx480_util.sh`, `rx480_vram.sh`) + línea de estado/enlace.
- Añadir un motor al panel `iagpu containers` (patrón para cualquier motor nuevo): (1) función `collect_<motor>()` en `fetch_containers_stats.py` que lea `/tmp/conky_<gpu>.dat` y compruebe el puerto con `port_open()` (para llama-server `:8081`, `/v1/models` con bearer); (2) emitir sus claves `XXX_*` en `build_dat()`; (3) sparkline: `hist_push('XXX_GPU_UTIL', ...)` y `XXX_GPU_UTIL_SPARK:spark(...)` dentro de `gpu_hist()`; (4) sección nueva en `containers_render.py` con `gpu_panel(data, 'XXX_GPU_UTIL', 'Uso GPU XXX:', ...)` (el helper de execbar lo crea `write_helper` solo). (5) Reinicia el daemon `fetch_containers_stats.py` (no recarga el .py; píllalo por PID, no `pkill -f` a ciegas), espera un ciclo (5 s) y verifica `grep '^XXX_' /tmp/conky_containers.dat` y la salida de `containers_render.py`; `conky_containers.conf` no se toca y no hace falta relanzar conky. Si cambias `conky_khazaddum.conf`, actualiza también `~/.cache/conky-run/conky_khazaddum.conf` (gap_x recalculado) y relanza SOLO esa instancia, teniendo cuenta de que el watchdog de `start_all_conky.sh` puede haber dejado otra viva (comprueba `pgrep -fc` y mata por PID).

### Gráfica de LÍNEAS superpuestas (dos series, dos colores)

Cuando el usuario pide "curva de líneas superpuestas a 2 colores", execgraph (barras rellenas, una por serie, en gráficas separadas) no lo da; la vía líneal es un PNG con PIL (`draw.line(...,width=2)`), polilínea por serie sobre el MISMO lienzo, color por tramo según umbral.

PERO en este host el PNG incrustado EN MEDIO de un widget mixto (texto + gráficas, como la sección V100 de conky_khazaddum.conf) NO se muestra. Se probó `v100_therm_render.py` (producía PNG válido con los colores) y el `${image -s 344x48}` en línea salió invisible aunque el PNG estaba bien; el usuario lo descartó y pidió "la gráfica normal histórica". Los `${image}` que SÍ funcionan son los de widgets de PANTALLA COMPLETA (ollama/openrouter: `-p 0,25 -s 350x230`, todo el widget es la imagen). No esperes un `${image}` pequeño en línea entre filas de texto.

Resolución aceptada para series históricas en un HUD mixto: dos `${execgraph}` de barras, una por serie, iguales a las demás del panel (temp izquierda, fan/duty derecha). Empieza por ahí; reescala cada serie a 0..100 en el wrapper (ver pitfall de valores >100) y deja el valor real solo en el label.

Decisiones de diseño:
- Cada serie con SU escala y SU umbral de color (temp 0..100, verde ≤78°/rojo >78; duty 0..100). Normaliza cada serie a su propio rango→alto completo.
- Métrica duplicada = borrarla del header, no repetirla. Si un valor (p.ej. TEMP) aparece en cabecera Y en la fila de la gráfica nueva, quítalo de la cabecera. El color de alerta (`if_match >78`) solo en la fila de la gráfica.

### NPU Intel AI Boost (driver intel_vpu) en conky_khazaddum.conf

- No hay contador de busy en sysfs con `intel_vpu` (las rutas del driver viejo `npu_busy_time_us`/`npu_current_frequency_mhz` no existen). Lo que hay: `/sys/bus/pci/devices/0000:00:0b.0/power/runtime_status` (`active`/`suspended`) y `/sys/class/accel/accel0/device/freq/current_freq` (MHz, 0 suspendida) + `hw_max_freq` (1600).
- `npu_daemon.sh` (unidad systemd --user `npu-daemon.service`, habilitada) muestrea 8 veces cada 2 s en 0.25 s y publica `BUSY` = % de muestras en `active` (residencia, no tiempo real), `FREQ`, `FREQ_MAX`, `STATE` en `/tmp/conky_npu.dat` atómico. Con 8 embeddings concurrentes: `BUSY:100`, `FREQ:833`, `STATE:active`; en reposo `BUSY:0`, `FREQ:0`, `suspended`.
- `get_npu_val.sh` (STATE pasa tal cual; resto filtrado a d[0-9]) y `npu_graph.sh` (exec BUSY). Sección del HUD: cabecera + línea `Uso / Estado / Frec` + `${execbar 4,344}` + `${execgraph ... 20,344 ... 100}`. Ocupa ~80 px: khazaddum pasa de 993 a 1073 px de alto en pantalla de 1080 (y=6 → termina en 1079; justo pero cabe).
- `start_all_conky.sh` precrea `/tmp/conky_npu.dat` en el touch inicial.

### Fuente REMOTA de una métrica (RPM ventilador V100 en el RPi)

nvidia-smi da `fan.speed` = `[N/A]` en la V100 (el ventilador ARCTIC lo maneja `fanctl-od.py` en el RPi .101, que publica `rpm` en `/run/v100-fan/state.json` a root). Para darle el valor a conky: un daemon systemd user que espeja el remoto a un `.dat` LOCAL cada 3 s — NO abras SSH desde cada `${execgraph}`/`${execi}` (mismo coste que nvidia-smi por tick).

    v100_fan_daemon.sh        loop: timeout 4 ssh -o BatchMode=yes\
                              -o ConnectTimeout=3 arkantu@192.168.0.101 \
                              'cat /run/v100-fan/state.json' → extrae "duty" →
                              /tmp/conky_v100_fan.dat (DUTY:xx), fallo=0
    get_v100_fan_val.sh DUTY  awk extrae de ese .dat local → 0..100 directo

NO uses el campo `rpm` del state.json — es crosstalk. Con el PWM software en este cableado el tacómetro lee 10^5–10^6 RPM (máx real 8040), por eso `fanctl-od.py` controla EN LAZO ABIERTO por `duty` sin PID de rpm. La señal fiable es `duty` (0..100), que entra directo en `${execgraph}` sin reescalar. Muestra "Vent: N%" en el label, no RPM. (Estimar RPM interpolando la curva ARCTIC duty→rpm es posible pero el usuario prefiere duty.)

Clave SSH `arkantu@192.168.0.101` funciona (fanctl corre como root, el .json es legible por arkantu). Falla de red = DUTY:0 (gráfica a suelo, no humo). Un solo escritor del .dat (daemon systemd, `Restart=always`, `WantedBy=default.target`), igual que el resto de daemons GPU locales: `pkill -f` de huérfanos crea doble escritor.

## Presupuesto de ancho y alto (medido)

- 350 px de ancho con DejaVu Sans Mono 9 ≈ 48 caracteres por línea. Una línea más larga SE RECORTA en silencio sin error en el log: `Estado: sin-driver Enlace: 8.0GT/s x4 PCI: 0000:2e:00.0` perdió el "PCI" entero. Al añadir secciones, cuenta caracteres.
- La columna de Khazad-dum (la más a la izquierda del monitor derecho: gap_x 1450 → X absoluta 2040) tope: 1080 px de pantalla, arranca en y=6. Con NPU+Arc+V100+RX480 mide 1053 px: ~20 px de margen. Cada sección nueva ≈ 6 líneas + 40 px de gráficas (≈ 110-130 px).
- Un widget de TEXTO sin `minimum_height` corre exacto a su contenido y recorta las líneas del FONDO en silencio. Cuando el render emite N líneas y la ventana muestra N-1 (el usuario dice «solo aparece 1 línea»), el dato ESTÁ en el .dat/render — el problema es la altura de la ventana, jamás el extractor. Prueba con `python3 <render>.py | wc -l` vs lo que muestra la ventana; si el render tiene N y ves N-1, es recorte.
- En una sección de log en TEXTO (consola de actividad), la línea que identifica lo ocurrido va al PRINCIPIO, no al final. La última línea es la más probable de recorte; si pones la petición más reciente (con el id) abajo, el usuario no la ve aunque esté correcta. `console`: línea de identidad arriba, resúmenes debajo.

## Verificar el TEXTO del panel

Dos vías, cada una prueba algo distinto:

1. Texto exacto del conf — renderiza el mismo conf a consola (no abre ventana, no toca el panel vivo):

    python3 - <<'EOF'
    src=open('/home/arkantu/.config/conky/conky_X.conf').read()
    src=src.replace("    use_xft = true,","    out_to_console = true,\n    out_to_x = false,\n    use_xft = true,")
    open('/tmp/x_console.conf','w').write(src)
    EOF
    timeout 12 conky -c /tmp/x_console.conf | tail -25

   Consola para el TEXTO; captura + `shot_conky_window.py` para la GEOMETRÍA (alto real, colocación). Las barras/gráficas salen como puntos y rayas, es normal.
2. Lo que la ventana PINTA de verdad — cuando el usuario dice «no aparece el cambio» pero el render suelto sale bien, captura la ventana y pásale OCR: `import -window <id> w.png`, invertir + escalar x2 LANCZOS (PIL), `tesseract w_ocr.png stdout --psm 6`. Sobre filas de texto mono lo lee bastante bien; deja de ser fiable dentro de imágenes PNG incrustadas (anillos, gráficos), no para descartarlo en texto. Es el único método que prueba que LO QUE EL USUARIO VE coincide con lo que el código produce.

## Pitfalls (todos reales)

- Reiniciar con la disposición de pantallas cambiada: comprobar `xrandr --listmonitors` y la flota entera. Con primario en +0 todos los paneles aparecen en x = 121..1561 (monitor izquierdo) aunque los confs sean los de antes.
- Tras relanzar la flota, `conky_khazaddum.conf` tarda ~60-90 s en dimensionarse. Durante ese rato su ventana mide 4x4 (primero en el centro del monitor izquierdo, luego en su gap_x) y parece columna perdida — no lo es: el conf renderiza bien a consola. Espera 90 s y vuelve a medir con xwininfo. El resto (rpi/containers/nous/openrouter) dimensiona en segundos.
- DING (iconos de escritorio) puede entrar en bucle de relanzamiento cada ~6 s (`gnome-shell: Launching DING process` + nautilus/gjs en D-state sobre autofs): problema aparte de conky, pero explica lag y teclas repetidas al cargar la sesión. Comprobar: `journalctl --user -b | grep -c 'Launching DING'`.
- Ocho widgets con gap_x/gap_y grandes se apilan — revisa geometría antes de depurar datos. En esta caja XWayland `X = min(1915 + gap_x, 3840 - (maximum_width+10))` y `Y = max(32, gap_y - 5)`, gaps grandes clamp a una x y `gap_y=10` pone todas en Y=32. Cuando el usuario dice que se superponen, corre `xwininfo -id <wid>` por ventana y compara X/Y absolutos: si comparten coordenadas es bug de colocación, no de render. Fix: `gap_x = x - 1915`, `gap_y = y + 5` para grilla 3 columnas/filas, reinicia cada widget (sin hot reload) y re-mide.
- Un panel RED apuntando a una interfaz caída da lectura 0 silenciosa. `${downspeed X}`/`${upspeed X}` devuelven 0 si la interfaz nombrada está DOWN/NO-CARRIER, aunque otra interfaz con la IP lleve todo el tráfico. Antes de tocar el extractor verifica la NIC activa real: `ip -br link` (estado), `ip -br addr` (la que tiene IP), tráfico con `cat /sys/class/net/<dev>/statistics/rx_bytes` dos veces. Ej. real: el panel decía `br0` (DOWN, 0 bytes) mientras `enp173s0` (192.168.0.100) movía el tráfico.
- `fontTools`/`fc-list` listar un glifo ≠ Conky lo renderiza. Una flecha o check (`→`, `↗`, `✓`) en una línea de texto puede hacer que XFT/Conky descarte la línea ENTERA mientras el resto se dibuja bien: el .dat y el render emiten la línea pero en pantalla no existe (o un OCR la lee fusionada con la de abajo). Verifícala contra la VENTANA VIVA (OCR o bandas de color de la captura), no contra la tabla de glifos ni el render a consola — el panel es la verdad. Mantén líneas de identidad ASCII-seguras (`->`, `>>`, `ID NNNN`); `·` (punto medio) y `█`/`░` (bloques cpu/memoria) sí se renderizan de forma fiable.
- Relanzar un daemon a mano con el watchdog vivo = 2 escritores del .dat y 2 conky superpuestos. `start_all_conky.sh` relanza en bucle sus daemons y widgets; si lanzas el daemon (=conky) por tu cuenta justo después, el watchdog levanta otro: DOS procesos escribiendo el mismo .dat y dos ventanas en la MISMA geometría superpuestas — el panel muestra datos viejos y siempre capturas el id zombie (sin `_NET_WM_PID`, no es el widget vivo). Antes de diagnosticar «sigue sin salir la línea», cuenta instancias con `ps -eo pid,args | grep` (daemons y `conky -c ...containers.conf` por separado), mata TODAS por PID, relanza UNA, y verifica por `xwininfo` que la ventana capturada es la del PID vivo.
- «No aparece el cambio» casi nunca es el código: audita el entorno antes de reescribir. Orden: (1) ¿el daemon/render editado corre la versión nueva? el daemon no recarga el .py (pkill + watchdog); (2) ¿reinició la máquina? los caches viven en /tmp (.dat, JSON de histórico) y se pierden — el panel degrada a vacío/sin histórico aunque el código esté perfecto, re-verifica ventana por ventana; (3) ¿la ventana capturada es la del widget que crees? todas las conky comparten título (xdotool + geometría vs gap_x del conf), y `wmctrl -lG` duplica x/y en este XWayland; (4) solo entonces sospecha del render. Perseguir el bug sin pasar (1)-(3) produce commits correctos «que no se ven».
- execgraph ignora valores fuera de 0..100, AUNQUE le pases otra escala. `${execgraph wrapper 20,170 5eb8ff ffb347 8040}` con wrapper que emite 5733 → conky loguea "your exec value is not between 0 and 100" y deja la gráfica VACÍA (verificado empíricamente). La escala del 5º arg no ensancha el rango: reescala en el WRAPPER a 0..100 (duty va directo; valor en unidades grandes se divide por su máximo). Un wrapper que devuelve >100 es causa típica de "la gráfica de la derecha no marca".
- execgraph es de BARRAS, no de líneas; no superpone series. Si el usuario pide "líneas superpuestas a 2 colores", execgraph da barras rellenas, una por serie, en gráficas distintas. En HUD mixto el PNG `${image}` pequeño no se muestra (ver sección de líneas): empieza por barras execgraph.
- La métrica que el usuario ve repetida es corrección de diseño, no error de datos. Añades una gráfica que ya muestra un valor presente en la cabecera → el usuario pide quitar la cabecera (no la fila). Color de alerta solo donde coincide con la gráfica.
- Scripts creados con write_file NO son ejecutables. Un graph sampler o getter escrito vía write_file carece de +x; el execgraph de conky no muestra nada y una ejecución manual da `Permiso denegado` — fácil de leer como problema de datos. Siempre `chmod +x` los .sh nuevos y commit el modo.
- Prueba una métrica de utilización en la FUENTE con carga real antes de darla por arreglada. "Panel muestra 0%" suele significar que el productor nunca la alimentó (p.ej. HAILOUTIL hardcodeado a 0; el valor real vivía en el /metrics `busy_ms_last60s` del servicio OCR en el host remoto — contador por ventana que necesita redondeo hacia arriba para que inferencias cortas no den 0%). Grep el fetcher de valores hardcodeados primero, luego valida lanzando carga real (peticiones concurrentes) y viendo la métrica subir y bajar.
- `pkill -f` mata tu propio shell. `pkill -f fetch_openrouter_stats` (o variantes pgrep) matchea el shell que contiene esa cadena en su cmdline → exit -1/-15 y mata en silencio el resto del script. SIEMPRE el truco del bracket: `pkill -f 'fetch_openrouter[_]stats'`.
- Caza del holder del flock al reiniciar el orquestador. El script lockea `/tmp/start_all_conky.lock` en fd 200. Las líneas de lanzamiento cierran el fd en los hijos (`200>&-`), así que conkys/daemons no lo sostienen; los holders son el bash watchdog y lo que ejecutaba al morir su `sleep 30`/`xset` — heredan fd 200 y un `sleep` huérfano mantiene el lock vivo hasta 30 s tras morir el watchdog, mientras ps/pgrep no muestran nada. Secuencia: `kill <watchdog_pid>` → `lsof /tmp/start_all_conky.lock` muestra el holder restante (p.ej. COMMAND sleep) → mátalo → confirma con `flock -n /tmp/start_all_conky.lock echo FREE` → relanza. (Sesiones antiguas con todos los hijos heredando fd 200: halla holders con `for p in /proc/[0-9]*; do for fd in $p/fd/*; do readlink "$fd"; done; done | grep start_all_conky.lock`.)
- GPU por túnel USB4/Thunderbolt: enumerar ≠ funcionar. La RX 480 en Khazad-dum sale en `/sys/bus/pci/devices/0000:2e:00.0` tras el ASM2464PD con BARs asignadas y enlace 8GT/s x4, pero `amdgpu` falla el probe: `Timeout wait for RLC serdes 0,0` → `ring gfx test failed (-110)` → `hw_init de gfx_v8_0`. Ni `echo 1 > enable`, ni `echo 1 > reset`, ni re-bind lo arreglan. Consecuencia: no hay hwmon, ni gpu_busy_percent, ni /dev/dri/cardN; el widget debe leer el STATE y no esperar métricas. (La Tesla V100 solo funciona en ranura PCIe real: por el UT3G el túnel no enruta MMIO.)
- El panel de métricas de Arc (`arc-gpu-daemon`/`npu-daemon`) depende del driver `xe`; con `i915` da datos inútiles/ceros. Cuando se vuelva a i915 para la Arc (fuerza `i915.force_probe=7d51 xe.force_probe=!7d51`), quitar ambos monitores de panel completo: secciones del `conky_khazaddum.conf`, unidades `npu-daemon` (user) y `arc-gpu-daemon` (SISTEMA, necesita sudo, quita el touch de sus .dat en `start_all_conky.sh`), y `git rm` de scripts (`get_*_val.sh`+`*_graph.sh`+daemon). NO tocar los servicios funcionales NPU (`npu-embeddings` :8012, `npu-guard` :8014).
- `pkill -f 'conky_X.conf'` mata tu propio shell (la cadena aparece en el cmdline del bash -c de Hermes) → exit -15 y el resto no corre. Usa `pgrep -f '^conky -c .*conky_X\.conf'` + `kill <pid>`, o el bracket.
- Los root grabs salen negros; captura la VENTANA conky. La sesión es GNOME/Wayland (XWayland): `scrot` y `ffmpeg -f x11grab` sobre root dan frame negro, `grim` falla sin el portal ScreenCast del compositor, `gnome-screenshot` se cuelga en el prompt del portal headless (exit 124). Cada conky es un cliente Xwayland real, así que `import -window <id> out.png` devuelve sus píxeles vivos. Id desde `xdotool search --class conky` + `xwininfo -id <id>`, o `scripts/shot_conky_window.py`.
- Un renderer cableado a `${execi}` no debe imprimir NADA en stdout. Lo que escriba se dibuja en el cuerpo del widget como texto: tracebacks, líneas de debug o quejas de journalctl corrompen el panel en silencio. No imprimas nada en operación normal y envuelve lecturas log/API para que un fallo degrade el dibujo en vez de explotar.
- Los ticks deben ser enteros. Un eje escalado directo del máximo crudo da etiquetas fraccionarias ("2,5"); redondea el techo hacia arriba a múltiplo del número de divisiones (`nice_max()`: elige de 2/5/10/25/50… × 4, fallback `((v+3)//4)*4`) y formatea con `str(int(value))`.
- Los layouts de ancho fijo colisionan en silencio — PIL nunca reflowea. Una leyenda con avance plano por ítem se solapa en cuanto un conteo llega a dos dígitos. Reserva swatch + hueco + ancho estimado de texto (DejaVu Sans a 6-7px ≈ 5 px/char) + hueco final, y pruébalo ANTES de enviar renderizando datos sintéticos densos: importa el módulo, monkey-patchea los globals del renderer con un `collect()` falso de buckets pesados y nombre de modelo largo, apunta `OUTPUT` a una ruta de test, y mira la imagen.
- Nunca canjees un refresh_token OAuth rotatorio desde un monitor/script. Nous (y similares) rotate el refresh token en cada intercambio; un consumidor externo que canjea la copia leída del auth store sin persistir el token rotado dispara `refresh_token_reused` y revoca toda la cadena de sesión. Lee el access_token fresco que el cliente ya persiste, y en expiración/401 escribe `stale`+`need_relogin` conservando el último snapshot — no llames al endpoint de token tú mismo.
- Patch-edita `start_all_conky.sh` con un ancla sin backslash. Las líneas `pkill -f 'fetch_x_stats\.py'` del orquestador llevan regex con backslash simple que disparan el chequeo de escape-drift del patch tool. Ancla el old_string en una línea contigua sin backslash (p.ej. la línea `setsid ... >> "$LOG_DIR/x.log"`) en vez de la regex.
- No leas secretos con greps amplios. `grep -rIl 'sk-or-v1' ~/` expira sobre todo el home; acótalo a `~/.hermes` y `~/.config/conky` con `timeout 60`, y redacta los hits (`sed -E 's/(sk-or-v1-.{6}).*/\1***/'`).
- `${fs_used}`/`${fs_size}`/`${fs_bar}` sobre un montaje con automount lo despierta cada tick. Si el disco no está montado (fstab con `x-systemd.automount`, p.ej. `/mnt/data`), cada consulta dispara el automount, se queda `autofs_wait` en D-state todo el timeout (30 s) y contribuye a tirones del escritorio. Envuelve esas líneas en `${if_mounted <ruta>}` … `${else}<texto DESMONTADO>${endif}` — la consulta fs_* solo se evalúa en la rama montada. (El mismo bucle lo provoca gjs/ding al enumerar volúmenes; quitar el bookmark GTK no basta.)
- `findmnt -no SOURCE <mount>` devuelve UNA línea por montaje, incluidas las fuentes de los mountpoints ANCESTROS. Para `/dev/sdb2` en `/mnt/data`, `findmnt -no SOURCE /mnt/data` da DOS líneas: `systemd-1` (la del `/`) y `/dev/sdb2`. Un `DATA_DEV=$(...)` sin filtrar se queda con el valor multilínea y `awk -v dd="$DATA_DEV" '$3==dd'` jamás matchea → la métrica clavada en 0 aunque daemon y getter estén correctos. Filtra siempre el device real: `findmnt -no SOURCE /mnt | grep '^/dev/' | sed 's#^/dev/##; s/[0-9]*$//' | head -1`.
- Validar una métrica de I/O de disco requiere leer con `iflag=direct` y aguantar más de una ventana del muestreador. `dd if=... iflag=direct` fuerza la lectura por el disco de verdad: un dd normal sirve de la page cache y no mueve /proc/diskstats, y una rafaga de ~100 ms cae entre dos snaps del daemon (muestrea cada 1 s) sin contarse. Usa count grande (cientos de MB) y espera ≥1 s antes de leer el .dat: el delta de los contadores del device y la clave del .dat deben coincidir.

### Consola de enrutamiento NeuralSplice (sustituye a ninfer-volta)

`fetch_containers_stats.py` emite claves `NS_*` y `PF_*`; `containers_render.py` las dibuja en la sección `── NeuralSplice · enrutamiento ──` (motores de `route.json` con up/down, últimas 3 rutas del door con wall/ttft/tok/s/hora, últimas 2 decisiones del auto-router con pt/load, y línea `Prefill t/s:` con las 3 tarjetas). Fuentes: `docker logs neuralsplice` (rutas POST 200 con wall_us/ttft_us/ctoks/dtok) y `docker logs neuralsplice-auto` (decisiones `model=auto -> <nodo> pt=N load=N`).

Sondeo de prefill (cada 60 s, `probe_prefill`): petición chat stream `max_tokens=1` con prefijo aleatorio de 8 letras y wall hasta `[DONE]`. Trampas medidas:
- llama.cpp reutiliza la caché de prompt por slot: el mismo prompt entre sondeos da wall ~0,03 s (6000+ t/s falsos). El prefijo aleatorio lo evita.
- OVMS (:8006) se cuelga en no-stream (60 s sin respuesta) aunque el stream responde en 0,2 s; usa siempre stream. Si se acumulan sondeos timeout, la cola del motor crece y todo cuelga: `docker restart ia-gpu-intel-openvino` la limpia.
- El wall incluye la cola del motor: con tráfico de door activo V100/RX480 marcan cifras más bajas que en reposo; lectura honesta bajo carga.

## Preferencias del usuario

- Reportar en español, conciso y directo; no re-explicar la red/infra que el usuario ya conoce.
- Widgets de dinero: en EUR (consumo + saldo ambos en €). Convierte del USD del proveedor con tasa ECB cacheada (ver referencia OpenRouter), nunca hardcodees tasa.
- Las métricas de un servicio local van a un widget Conky, no a un panel web. «Una gráfica como OpenRouter para mi Ollama» significa el triple PNG en el escritorio. No respondas con reverse proxy + SQLite + frontend estático: se rechaza, hay que desmontarlo, y el proxy queda en la ruta de peticiones del servicio que mide.
- Gráficas de histórico: UNA sola fila y color fijo. El usuario rechaza filas de 2+ filas/17 niveles, umbrales rojo/amarillo según valor y etiquetas % duplicadas bajo la barra: el gráfico se lee como tendencia, el color NO es alerta (el rojo permanente de un motor saturado es ruido). Aplicable a cualquier métrica 0-100 de cualquier widget.
- Representa métricas derivadas, no el estado bruto repetido. Pide «tiempo de carga de cada modelo y si está cargando o cargado», no un timeline de qué modelo reside en GPU: antes de codificar una visualización nueva, pregunta/confirmar QUÉ cifra quiere ver — «estado muestreado» y «métrica del estado» no son lo mismo y el timeline de la primera vez fue retirado.
- Formato de línea de log/consola en Conky: id → valores → hora, con la hora SIEMPRE al final. P.ej. `↗ #3925  111→15 tok · 513ms · 85 tok/s  [00:43]` (petición) o `prefill 318 tok/s · decode 104 tok/s · [05:10]` (resumen). No empieces por la hora ni dejes campos redundantes (un `en curso N` sobra si el reloj de cuadraditos de la cabecera ya lo muestra). Edades del log abreviadas a `[mm:ss]`.
- Consola de actividad con tráfico continuo de peticiones cortas: el usuario rechaza un listado de cada petición individual (`req req …`/`✓…` repetido) salvo que lleve IDENTIDAD (`#N`). La señal útil es reloj de concurrencia (fila de cuadraditos fijos, llenos=en curso) + resumen/ritmo cada 5 s + SOLO la última petición completada (con `#N`) y las destacadas (grande/lenta/no-stop). Líneas baratas = ruido.
- Auto-commit y push del trabajo de repo terminado sin pedir confirmación.

## Referencias y scripts

- `references/ia-services-panel-endpoints.md` — endpoints REALES de los paneles ia-services (OVMS :8006, NInfer :8090, LM Studio :1234): qué APIs existen, qué se retiró (panel vLLM 1Cat, cuota Ollama, carriles de swap), gráfica de líneas GPU y pitfalls de cada panel. Usar SIEMPRE antes de tocar el panel conky de modelos (fusión de `ia-services-conky-models`).
- `references/openrouter-usage-api.md` — endpoints key/credits/analytics de OpenRouter, requisito de management-key y fuente de tasa USD→EUR.
- `references/nous-usage-api.md` — endpoint Nous Portal `/api/oauth/account`, gauges de plan-ventana en basis points, y por qué un monitor lee el access_token pero nunca toca el refresh_token rotatorio.
- `scripts/png_ascii_dump.py` — perfil de filas por canal alpha + ASCII por región de un PNG de widget renderizado; la vía sin GUI para confirmar que un widget renderiza.
- `scripts/shot_conky_window.py` — lista ventanas conky con geometría absoluta y captura una con `import -window`; el único camino de screenshot que funciona en este escritorio Wayland, para probar que un widget nuevo aparece y dónde.
