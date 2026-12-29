# SeaDrive cliente (Khazad-dum): caché on-demand, tokens y reparación

Todo asume `~/SeaDrive` montado por `seadrive-fuse` y estado en `~/.seadrive/`.

## Inspección rápida
```
du -sh ~/.seadrive/data/file-cache          # lo que hay cacheado de verdad
find ~/.seadrive/data/file-cache -type f | wc -l
mount | grep SeaDrive
pgrep -x seadrive ; pgrep -f '^/usr/bin/seadrive-gui'
tail -20 ~/.seadrive/logs/seadrive.log
```
`ls -A` en el montaje lista placeholders: tamaño real, 0 bytes en disco hasta que se abre el fichero.

## Purgar la caché (seguro)
1. Parar daemon y GUI (el `pkill -f seadrive-gui` mata también la shell que lo ejecuta: usar `pgrep -x seadrive` y el PID exacto de la GUI).
2. `find ~/.seadrive/data/file-cache -mindepth 1 -maxdepth 1 -exec rm -rf {} +`
3. Relanzar la GUI en background con el entorno gráfico:
   `env DISPLAY=:0 WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus XAUTHORITY=/run/user/1000/.mutter-Xwaylandauth.* /usr/bin/seadrive-gui`

## Poda automática (el limpiador interno no obedece al límite)
- `~/.local/bin/seadrive-cache-prune.py`: borra por `mtime` hasta dejar el 80% de `SEADRIVE_CACHE_LIMIT_GB` (default 10).
- `~/.config/systemd/user/seadrive-cache-prune.{service,timer}`: oneshot + `OnCalendar=daily` `Persistent=true`.
- Activar: `systemctl --user enable --now seadrive-cache-prune.timer`; comprobar con `systemctl --user list-timers seadrive-cache-prune.timer`.

## Verificar on-demand
Leer un fichero pequeño de cada librería y comprobar que la caché crece sólo por ese fichero:
```
b=$(du -sk ~/.seadrive/data/file-cache|cut -f1); cat "$F" >/dev/null; du -sk ~/.seadrive/data/file-cache|cut -f1
```
Si la caché no crece y el log dice `Failed to get block ... : 403`, es el token (siguiente apartado).

## Token de repo roto -> 403 en bloques
Síntoma: `seafhttp/repo/<id>/block/<blk>: 403`, seguido de `Read cache file ... timeout` y `Input/output error`, con el bloque presente en `storage/blocks` del servidor y tamaño correcto.
Causa: cualquier `GET /api2/repos/<id>/download-info/` **regenera** el token del repo; el cliente sigue con el antiguo.
Arreglo:
1. Leer el token nuevo de la respuesta `download-info` (campo `token`).
2. `sqlite3` de Python sobre `~/.seadrive/data/repo.db`: `UPDATE RepoProperty SET value='<token>' WHERE repo_id='<id>' AND key='token'` (la tabla no tiene PK; claves `repo_id,key,value`).
3. Reiniciar daemon para que recargue: `pgrep -x seadrive | xargs -r kill -TERM` y comprobar que vuelve a montar.
Nunca usar `download-info` como sonda de permisos: para eso, listado web/API o las tablas de `seafile_db`.

## Tras un crash del stack: commits temporales y fsck
- En `storage/commits/<repo>/<xx>/` pueden quedar ficheros con sufijo aleatorio (`<sha>.<XXXXXX>`). Validar que son JSON y renombrar al sha final (`mv f f.sin.sufijo`); no borrar.
- `./seaf-fsck.sh -r <repo>` desde `/opt/seafile/seafile-server-latest` (dentro del contenedor). Deja el head en un commit nuevo: el cliente sincroniza y vuelve a `synchronized`.
- Objetos de tamaño 0 son pérdida real de datos: `find storage/blocks/<repo> -type f -size 0` y lo mismo en `storage/fs`. Los ficheros que usen esos bloques darán `Input/output error` al abrirlos y sólo se recuperan de backup; no es un fallo del cliente.
- `RepoFileCount.files` (servidor) frente al número de objetos en `~/.seadrive/data/storage/fs/<repo>` sirve para confirmar que el árbol de metadatos bajó completo (los objetos locales incluyen directorios y commits antiguos, así que debe ser mayor o igual).

## Escritorio GNOME = librería SeaDrive (Khazad-dum)
Montar el escritorio de GNOME sobre `SeaDrive/My Libraries/Escritorio` (on-demand: los iconos se pintan de los placeholders, no requieren descarga).

### Piezas del arreglo
1. `~/.config/user-dirs.dirs`: `XDG_DESKTOP_DIR="/home/arkantu/SeaDrive/My Libraries/Escritorio"` — ruta FUSE directa, NUNCA un symlink intermedio.
2. Drop-in `~/.config/systemd/user/xdg-user-dirs.service.d/wait-seadrive.conf`:
   ```
   [Service]
   ExecStartPre=/home/arkantu/.local/bin/wait-seadrive-desk.sh
   ```
3. `~/.local/bin/wait-seadrive-desk.sh` (chmod +x): bucle hasta 120 s comprobando `[ -d "$DESK_FUSE" ]`, `exit 0` al verlo.
4. Autostart `~/.config/autostart/seadrive.desktop`: `X-GNOME-Autostart-Delay=0` (la GUI monta cuanto antes).
5. `systemctl --user daemon-reload`.

### Por qué es necesaria cada pieza
- `xdg-user-dirs.service` corre en `graphical-session-pre.target`, ANTES de que GNOME lance los autostarts; con el destino inexistente (FUSE aún sin montar) el update declara el dir "was removed" y regenera `XDG_DESKTOP_DIR="$HOME/"` en cada login. La GUI con delay 0 monta pronto y el `ExecStartPre` da margen para que el FUSE exista cuando el update decide.
- `XDG_DESKTOP_DIR="$HOME/"` hace que DING (Desktop Icons NG, `ding@rastersoft.com`) intente pintar todo el home incluyendo el FUSE completo: nautilus muere, gnome-shell relanza el proceso en bucle (~1 lanzamiento cada 5 s) y el escritorio queda vacío.
- Con la ruta FUSE directa, la GUI viva y el FUSE montado, el update respeta el valor (verificado: `systemctl --user start xdg-user-dirs.service` no reasigna).

### Verificación sin reiniciar
- Crash-loop DING: contar `journalctl --user -b | grep -c "Launching DING process"`, esperar 20 s y volver a contar; si sube ~5 lanzamientos hay crash-loop (valor correcto: estable o +1 por un toggle manual).
- Recargar DING tras tocar user-dirs: `gnome-extensions disable ding@rastersoft.com && sleep 1 && gnome-extensions enable ding@rastersoft.com` (también el relogin pinta los iconos).
- Montaje fantasma: `mount | grep seadrive` muestra entrada pero `ls /home/arkantu/SeaDrive` da ENOENT → daemon lanzado sin GUI; parar todo, `fusermount -u /home/arkantu/SeaDrive`, `mkdir -p` el mountpoint y relanzar la GUI.
- Matar procesos: NUNCA `pkill -f seadrive-gui` ni `pkill -f "seadrive -d"` — el patrón coincide con la propia línea de comandos del shell y se mata a sí mismo (SIGTERM -15). Usar PID exacto: `pgrep -f '^/usr/bin/seadrive -d'` y `pgrep -f '^/usr/bin/seadrive-gui'`.

## Diagnóstico de 403 "You do not have permission to access this library"
- `seahub.views.check_folder_permission` devuelve falso cuando `seafile_api.check_permission_by_path(repo,'/',user)` falla; el fallo real está en el core, no en seahub (no aparece en `seahub.log`).
- Comprobar en `seafile_db`: `RepoInfo` (nombre), `RepoHead`, `RepoOwner`, `RepoUserToken`, `RepoTrash`, `GarbageRepos`.
- Muchos de estos 403 son transitorios mientras el repo está bloqueado por fsck o el servicio se está reiniciando: reiniciar el daemon del cliente después de que el servicio esté arriba resuelve el estado `error` sin más.
- `manage.py shell` dentro del contenedor necesita `CCNET_CONF_DIR=/shared/seafile/ccnet`, `SEAFILE_CONF_DIR=/shared/seafile/seafile-data` y `PYTHONPATH=<seahub>/thirdpart:<seafile>/lib/python3/site-packages`; si falta `seafevents` en el path, falla en `seahub/base/models.py`. Para consultas sueltas, ir por SQL directo.
