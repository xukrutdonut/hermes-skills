#!/usr/bin/env python3
"""Captura una ventana de Conky (cliente XWayland) para comprobar que el
widget se ve en el escritorio real y con que geometria.

El escritorio es GNOME/Wayland: capturar la raiz (scrot, ffmpeg -f x11grab,
import -window root) devuelve un PNG negro y grim necesita el portal ScreenCast
del compositor. La ventana de Conky, en cambio, es un cliente X real, asi que
`import -window <id>` devuelve sus pixeles de verdad (p.ej. 358x273 para un
widget de 350x230).

Uso:
    shot_conky_window.py                   # lista y captura la primera ventana
    shot_conky_window.py --list            # solo geometrias (X,Y WxH nombre)
    shot_conky_window.py --size 358x273    # elegir por tamano de ventana
    shot_conky_window.py --name ollama     # elegir por WM_NAME
    shot_conky_window.py --out /tmp/w.png

Salida: una linea por ventana (id, X,Y, WxH, nombre); con captura, un JSON con
la ruta y la geometria elegida. Exit 1 sin ventanas, 2 sin coincidencias.
"""

import argparse
import json
import subprocess
import sys

TIMEOUT = 15


def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=TIMEOUT).stdout
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return ''


def windows():
    """Lista las ventanas conky con geometria absoluta y nombre."""
    ids = [l.strip() for l in run(['xdotool', 'search', '--class', 'conky']).splitlines()
           if l.strip()]
    out = []
    for wid in ids:
        info = run(['xwininfo', '-id', wid])
        geo = {}
        for key, tag in (('x', 'Absolute upper-left X:'), ('y', 'Absolute upper-left Y:'),
                         ('w', 'Width:'), ('h', 'Height:')):
            for line in info.splitlines():
                if tag in line:
                    try:
                        geo[key] = int(line.split(':', 1)[1].strip())
                    except ValueError:
                        pass
        if 'w' not in geo:
            continue
        geo['id'] = wid
        geo['name'] = run(['xprop', '-id', wid, 'WM_NAME']).split('=', 1)[-1].strip().strip('"')
        out.append(geo)
    return sorted(out, key=lambda d: (d.get('x', 0), d.get('y', 0)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--size', help='WxH de la ventana, p.ej. 358x273')
    ap.add_argument('--name', help='subcadena del WM_NAME')
    ap.add_argument('--out', default='/tmp/conky_window.png')
    a = ap.parse_args()

    ws = windows()
    if not ws:
        print('no hay ventanas conky (fleet parada o DISPLAY incorrecto)')
        return 1
    for w in ws:
        print(f"{w['id']:>10}  {w.get('x', 0):>5},{w.get('y', 0):<5} "
              f"{w['w']:>4}x{w['h']:<4} {w['name']}")
    if a.list:
        return 0

    sel = ws
    if a.name:
        sel = [w for w in sel if a.name.lower() in w['name'].lower()]
    if a.size:
        want = tuple(int(v) for v in a.size.lower().split('x'))
        sel = [w for w in sel if (w['w'], w['h']) == want]
    if not sel:
        print('ninguna ventana coincide con el filtro')
        return 2

    w = sel[0]
    r = subprocess.run(['import', '-window', w['id'], a.out],
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        print('import fallo:', r.stderr.strip())
        return 3
    print(json.dumps({'captured': a.out, 'geometry': w}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
