---
name: zotero-desktop-ops
description: Use when launching or troubleshooting Zotero desktop app.
version: 1
author: arkantu
license: MIT
metadata:
  hermes:
    tags: [zotero, flatpak, seafdav, webdav, sync]
    related_skills: [zotero-mcp-index-ops, zotero-agent-flatpak-pi]
---

# Zotero desktop (Khazad-dum)

## Servicio nativo (zotero-native.service)
- Unidad de usuario `~/.config/systemd/user/zotero-native.service`: binario en
  `~/produccion/services/zotero/zotero-app/zotero`, API local :23119, perfil pi en
  `PI_CODING_AGENT_DIR=~/.pi/zotero`. Si el directorio `zotero-app` queda vacío (203/EXEC en bucle),
  re-descargar: `curl -sL "https://www.zotero.org/download/client/dl?channel=release&platform=linux-x86_64"`
  — desde Zotero 11 el fichero es **tar.xz** (no tar.bz2); extraer y mover el contenido de
  `Zotero_linux-x86_64/` un nivel arriba para que `zotero-app/zotero` exista.

## When to Use
- Zotero no arranca, no sincroniza, o hay que cambiar su configuración (sync WebDAV, credenciales, endpoints).

## Lanzar la app
- El binario real es el Flatpak `org.zotero.Zotero`. Lanza SIEMPRE:
  `flatpak run --command=/app/bin/zotero org.zotero.Zotero`
- El lanzador de escritorio (`~/.local/share/applications/org.zotero.Zotero.desktop`) traía `--command=zotero`, que dentro del sandbox resuelve al wrapper de Hermes; corregido a `--command=/app/bin/zotero`. Si el icono deja de arrancar, revisar ese campo Exec.
- Motivo: `~/.local/bin/zotero` es un wrapper del perfil Hermes; dentro del sandbox de flatpak `zotero` resuelve a ese wrapper y en vez de la app arranca el TUI de Hermes. Nunca lances `zotero` a secas ni `flatpak run org.zotero.Zotero` sin `--command`.
- El proceso vivo se comprueba con `pgrep -af 'bwrap.*zotero'`; sesión Wayland: wmctrl/xdotool NO ven la ventana, no los uses para confirmar que arrancó (mira el log del proceso y pregunta al usuario).

## Capturar salida al lanzar
- El terminal de Hermes envuelve cada comando en un shell que imprime su banner y tapa la salida del comando. Para ver errores de arranque: `flatpak run ... >/tmp/zotero.log 2>&1` y leer el fichero, o lanzar con subprocess desde execute_code.
- Ruido normal de arranque (no es error): `MESA: warning`, `Missing chrome or resource URL: chrome://...`, `Sandbox: CanCreateUserNamespace() clone() failure: EPERM`.

## Dónde está la configuración
- Datos: `~/Zotero/` (zotero.sqlite, logs/). Perfil cliente: `~/.zotero/zotero/<id>.default/prefs.js`.
- La configuración de sync WebDAV está en prefs.js, NO en zotero.sqlite: claves `extensions.zotero.sync.storage.protocol/url/username` y `extensions.zotero.sync.server.username`. Sin esquema, Zotero asume https.
- Logs de sync: `~/Zotero/logs/` (upgrade.log existe; los de sync solo aparecen tras intento de sync).

## Sync con Seafile (seafdav)
- Endpoint público: `https://seafile.serviciosylaboratoriodomestico.site/seafdav`; LAN: `http://192.168.0.193:8301/dav/` (puerto 8301 = seafdav del contenedor).
- Un 401 sin credenciales es la respuesta NORMAL (servidor vivo, exige auth); no es fallo. Con credenciales válida, PROPFIND debe listar.
- Si Zotero no sincroniza: primero verificar endpoint (401 = OK), luego credenciales en prefs.js, luego log de sync.

## "No puede acceder a las credenciales" (flatpak + keyring)
- Causa: el sandbox del flatpak no tiene política de diálogo en el bus de sesión hacia `org.freedesktop.secrets`; solo tiene `org.mozilla.zotero.*=own`. El keyring (gnome-keyring-daemon, colección `login`) sí contiene la entrada de Zotero (`Zotero Encrypted Storage`, tipo mozilla.firefox) y la de Seafile (`arkantu%40gmail.com@seafile...:443/Seafile Authentication`).
- Arreglo: `flatpak override --user org.zotero.Zotero --talk-name=org.freedesktop.secrets --talk-name=org.freedesktop.portal.Secret` y reiniciar la app (matar la instancia vieja con `kill -9` del bwrap antes de relanzar, sino la de instancia única bloquea la nueva).
- Inspeccionar entradas del keyring sin secret-tool: `busctl --user tree org.freedesktop.secrets` + `busctl --user introspect` por item (los métodos Get de Properties dan 'Invalid argument' vía busctl; introspect sí muestra Label/Type).
- Leer el secreto de un item (p.ej. la contraseña WebDAV guardada por Seafile): usar `/usr/bin/python3` (tiene el módulo `dbus`; el python de las herramientas de Hermes NO lo tiene). `svc.OpenSession(dbus.String('plain'), dbus.String(''))` devuelve `(algoritmo, session_path)` — el path de sesión es el SEGUNDO elemento, no el primero; luego `item.GetSecret(session_path)[2]` son los bytes. Con busctl el variante de OpenSession es impracticable; ir directo a dbus con python.
