---
name: seafile-swarm-admin
description: Use when administering the homelab Seafile Swarm stack.
---

# Seafile Swarm Admin (v11.0.13, stack `seafile` en Swarm, datos en GlusterFS gv0 en .193)

## Cliente en Khazad-dum: solo SeaDrive
El cliente de escritorio Seafile (`seafile-gui`/`seafile-daemon`, applet `seafile-applet`) fue DESINSTALADO; no volver a instalar ni a documentarlo como parte del stack. El único cliente local es **SeaDrive** (`seadrive-fuse` + `seadrive-gui`), que monta `~/SeaDrive` por FUSE y guarda su estado en `~/.seadrive/` (`accounts.db`, `data/`). Consecuencia operativa: no hay replicación por carpetas ni carpeta local `~/Seafile`; todo el acceso al contenido es a través del montaje FUSE, así que los scripts que buscan un daemon `seaf-daemon` o directorios `.seafile-data` devuelven vacío por diseño. `~/workspace/scripts/check-seafile-sync.sh` comprueba el daemon y el montaje FUSE, no carpetas sincronizadas.

### Caché on-demand
SeaDrive **es** on-demand por diseño (FUSE con placeholders); lo que se llena es `~/.seadrive/data/file-cache`. El límite se edita en la GUI y queda en `~/.config/SeaDrive/Seafile Drive Client.conf`; el limpiador interno puede no borrar nada (log: `Removed 0 files`) aunque el límite sí se lea (`file-cache-mgr.c: cache size limit is N`). Por eso hay recorte propio: `~/.local/bin/seadrive-cache-prune.py` + `seadrive-cache-prune.timer` (systemd user, diario). Purgar la caché es seguro con el daemon parado: son copias de datos que ya están en el servidor.

### PITFALL: no usar `download-info` como sonda de lectura
`GET /api2/repos/<id>/download-info/` con el token del usuario **rota el repo token** en el servidor. El cliente guarda el viejo en `~/.seadrive/data/repo.db` (tabla `RepoProperty`, clave `token`) y a partir de ahí toda descarga de bloque devuelve **403** y las lecturas dan `Input/output error` aunque el bloque exista y tenga tamaño correcto. Regla: para comprobar permisos usar la web/API de listado, nunca `download-info`; si ya se rotó, escribir el token devuelto en `repo.db` y reiniciar el daemon.

### El daemon seadrive lo lanza SIEMPRE su GUI
`seadrive -d ... -f ~/SeaDrive` lanzado a pelo (p.ej. desde un servicio systemd user) monta un **FUSE fantasma**: la entrada aparece en `mount`/`/proc/mounts` pero `ls` del mountpoint da ENOENT y ninguna librería es accesible. La GUI (`seadrive-gui`) es quien registra la cuenta y monta de verdad; el arranque correcto es el autostart `~/.config/autostart/seadrive.desktop` (delay 0). Matar el daemon sin parar la GUI hace que ésta lo relance y ambos peleen por el pidfile (`Failed to lock pidfile ... Seadrive is already running`): parar GUI y daemon juntos, por PID exacto.

### Escritorio GNOME apuntando a una librería SeaDrive
`XDG_DESKTOP_DIR` debe apuntar DIRECTAMENTE a la ruta FUSE (p.ej. `/home/arkantu/SeaDrive/My Libraries/Escritorio`), nunca a un symlink: en cada login `xdg-user-dirs-update` corre en `graphical-session-pre.target`, antes de que el FUSE monte, y si el destino no existe regenera DESKTOP a `$HOME/` — y DING/nautilus con el home como escritorio entra en crash-loop (`Launching DING process` repetido cada ~5 s en `journalctl --user -b`). Requiere drop-in de `xdg-user-dirs.service` con `ExecStartPre` que espere al FUSE.

Procedimiento completo (poda, prueba de on-demand, resync de tokens, reparación tras crash, tablas para diagnosticar 403, escritorio GNOME): `references/seadrive-client.md`.

## Stack
- Manager .105, datos/seahub corren en .193. Servicios Swarm con prefijo **`servidordomestico_`** (`servidordomestico_seafile`, `-seafile-db`, `-seafile-memcached`); los contenedores son `servidordomestico_seafile.1.<slot>.<id>` y cambian de id en cada `--force`, así que localizar el contenedor con `docker ps | grep seafile` antes de cada `docker exec`. Dentro del contenedor los datos están en `/shared/seafile/{seafile-data,ccnet,logs}`. Ports mode=host.
- **PITFALL: `docker stack rm servidordomestico` borra TODOS los servicios del stack** (seafile, homeassistant, immich, jdownloader), no solo los que se están reparando. El yml canónico del stack completo es `/home/arkantu/produccion/servidordomestico/servidordomestico.yml` (9 servicios); los yml por servicio en `produccion/stacks/...` son restos obsoletos. Para recuperar tras un `stack rm`: scp del yml completo a .105 y `docker stack deploy -c /tmp/sd.yml servidordomestico`.
- **PITFALL: Swarm ignora `network_mode: host`** (el servicio cae a la red overlay por defecto `servidordomestico_default`). El datapath overlay del clúster está roto (ningún nodo tiene device vxlan ni ruta a las subreds 10.0.x; tráfico inter-nodo falla en ambas direcciones), pero los **puertos publicados mode=host siguen funcionando** para tareas ya creadas; los sandboxes nuevos en .193 no reciben ruta ingress. Consecuencia: no depender de overlay para nada nuevo; si hace falta aislar un servicio, correrlo como compose plano en .193.
- Bases de datos MariaDB: **`seafile_db` y `seahub_db`** (no existe base `seafile`); usuario root con la password del yml (`MYSQL_ROOT_PASSWORD`).
- Puertos publicados SOLO en el nodo que ejecuta la tarea: **8300**→contenedor 80 (nginx interno de la imagen seafile-mc: sirve seahub web + fileserver), **8301**→8080 (seafdav). En otros nodos (ej. .105) no hay nada escuchando.
- MariaDB y memcached viven en la red overlay `seafile-net` (10.0.2.x); no publicar.
- SSH a .105: clave ya configurada (`ssh arkantu@192.168.0.105` entra directo, sin password) para listar/deployar el swarm. A .193 sigue `sshpass -p akelarre ssh -o StrictHostKeyChecking=no arkantu@192.168.0.193`.

## Repliegue del stack desde el yml (`produccion/stacks/storage/seafile-stack/seafile-stack.yml`)
- Imágenes: SIEMPRE `192.168.0.101:5555/...` (registro vivo, HTTP insecure en ambos nodos RPi5). El registro en `.105:5555` está muerto; si el yml lo referencia, un redeploy con imagen no cacheada falla `failed to resolve reference`.
- Bind de datos: device `.../seafile/data` (nivel data, NO `data/seafile`): el entrypoint `01_create_data_links.sh` de seafile-mc enlaza `/shared/seafile/{conf,ccnet,seafile-data,...}` y necesita existir `/shared/logs` y `/shared/nginx` — ambos viven en el nivel data del volumen.
- Placement: todos los servicios (db, memcached, seafile) a `node.hostname == raspberrypi5-1-nas` (.193): es el único nodo con `/mnt/swarm-gluster` (symlink a gv1) y con las imágenes en caché; el bind debe existir en el nodo donde corre la tarea.
- Despliegue: `scp` del yml a .105 y `docker stack deploy -c /tmp/seafile-stack.yml servidordomestico` (prefijo de servicios `servidordomestico_`). Tras deploy, `docker service update --force` por servicio y comprobar `docker service ps --no-trunc` (el estado "Ready" de un segundo es transitorio en crash-loop; mirar `Exited (1)` y logs del contenedor).
- Dir `db` de mariadb: si falta en gv1, crearlo (`sudo mkdir -p /mnt/gv1/swarm-storage/seafile/db`) o el bind del contenedor db no monta.

## Fix recurrente: overlay rota / pylibmc ServerDown
Síntomas: mariadb inalcanzable, seahub log `pylibmc: SERVER HAS FAILED AND IS DISABLED`, login web sin CSRF token, y errores de sincronización/timeout en SeaDrive.

### PITFALL: bind de datos roto en .193 (nginx 107 / 502 en seafdav)
El stack bind-ea `seafile-data` a `/mnt/swarm-gluster/swarm-storage/seafile/data`, pero esa ruta NO existe en .193 (el gluster gv1 está montado ahí como `/mnt/gv1`; `/mnt/swarm-gluster` solo existe en los nodos rpi3b .101-.104). Síntoma: nginx del contenedor en crash-loop con `open() ... failed (107: Transport endpoint is not connected)` o `mkdir: cannot create directory '/shared/nginx': Input/output error`, puertos 8300/8301 muertos (000 en LAN, 502 por el proxy) y `docker service update --force` que "converge" sin arreglar nada porque el bind sigue roto. Fix: `sudo ln -sfn /mnt/gv1 /mnt/swarm-gluster` en .193 y luego --force del servicio desde .105. Verificar con PROPFIND a :8301 (207). La contraseña WebDAV de seafdav vive en el keyring de Khazad-dum, item `Seafile Authentication` (colección login).

Si tras el symlink el contenedor sigue con EIO/107 en mkdir, la causa casi siempre es el **fuse de gv1 en .193 enfermo**: el ufw del nodo brick (.105) bloquea el puerto de datos del brick (ephemeral, p.ej. 58168) y el cliente fuse pierde la conexión a ese subvol — mkdir desde el namespace del contenedor da EIO aunque en el host funcione. Arreglo: abrir el puerto del brick en el ufw de .105 desde la LAN (`ufw allow from 192.168.0.0/24 to any port <puerto> proto tcp` + udp; el puerto sale de `gluster volume status`), remountar fuse limpio (matar el proceso fuse por PID, `umount -l /mnt/gv1`, `setsid nohup glusterfs --process-name fuse --volfile-server=localhost --volfile-server=<brickhost> --volfile-id=/gv1 /mnt/gv1 &`), y --force del servicio para que el contenedor re-enlace. Verificar mkdir desde un contenedor desechable con el mismo bind antes de reiniciar el stack.
1. Los `docker service update` se lanzan SIEMPRE desde el manager .105 (.193 es worker y los rechaza): `docker service update --force servidordomestico_seafile-db` y `--force servidordomestico_seafile-memcached`
2. `docker service update --force servidordomestico_seafile` (obligatorio: el pool de pylibmc guarda sockets muertos y sigue colgado aunque memcached ya responda)
3. Si el overlay TCP sigue roto: `systemctl restart docker` en .193 y luego --force de nuevo.

### Diagnóstico de errores de sincronización en SeaDrive
- Logs del cliente: `~/.seadrive/logs/seadrive.log` (daemon) y `seadrive-gui.log`; el log del daemon contiene bytes binarios → `tail -c N | strings | grep -iE 'error|fail'`.
- `QIODevice::read (QSslSocket): device not open` cada ~3 min en seadrive-gui.log = chequeo de conexión de la GUI fallando; no implica que el daemon haya dejado de sincronizar (mirar sus transiciones `sync state ... synchronized`).
- Para separar red de servidor: ping al API desde localhost dentro del propio contenedor seafile (`http://127.0.0.1:80/api2/auth/ping/`). Si timeouts también desde ahí, el server está colgado (casi siempre memcached) → sección anterior; si responde bien, el problema es la ruta (dominio público/NPM).
- Tras arreglar el server, matar el daemon `seadrive` y la GUI lo relanza sola; verificar que los repos vuelven a `synchronized` en seadrive.log.

## Usuarios v11: virtual-id en ccnet (NO auth_user)
- `createsuperuser` NO fija contraseña (crea ccnet user sin password); `auth_user` de Django no se usa.
- Fix de contraseña: dentro del contenedor, con env (SEAFILE_CONF_DIR=/opt/seafile/seafile-data CCNET_CONF_DIR=/opt/seafile/ccnet SEAFILE_CENTRAL_CONF_DIR=/opt/seafile/conf SEAFILE_RPC_PIPE_PATH=.../runtime DJANGO_SETTINGS_MODULE=seahub.settings PYTHONPATH=.../seafile/lib/python3/site-packages:.../seahub:.../seahub/thirdpart), script: `from seahub.base.accounts import UserManager; UserManager().get('<id>@auth.local').set_password('<pw>'); u.save()`.
- El login autentica por **contact_email** (tabla seahub_db.profile_profile, columna `user`=virtual-id, `contact_email`). Cambiar email admin = `UPDATE seahub_db.profile_profile SET contact_email='...' WHERE user='<virtual-id>'` vía `docker exec seafile_seafile-db.1` mysql. Admin actual: contact_email arkantu@gmail.com, virtual-id fad51fac52e34520b4245e417a3a9ba7@auth.local.
- `me@example.com` desactivado (is_active=false vía API admin v2.1).
- Importar `seahub.profile` por ORM da circular-import; usar SQL directo.
- Envío de scripts python/sh al contenedor: SIEMPRE patrón base64 (echo <b64> | base64 -d > /tmp/x.py) — el quoting vía ssh+docker exec rompe heredocs. Igual para SQL: `mysql -e` con identificadores reservados (`key`) o `desc` no sobrevive al doble salto ssh→sh; escribir el .sql a fichero y alimentar mysql por stdin.
- Propiedad y permisos en v11 están en **`seafile_db`**, no en `seahub_db`: `RepoOwner`, `RepoUserToken`, `SharedRepo`, `FolderUserPerm`, `RepoHead`, `RepoFileCount`, `RepoTrash`. `seahub_db` no tiene `RepoOwner` ni `Repo`: si una consulta de propietario da `ERROR 1146`, es que se está mirando la base equivocada.
- API admin dentro del contenedor: GET/PUT http://127.0.0.1:8000/api/v2.1/admin/users/ con Authorization: Token (token del admin).

## Verificación end-to-end (email completo obligatorio)
- `curl -u '<email>:<pw>' -X PROPFIND http://192.168.0.193:8301/seafdav/` → 207
- `curl -X POST http://192.168.0.193:8300/api2/auth-token/ -d 'username=<email>&password=<pw>'` → 200
- Login web: cookie CSRF de seahub es **sfcsrftoken** (no csrftoken) al simular POST.

## seafdav 500 en PROPFIND /: bloques corruptos en gv1
`wsgidav.dav_error.DAVError: 500` con `Failed to read object <repo>/<obj>: Error -5 while decompressing data: incomplete or truncated stream` = bloque/fs-object truncado o ausente en el almacenamiento (casi siempre gv1 fuse enfermo). Localización: datos en `seafile-data/storage/{blocks,fs,commits}/<repo-id>/<shard>/<id>`; el id del error es el obj id de `storage/fs`. Si el bloque falta en ambos bricks (distributed, sin heal), el fichero está perdido: o se borra de la librería o se migra el almacenamiento a disco local.

## Migración de seafile-data a disco local (.193)
El fuse de gv1 corrompe objetos de seafile de forma recurrente (escrituras truncadas cuando la conexión al brick cae). Bind definitivo: `/mnt/raid-ssd-pi-nas/seafile-data` (ext4 local, md0) en vez de `/mnt/gv1/swarm-storage/seafile/data`. Copia fiable desde los bricks directos (ext4 local, sin fuse): en .193 `sudo tar -C /mnt/raid-ssd-pi-nas/gluster_bricks/gv1/brick -cf - swarm-storage/seafile/data | sudo tar -xf - -C /mnt/raid-ssd-pi-nas/seafile-data`; en .105 el mismo tar sobre `/mnt/ssd-fast/gluster_bricks/gv1/brick` pipeado por ssh a .193. **rsync como usuario no basta**: los dirs `seafile/{ccnet,conf,logs}` y partes de `seafile-data` son 700 del uid seafile → Permission denied; el tar con sudo los copia. Verificar con `find <dest> -type f | wc -l` y `du -sh <dest>/seafile/seafile-data/storage` (cientos de GB, muchos ficheros pequeños: ~3G/min). Tras la copia: cambiar el bind en el yml y redesplegar.

## rclone / sync con Seafile
- PITFALL: el backend nativo `type=seafile` de rclone 1.76 NO funciona contra este v11: espera `/api/v2.1/` y aquí responde 404 HTML (el server solo expone el API clásico `/api2/` que da `pong` en `:8300`). No perder tiempo en auth-token v2.1; el camino que sí funciona es **WebDAV**:
  `rclone config create seafdav webdav vendor=seafile url='http://192.168.0.193:8301/seafdav' user='<contact_email>' pass="$(rclone obscure '<pw>')"`
  `rclone lsd seafdav:` lista las librerías (p.ej. Documentos). El user es SIEMPRE el **contact_email**, nunca el virtual-id.
- Para un backup remoto-to-remoto (ej. OneDrive→Seafile) sin copia local, desplegar el remote de destino como este WebDAV y el origen con su propio type; el `rclone.conf` resultante se vuelca a env vars `RCLONE_CONFIG_<REMOTE>_*` del servicio Swarm (los configs montados en Swarm son RO y rclone no puede escribirlos).
- `--backup-dir` en el `rclone copy/sync` para que nada se borre: `--backup-dir seafdav:OneDrive-backup/graveyard/$(date +%F)`.
- OneDrive Business tasa: usar `--transfers 4 --fast-list`.
- **OAuth OneDrive**: `rclone config create <name> onedrive` abre el navegador en `http://127.0.0.1:53682/auth?...`; el usuario autoriza su cuenta Microsoft ahí (el agente NUNCA teclea credenciales) y el token cae en el `rclone.conf`. Cuenta Personal (@hotmail/@gmail) = default; Business/O365 cambia el tenant.
- **PITFALL OneDrive Personal `400 ObjectHandle is Invalid` al resolver la raíz tras OAuth**: el client-id embebido de rclone no resuelve el drive por sí solo. Fix que funciona: consultar el drive via Graph API con el `access_token` del token ya guardado y fijar `drive_id` (y `drive_type=personal`) en la config:
  `curl -H "Authorization: Bearer <access_token>" https://graph.microsoft.com/v1.0/me/drive` → campo `id`, luego `rclone config update <name> drive_id=<id> drive_type=personal`. Re-extraer el token del `rclone.conf` con regex `sec = re.search(r'\[<name>\]\n(.*?)(?:\n\[|\Z)', c, re.S).group(1)` (la sección final no tiene sección de término detrás).
- **PITFALL rclone**: `-v` y `--log-level` son mutuamente excluyentes → `CRITICAL: Can't set -v and --log-level` y sale al instante; usar uno solo.
- Para `rclone copy` largo sobre WebDAV en rpi5 la tasa real es ~450 KiB/s (cuello el servidor, no el origen); al elegir qué traer, dimensionar el ETA y preferir subcarpetas sobre el drive completo.

## 403 CSRF detrás de nginx externo
Seahub no sabe que está detrás de proxy TLS. En /opt/seafile/conf/seahub_settings.py (en gluster, persiste):
- `CSRF_TRUSTED_ORIGINS = ["https://seafile.serviciosylaboratoriodomestico.site", ...]`
- `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`
Y en el nginx del frente: `proxy_set_header Host $host; proxy_set_header X-Forwarded-Proto $scheme; client_max_body_size 0;` (/seafdav/ → 8301, resto → 8300).
Simular proxy: GET/POST a 192.168.0.193:8300 con headers Host: <dominio> + X-Forwarded-Proto: https → POST debe dar 302 a /.
OJO: el dominio público pasa por el portal SSO auth.serviciosylaboratoriodomestico.site (forward_auth); las peticiones sin sesión SSO se redirigen allí antes de llegar a seahub.

## Nginx del frente (.101)
- No hay nginx nativo; es **NPM** (Nginx Proxy Manager en Swarm). Configs en /data/nginx/proxy_host/N.conf dentro del contenedor npm.
- Seafile = proxy_host 4.conf (server_name seafile.serviciosylaboratoriodomestico.site): / → 8300, /seafhttp → 8302, /seafdav/ → 8301, include authelia.conf.
- PITFALL: `proxy_pass http://<up>:<port>/` con barra final dentro de `location /seafdav/` BORRA el prefijo /seafdav y wsgidav devuelve 404/401; sin barra (verificado PROPFIND 207 vía dominio tras corregirlo).
- Tras editar: `docker exec <cid> sh -c "nginx -t && nginx -s reload"`.