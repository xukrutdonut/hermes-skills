---
name: vaultwarden-ops
description: "Use when operating Vaultwarden in the homelab swarm."
---

# Vaultwarden ops (homelab swarm)

Gestor de contraseñas self-hosted (compatible Bitwarden) del homelab.
URL: `https://vault.serviciosylaboratoriodomestico.site` — tras Authelia two_factor.

## Arquitectura (estado real, verificado)

- Stack **propio** `vaultwarden` en el swarm rpi3b (manager `.101`), NO un servicio dentro
  de `security-stack-rpi3b`.
- Red: overlay **externa** `security-stack-rpi3b_default` (10.0.1.0/24) con alias
  `vaultwarden` — NPM lo alcanza por ese nombre de servicio sin publicar puerto al host.
- Volumen: bind gluster `/mnt/swarm-gluster/swarm-storage/security-stack/vaultwarden`
  (DB `db.sqlite3` + `rsa_key.pem` en /data). Imagen corre como `user: "0:0"` para poder
  escribir sobre el bind mount gluster (root-only en host).
- Compose fuente: `~/produccion/vaultwarden-stack.yml` (Khazad) → copiado a `.101`
  (scp a los rpi3b puede fallar con `Connection closed`; copiar por stdin con
  `cat file | ssh ... 'cat > ~/file'`).
- Tarea Swarm suele caer en `rpi3b-2` (.102), no en el manager — usar `docker service ps`
  y conectar al nodo real para `docker exec`.

## PITFALL CLAVE: NO redeployar el security-stack desde su yml

`~/produccion/security-stack-rpi3b.yml` está **desactualizado** respecto al stack
realmente desplegado (rutas viejas `/mnt/rpi3b-gluster/...` vs reales
`/mnt/swarm-gluster/swarm-storage/security-stack/...`; NPM en `/opt/npm_local`).
`docker stack deploy -c security-stack-rpi3b.yml` regeneraría todos los servicios con la
config vieja y rompería el stack. Para añadir un servicio al security-stack: desplegarlo
como stack propio unido a la red overlay externa (ver `templates/vaultwarden-stack.yml`).
Antes de asumir rutas/mounts, leer el estado REAL con `docker service inspect <svc>` y
`docker stack services <stack>`.

## Desplegar un nuevo Vaultwarden (o añadir servicio al security-stack)

1. Copiar el compose desde `templates/vaultwarden-stack.yml` y ajustar dominio/alias.
2. Crear el dir de datos en gluster y chown a root:
   `ssh .101 "sudo mkdir -p <ruta> && sudo chown -R 0:0 <ruta>"` (arkantu no tiene sudo
   en rpi3b; root con la contraseña estándar del homelab sí).
3. Subir el compose por stdin y `docker stack deploy -c ~/vaultwarden-stack.yml vaultwarden
   --with-registry-auth`.
4. El pull de la imagen ARM tarda ~1 min en `Preparing` — no es fallo; esperar a `Running`.
5. NPM vhost + cert LE por API (receta en homelab-reverse-proxy-dns, references/
   npm-api-provisioning.md): forward_host `vaultwarden` (alias en la overlay), puerto 80,
   `include authelia.conf`, websocket upgrade ON (Bitwarden necesita /notifications ws).
   El `issued:false` del cert por API puede ir desfasado: comprobar el cert REAL en disco
   `/opt/npm_local/letsencrypt/live/npm-<id>/` y con `curl` sin `-k`.
6. ACL Authelia: regla `two_factor` para el dominio NUEVO ANTES de la wildcard one_factor
   (receta en homelab-reverse-proxy-dns; NO usar `kill -s HUP`, reiniciar el servicio).

## Alta de cuentas

- `SIGNUPS_ALLOWED=false` + `INVITATIONS_ALLOWED=true` en producción.
- Primera cuenta: `docker service update --env-add SIGNUPS_ALLOWED=true
  vaultwarden_vaultwarden`, el usuario crea su cuenta desde la URL, volver a false.
- La password maestra y los secretos del usuario NUNCA pasan por el agente ni por el chat.
  Guardar el issuer correcto de la app 2FA: `serviciosylaboratoriodomestico.site`.

## Acceso por API (agente y scripts) — SIN la password maestra

- El agente y los scripts NUNCA usan la password maestra del usuario. Para automatizar
  (alta masiva, lectura de scripts) se usa la **API key personal** de Bitwarden:
  Web Vault → Account settings → Security → Keys → View API Key → `client_id`
  (formato `user.xxx`) + `client_secret`. El usuario la guarda en `~/.bw-api-key.env`
  (chmod 600) y la escribe ÉL mismo — nunca se pide ni se pega en el chat.
- CLI: `bw config server https://vault.serviciosylaboratoriodomestico.site` ANTES de
  `bw login --apikey` (si no, intenta el servidor oficial). Descargar de
  `https://github.com/bitwarden/cli/releases/download/v<ver>/bw-linux-<ver>.zip` —
  el asset NO lleva arquitectura en el nombre.
- **REST directo (alternativa a bw CLI, validada)**: el grant OAuth contra
  `POST /identity/connect/token` con `grant_type=client_credentials&scope=api`
  EXIGE además `device_identifier` (y `device_name`/`device_type`) — sin él responde
  400 `device_identifier cannot be blank`. Devuelve un `access_token` (Bearer, ~2 h)
  para llamar `/api/sync`, `/api/ciphers`, etc. Los campos de los ciphers vienen
  SIEMPRE cifrados con la clave maestra del usuario (base64 ilegible): la API sirve
  para escribir/importar y sincronizar, nunca para leer un secreto en claro.
- Guardar el token de sesión en `~/.bw-access-token` (chmod 600) para scripts, y
  regenerarlo por OAuth cuando expire — nunca pegar la password maestra en nada.
- **Authelia bloquea la API por defecto** (la regla two_factor cubre todo el dominio,
  incluido `/identity/connect/token` → 302). Para que bw CLI/scripts funcionen, añadir
  en la ACL de Authelia una regla de bypass con `resources` para el dominio, ANTES de la
  regla two_factor (primera coincidencia gana): `^/identity/.*`, `^/api/.*`, `^/alive`,
  `^/notifications.*`. La web sigue tras 2FA; la API queda protegida por la API key.
  Receta de edición de la ACL en homelab-reverse-proxy-dns.
- Verificación del bypass: `POST /identity/connect/token` sin credenciales → **400**
  (responde Vaultwarden, authelia ya no intercepta); **302** = sigue bloqueado.
  `/alive` → 200. La raíz `/` debe seguir en 302 a auth (2FA intacto).

## Migración de credenciales dispersas (scripts → gestor)

Los ficheros sueltos a centralizar viven en `~/.hostinger_ftp_creds`, `~/.config/filezilla/
  sitemanager.xml`, `~/.config/npm-api.env`, `~/produccion/npm-api.env`, `~/.kanboard_token`,
  `~/.config/conky/.jd_creds`, `~/.hermes/auth.json`, `~/.pi/*/auth.json`, y los `.env` de
  stacks (`~/produccion/<stack>/.env`). Los scripts que necesiten credenciales deben leerlas
de la CLI/API de Bitwarden con un token de la organización, nunca de texto plano. Tras
migrar, borrar los ficheros sueltos (y su respaldo) — no dejar copias en claro.

**Import masivo (flujo validado)**: el agente genera el JSON de importación y el USUARIO
lo importa desde la web (Tools → Import data) — es el único paso que toca la password
maestra y debe ocurrir en el navegador del usuario, nunca en el chat.
- Formato estricto Bitwarden: `"type"` NUMÉRICO (`1` = login), NO la cadena
  `"login"` — el esquema "legible" con `type: "login"` falla en el import sin
decir el motivo. Por item: `{type, name, notes, login:{uris:[{uri}], username,
  password}, folderId:null, favorite:false}`.
- Guardar el archivo en `~/Descargas` (el directorio de descargas del usuario es el
  locale español, NO `~/Downloads`), chmod 600.
- `~/.kanboard_token` vive en `.105` (`~/.kanboard_token`, 32 chars), no en Khazad.

## Passkeys (llaves de acceso) en Vaultwarden

- Vaultwarden (`server:latest`) guarda passkeys: son `fido2Credentials` dentro de un ítem
  login, cifrados por el cliente; no hace falta config de servidor.
- En la extensión Bitwarden: Settings → Notifications → activar **"Ask to save and use
  passkeys"**. Al crear un passkey en un sitio, el popup "Save passkey as new login" lo
  guarda en el ítem (un passkey por ítem; se puede sobreescribir o crear uno nuevo).
- Una llave FIDO hardware (p.ej. Feitian `096e:0854`) NO se puede exportar ni subir a
  Vaultwarden: la clave privada vive en el hardware. Tampoco se importa un passkey de
  Google Password Manager/iCloud. Solo hay export/import JSON Bitwarden→Bitwarden, o CXP
  en móvil (Android 14+/iOS 26+). Para tener uno en Bitwarden hay que crear un passkey
  NUEVO desde el plugin.
- Ojo al borrar: "Eliminar todos los datos del Gestor de contraseñas de Google" borra
  también sus passkeys (las contraseñas exportadas en CSV no incluyen passkeys).

## Migración desde Chrome / Google Password Manager

Receta de descifrado de GPM en Linux, comparación con la bóveda y borrado de GPM:
`references/chrome-gpm-migration.md` (script re-ejecutable: `scripts/gpm_vs_bw_audit.py`).
Reglas: no pedir la master password por el chat; si no hay `~/.bw_master`, el usuario
mismo ejecuta `bw unlock --raw > ~/.cache/bw_session && chmod 600 ~/.cache/bw_session`.
Las entradas de `logins` con `password_value` vacío son la lista "nunca guardar" de
Chrome, no contraseñas; y las que descifran a vacío se excluyen de la comparación (no
hacer casar `sha256("")`). Al comparar URIs Android, Bitwarden usa `androidapp://<pkg>`.

## Acceso de scripts a secretos (helper `bwget`)

Los scripts del host leen secretos descifrados de Vaultwarden con el helper `~/.local/bin/bwget`:
```sh
bwget password "Hostinger FTP (neuropediatoolkit.org)"   # user: bwget username, todo: bwget item
```
- Archivos de soporte en Khazad (600): `~/.bw_master` (MASTER_PASSWORD=…), `~/.bw-api-key.env`
  (formato YAML `client_id:`/`client_secret:` en líneas separadas), `~/.bw_session` (sesión descifrada cacheada).
- bw moderno: `npm install -g --prefix ~/.local @bitwarden/cli` (el `bw-linux-x.x.x.zip` de GitHub puede
  venir viejo/erróneo; el 1.22.1 de 2022 no acepta `--passwordenv` ni del fitmente el unlock no interactivo).
- **La master password vive en disco** `~/.bw_master` para que los scripts corran desatendidos: es el modelo de
  Bitwarden (descifrar requiere la clave maestra en runtime), así que es equivalente en seguridad a los
  ficheros en claro de antes, pero con la fuente de verdad centralizada en Vaultwarden.
- **PITFALL: validar la sesión con una llamada real, NO con `bw status`.** `status` NO valida el token
  (devuelve `unlocked` con cualquier string si hay estado local). Usar `bw get password __noexiste__` y
  comprobar que devuelve "Not found" (sesión buena) vs error de auth (mala). El unlock no interactivo usa
  `bw unlock "$MASTER_PASSWORD" --raw` (posicional) y `bw login --apikey` con backoff por rate-limit
  (Vaultwarden limita logins repetidos ~min; múltiples `login` seguidos en un debug NO funcionan).
- Scripts ya migrados: `deploy_hostinger.py`, `legacy-scripts/upload_ftp.py`,
  `apps/neurobloom/scripts/deploy_neurobloom.py` (monorepo neuropediatoolkit-suite) y
  `~/.config/conky/fetch_jdownloader_stats.py` (item "JDownloader MyJD (Docker)").
- Referencia kanboard: `bwget item "Kanboard JSON-RPC"` da username=admin, password=token.
- NPM API: `bwget username|password "NPM API ops-hermes (produccion)"`.

## PENDIENTE (fase aparte, no hecha)
Los `.env` de los stacks docker (ia-services, security-stack, oficina-web, reev) contienen secrets que
consumen los contenedores en deploy. Migrarlos y reescribir el compose para leer de bw requiere reescribir
cada stack y asumir downtime — NO se hizo; siguen en los host. Alcanzar si el usuario lo pide por separado.
También `.hermes/auth.json` y `.hermes/.env` (credenciales del propio Hermes) se dejaron intactos: moverlos
rompería el arranque de Hermes.

## Escribir/escribir items con el CLI nuevo
- El CLI instalado (`bw --version` 2026.11.1, engine Rust) cambió la sintaxis de `create`/`edit`:
  exige el JSON **base64** (`encodedJson`), no JSON plano ni por stdin. `echo '{"..."}' | bw create item`
  o `bw create item '<json>'` fallan con `Error parsing the encoded request data`.
- Flujo que funciona: generar el item en `/tmp/bw_item.json` titulares (600), luego
  `ENC=$(base64 -w0 < /tmp/bw_item.json)` y `bw create item "$ENC" --session $S`.
  HTTP 400/parse = JSON mal; la clave master NO debe incluirse en el JSON (se cifra sola).
- Scripts que ya usen el flujo nuevo: para crear con la sesión de `bwget`, exporta
  `BW_SESSION=$(cat ~/.bw_session)` o pasa `--session "$S"`.

## Respaldos
Centralizadas las crestas, los ficheros en claro se retiraron; queda un respaldo cifrado AES-256 en
`~/.backups-creds/creds-enc-*.tar.gz.enc`, con la passphrase guardada en Vaultwarden como item
"Respaldo credenciales homelab" (nota segura). Descifrar: `openssl enc -d -aes-256-cbc -pbkdf2
-pass pass:PASS -in enc -out tar.gz`.

## Auditoría de credenciales (purga + brechas)

Exportar la bóveda y auditarla en disco (chmod 600, nunca volcar passwords al chat):
1. `bw list items --session $S` → snapshot JSON (`~/.bw_vault_snapshot.json`).
2. **Duplicados**: agrupar por (dominio normalizado sin `www.`, username). Si todos los passwords del
   grupo son idénticos → purgar todos menos el primero; si difieren → requieren decisión humana (cuidado:
   no asumir que son duplicados, puede haber cuentas distintas o una passwd vieja). Borrar con
   `bw delete item <id>` (guardar backup de los borrados por si acaso).
3. **Brechas**: HIBP k-anonimidad por cada password — GET `https://api.pwnedpasswords.com/range/{sha1[:5]}`,   comparar sufijo. **OJO**: un count alto = password común/filtrado (débil o reutilizado), NO garantiza
   que ESA cuenta estuviera en el breach del sitio. Comprobar también **reutilización**: mismo count HIBP
   en N sitios = mismo password compartido (agrupar por count). Riesgo real = reutilización masiva.
4. Salida: CSV priorizado (severidad CRITICO/ALTO/MEDIO/BAJO, sitio, usuario, apariciones, compartido_en,
   password sugerida) en `~/.bw_breach_action_list.csv` (600). Las passwords brechadas NO las puede cambiar
   el agente (es en cada web): se entrega la lista para que el humano las rote, empezando por las críticas
   reutilizadas. (En la bóveda de Google auditada en 12-2026: 71% brechadas, 12 passwords compartían 133
   sitios, peor 1 password en 76.)

### Test de vigencia de contraseñas (cribado de obsoletas)

Cuando el usuario pida "testear contraseñas obsoletas" / "dejar solo las actualmente funcionantes":
receta completa en `references/password-validity-testing.md`. Resumen: agrupar ítems por password
(empezar por los grupos reutilizados, p. ej. la misma contraseña en decenas de sitios), pre-filtrar
hosts vivos, probar logins en un navegador aislado por lotes de 8-10 guardando
OK/FAIL/CHALLENGE/NOFORM/UNCLEAR en JSON (600) y **borrar solo con FAIL demostrado o dominio/login
inexistente y confirmación del usuario**; los captcha/2FA se dejan para que los resuelva él en Chrome
y los sitios de banca/administraciones no se prueban automáticamente. Incluye además cómo rotar la
contraseña de un ítem OK (verificando con logout/login y actualizando el ítem con
`bw get item` → `bw edit item <id> "$(base64 -w0)"`) y cómo cerrar cuentas (IFTTT, Prezi).

## Diagnóstico

- TOTP rechazado ("the user input wasn't valid"): primero reloj del nodo, después secreto —
  receta completa en homelab-reverse-proxy-dns (sección TOTP).
  **Causa vista 2026-12-03**: `.103` (rpi3b-3, donde corre Authelia) arrancó con NTP
  inactivo y quedó ~6 min atrasado → TODOS los códigos TOTP fallaban pese a estar bien
  registrados. Fix: `timedatectl set-ntp true` como root en `.103` (contraseña estándar
  del homelab); el contenedor no necesita reinicio. Verificar con `date -u` vs otros nodos.
- Verificar servicio: `curl -s -o /dev/null -w '%{http_code}' --resolve
  vault.serviciosylaboratoriodomestico.site:443:192.168.0.101
  https://vault.serviciosylaboratoriodomestico.site/` → 302 a auth = flujo correcto.

## Operación

- Backups: Vaultwarden guarda TODO en `/data` (DB sqlite + claves). El bind gluster ya
  replica; una copia extra = snapshot del dir con la tarea parada o `docker exec ... sqlite3
  /data/db.sqlite3 ".backup /data/db.bak"`.
- Actualizar: `docker service update --image vaultwarden/server:latest vaultwarden_vaultwarden`
  (la imagen oficial no tiene tag ARM separado; es multi-arch).
- Reubicar tarea si un nodo cae: lo gestiona el swarm solo (bind gluster está en todos).

Ver `templates/vaultwarden-stack.yml` para el compose de referencia validado.
