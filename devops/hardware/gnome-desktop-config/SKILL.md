---
name: gnome-desktop-config
description: Configurar carpetas XDG, DING y pantallas en GNOME/Wayland.
version: 1.0.0
author: Hermes Agent
license: proprietary
metadata:
  hermes:
    tags: [gnome, wayland, xdg, desktop, xrandr, seadrive]
    related_skills: [conky-widget-development]
---

# GNOME/Wayland desktop config (Khazad-dum)

## When to Use

Cuando el usuario pide cambiar la carpeta Escritorio/Documentos, los iconos del
escritorio no se refrescan o van lentos, o cambia la disposición de pantallas
(y algo anclado, como conky, se muda de monitor).

Clase de tareas: carpetas XDG (Escritorio, Documentos, Descargas…), iconos de
escritorio (extensión DING), disposición de pantallas y lo que cuelga de ellas
(conky, portales, SeaDrive). Todo el estado vive en ficheros del usuario, sin
sudo.

## Carpetas XDG (Escritorio / Documentos / …)

Fuente de verdad: `~/.config/user-dirs.dirs` (`XDG_xxx_DIR="$HOME/..."`).
No editar a mano si se puede usar la CLI, que mantiene el formato:

    cp ~/.config/user-dirs.dirs ~/.config/user-dirs.dirs.bak-$(date +%Y%m%d-%H%M)
    xdg-user-dirs-update --set DESKTOP "$HOME/Escritorio"
    xdg-user-dir DESKTOP          # comprobar

- **Nunca apuntar un XDG dir a `$HOME/`**: es el síntoma de un dir roto (el
  escritorio muestra toda la home). Arreglarlo apuntando a la carpeta real.
- **Si la carpeta destino está en un FUSE que monta tarde (SeaDrive), apuntar a
  un symlink local, no a la ruta FUSE.** `xdg-user-dirs-update` (autostart)
  corre en el login antes de que se monte SeaDrive; con la ruta FUSE directa la
  carpeta no existe y el dir se puede resetear a `$HOME/`. Patrón: symlink
  `~/Escritorio -> "$HOME/SeaDrive/My Libraries/Escritorio"` y
  `XDG_DESKTOP_DIR="$HOME/Escritorio"`.
- SeaDrive sirve **stubs de 0 bytes** para ficheros no descargados: con
  `~/Documentos` local lleno de PDFs reales, NO lo apuntes a la carpeta de
  SeaDrive (`My Libraries/Documentos` solo trae 4 carpetas) salvo que el usuario
  lo pida. Preguntar cuando haya duda; por defecto `$HOME/Documentos`.

## Iconos de escritorio (DING) y su bucle de reinicios

DING (`/usr/share/gnome-shell/extensions/ding@rastersoft.com/app/ding.js`) lee
`xdg-user-dir DESKTOP`; para aplicar un cambio reinícialo (gnome-shell lo
relanza): `pkill -f '[d]ing\.js'` (con el bracket, o te matas a ti mismo).
Tras releer, el log debe mostrar `Creating desktop index`.

- **Bucle de DING cada ~6 s** (`journalctl --user -b | grep -c 'Launching DING'`
  ~600/h, con nautilus/gjs en `D` sobre autofs): deja el escritorio con lag y
  teclas repetidas. Es un problema propio, no de conky; se alivia reiniciando
  DING y evitando puntos de montaje automount colgados (ver la skill de conky:
  `${if_mounted}`).

## Disposición de pantallas y qué depende de ella

- `xrandr --listmonitors` manda. El arrastre de pantallas en Ajustes cambia el
  **primario** (p.ej. de +1920 a +0); todo lo anclado al primario se mueve:
  los conky (gap_x relativo al primario, ver skill `conky-widget-development`),
  la barra superior y los struts.
- Tras cualquier cambio de disposición: re-medir ventanas con `xwininfo -id`
  y recalcular gap_x; no asumir que las coordenadas de antes quedan.
