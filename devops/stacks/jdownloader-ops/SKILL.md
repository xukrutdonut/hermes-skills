---
name: jdownloader-ops
description: "JDownloader: enlaces al LinkGrabber; atascos; cola; hoster."
category: devops
---

# JDownloader ops (.105 swarm)

Service: `servidordomestico_jdownloader` (image `jlesage/jdownloader-2`, WebUI :5800), running on 192.168.0.105 via SSH. All config/logs live on gluster at `/mnt/gv1/swarm-storage/jdownloader/config` (host path).

## Procedure

1. Confirm the container is Up: `docker ps --filter name=jdown`. Then check whether it was RESTARTED recently and why: `docker service ps servidordomestico_jdownloader --no-trunc --format '{{.Name}}|{{.CurrentState}}|{{.DesiredState}}|{{.Error}}'` plus host `uptime`. Distinguish the two causes before anything else:
   - **Host rebooted** (uptime minutes) → the previous task shows `Failed ... "task: non-zero exit (255)"` and `"No such container: <task-id>"`; that is dockerd losing container state across the reboot, NOT a JD crash. `swarm-recovery.service` force-updates every service after boot, so a "just restarted" container is expected.
   - **No reboot, container stable** → the problem is hoster-side, continue below.
2. Confirm it is actually idle and not slowly working: `find /mnt/swarm-gluster/swarm-storage/jdownloader/descargas -type f -newermt '<date 00:00>' | wc -l` and `ls -lt` on the same dir. Zero new files next to a spinning queue is the real symptom (folders with today's mtime are usually just JD re-creating the queue layout on startup, they are empty).
3. Find the newest log bundle: `ls -lt config/logs/` — one directory per JD restart, named `<epoch>_<date>`. Work inside the latest one, but read the previous bundle too: a session that ran overnight keeps writing until the restart, so it holds the whole history of the stall.
4. Classify the failure by link type BEFORE touching anything:
   - **Error dialog in UI / "plugin defect" or "HosterPlugin out of date"** → grep `PluginErrors.log.0` for the hoster name. Also read the per-hoster log `<hoster>_jd.plugins.hoster.<Plugin>.log.0` in the same dir — it contains the exact HTTP exchange and the account properties used.
   - **Links silently not starting / skipped** → grep `jd.controlling.downloadcontroller.DownloadWatchDog.log.0` for `setFinalLinkStatus` + hoster name; the reason is in the status suffix (`CONDITIONAL_SKIPPED|WaitForAccountTrafficSkipReason(...)`, `FINISHED`, `FAILED`, etc.).
   - **Update state** → `org.jdownloader.update.UpdateManager.log.0`: "Nothing to install" means JD is current and a persistent "plugin defect" is NOT an outdated plugin.
5. Verify the hoster account state from the JD log's account properties (`ACCOUNT_TYPE`, `VALID_UNTIL`, cookie storage) — do not guess whether the account is premium/expired from what the user believes.
6. Verify the hoster side directly from .105 with curl using the account cookies extracted from the JD log (xfss + login), same IP as JD. For generic XFSS hosters: GET the link page, then check for `traffic limit`, `<form ... method_premium>`, `File not found`. Daily-traffic questions: the XFSS `/account/?get_eta=1&token=<apikey>` endpoint returns the ETA as a `set-cookie: msg=...` (URL-encoded) on a 302 — read the Location/Set-Cookie, not the body.
7. Report the classification to the user before changing accounts/queue state. Renewing a premium plan does NOT restore consumed daily traffic — check the site's own policy text (e.g. traffic returns 24 h after each download) before recommending anything.

## Informe de estado de la cola ("¿como van las descargas?")

La cola vive en la BD interna, pero hay un snapshot legible por maquina en el
config: `config/cfg/downloadList<id>.zip` (host path
`/mnt/gv1/swarm-storage/jdownloader/config/cfg/downloadList*.zip`).

1. Toma el zip mas reciente (`ls -t`), descomprimelo en un dir temporal y parsea
   **cada entrada como un JSON por enlace** — no es un unico JSON grande, es un
   fichero por link con `name`, `url`, `host`, `size`, `finalLinkState`/`status`
   y `properties.ERROR*`.
2. Agrega con un script, nunca a ojo: total de enlaces, paquetes, conteo por
   `finalLinkState`, conteo por host, bytes completados vs bytes totales, y una
   lista aparte de los NO-`FINISHED` con su `properties.ERROR`.
3. Cruza los no terminados con `grep -ai <hoster> config/logs/*/downloadList.log`
   para tener la causa agrupada por hoster (plugin defect, cuota, skipped).
4. Para el ritmo real, no para el estado: mira el `.part` mas reciente de
   `descargas/` y compara su tamano dos veces separadas ~25 s (host path `/mnt/gv1/swarm-storage/jdownloader/descargas`). Eso da bytes/s
   actuales; el zip solo da la foto de la cola.
5. Presenta al usuario tres bloques separados: completados (n y GB), en curso
   (ritmo y fichero), y fallos agrupados por hoster con la causa. No mezcles
   "en cola" con "fallido".

## Pitfalls

- Usa el host path completo de gluster (`/mnt/gv1/swarm-storage/jdownloader/...`) al buscar config o descargas: el prefijo antiguo `/mnt/swarm-gluster/...` ya no existe (el montaje real es `/mnt/gv1`). Un glob con el prefijo equivocado no da error, devuelve cero coincidencias y se lee como "no hay datos". Verifica con `docker inspect` los `.Mounts` si el path cambia otra vez.
- Treat "HosterPlugin out of date / plugin defect" as a hypothesis, not a verdict: XFSS-based hosters (XFileSharingPro wrapper) escalate ANY unrecognized error page — including "Download traffic limit reached" — into ERROR_PLUGIN_DEFECT. Read the per-hoster log and the site response to find the real cause.
- UpdateManager saying "Nothing to install" kills the outdated-plugin hypothesis immediately; check it before suggesting updates or container restarts.
- Account expiry warnings in JD dialogs ("will expire soon") are about the plan period; they are unrelated to daily traffic limits. Verify the expire date on the site's account page.
- `docker logs` on the container is nearly useless for download issues — the real logs are the bundle in `config/logs/<epoch>/` on gluster.
- Do not try to recover the cause of a reboot on .105 from logs: the journal is not persistent (`journalctl --list-boots` lists only the current boot), there is no `/var/log/syslog`, and `last -x reboot` is empty. Report the reboot as observed, not as diagnosed.
- A retry loop looks like nothing happening: hundreds of identical `setFinalLinkStatus` lines for the same handful of links within a couple of minutes. Count them (`grep -o ... | sort | uniq -c`) instead of reading timestamps — 50 repeats per link per 2 min means the queue is spinning on a skip reason and never transfers.
- The hoster userpanel's "Traffic available today: N Mb" is the NOMINAL free quota, not the remaining balance; it stays at its full value while JD still gets `WaitForAccountTrafficSkipReason(... 240 MiB required)` from the same site. Treat JD's parsed skip reason + the file-size requirement as authoritative, and quote both figures to the user instead of concluding "traffic is available".
- Anubis / Techaro proof-of-work walls are an account-level dead end, not a plugin defect: the accountCheck log shows `Browser.checkForBlockedByAfterLoadConnection` in `antiDDoSForHost` with the page body "Anubis by Techaro". JD cannot solve the challenge, so that hoster's account is unusable until a browser-fresh cookie is imported or the hoster drops the wall — say so and offer to pull that hoster's links out of the queue.
- Report uptime, exit code and account state as separate facts. Collapsing "container restarted after host reboot" into "JD crashed" or into the hoster diagnosis makes the user chase the wrong thing.
- A cluster of log bundles minutes apart that each end cleanly (`Fire onShutDown / Create ExitThread`) is an **update chain**: JD pulled a new repo revision, invalidated the plugin cache and re-applied extensions, restarting itself several times. That is expected after a plugin update and reads as "JD keeps falling over" to the user. To prove the container is fine, check RestartCount, the JVM PID surviving a `jdadd`, and no new bundle after an operation — not the old stacks.

See `references/hoster-diagnostics.md` for XFSS hoster specifics (uploadcloud.pro incl. the Anubis anti-bot wall, hot4share free-quota semantics) and the curl recipes.

## Enviar enlaces al LinkGrabber (API MyJDownloader)

Inyecta URLs de descarga usando la API MyJDownloader (nube). No requiere tocar el swarm ni puertos.

```bash
# wrapper (desde este host):
~/.local/bin/jdadd URL [...] [--autostart] [--pkg NOMBRE]
# directo en .105:
ssh arkantu@192.168.0.105 "~/jdapi/bin/python ~/jdapi/jd-addlinks.py URL --pkg Nombre"
# stdin multilínea:
echo -e "url1\nurl2" | jdadd --pkg MiPkg
```

Archivos: script `~/jdapi/jd-addlinks.py` y venv python con `myjdapi` en `~/jdapi` (ambos en `.105`). El wrapper local `~/.local/bin/jdadd` delega por ssh. Credenciales MyJD (email, password, appkey, device `JDownloader@Docker`): viven en el script/MySQL del JD en `.105` — no copiarlas a skills.

Semántica:
- `add_links` recibe `links` como **string** con newlines (nunca lista; lista → `BAD_PARAMETERS`). El paquete se crea bajo `/descargas/<pkg>`.
- El contenedor ya se conecta solo a MyJD (autoconnect on); la API nube alcanza el device desde cualquier lado.

Pitfalls del envío:
- **`myjdapi` requiere el venv** (`~/jdapi/bin/python`), no el python del sistema (falla `ModuleNotFoundError`). Python 3.13.
- **Conexión transitoria**: el primer `connect()` puede fallar con `MYJDConnectionException: No connection established` si choca el refresh de direct-connections. El script reintenta ×3; manualmente, volver a `connect`.
- **Clase correcta**: paquete `myjdapi`, clase `myjdapi.Myjdapi()` (mayúscula M). Linkgrabber: `add_links(params=[{...}])` con dict y `query_links()` / `query_packages()` para verificar.
- Los enlaces tardan ~6-10s en aparecer en `query_links` (TEMP_UNKNOWN mientras analiza); esperar antes de verificar.
- **Un enlace no entrante es una pregunta, no un fallo del script**: si `add_links` devuelve éxito pero el enlace no aparece tras esperar, comprueba si el enlace es de un hoster bloqueado o inválido antes de reintentar (reintentar multiplica la cola con copias).
- **Lotes**: envía en bloque por `--pkg` con un nombre único por auditoría y verifica el número de enlaces añadidos contra el pedido; un envío parcial no es un envío fallido ni un envío completo.
- **Derechos / disponibilidad**: Anna's y libgen agregan material sin control de derechos; el envío a JDownloader es una descarga real. Restringe el flujo a material en el que el usuario tenga derecho a descargarlo y dilo explícitamente cuando el paquete incluya títulos dudosos.

Estado del stack (diagnóstico, no operación): la operación usa la API nube y no toca el stack. La vía local 'deprecated API' del JD (puerto 3128) está **descartada**: bindea a loopback del contenedor (jlesage#68) y exigiría socat/reversa frágil en swarm. Si un host protegido por NPM+Authelia da 500 público mientras local-IP funciona: revisar `security-stack-rpi3b_authelia` — suele ser el montaje gluster `/mnt/gv1` conectado en el nodo; `docker service update --force` tras remontar.
