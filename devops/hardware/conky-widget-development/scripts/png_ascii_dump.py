#!/usr/bin/env python3
"""GUI-free verification of a rendered Conky widget PNG.

On this host the desktop is GNOME/Wayland, so screen grabbing the widget is
useless (XWayland root is black). Instead prove the PNG that Conky displays has
content, and read the centre text of donut/stat widgets without opening a GUI.

Usage:
    python3 png_ascii_dump.py /tmp/openrouter_pie.png
    python3 png_ascii_dump.py /tmp/openrouter_pie.png --region 60 54 124 84

Without --region it prints an alpha-channel row profile (which rows have ink);
find the bands with content, then re-run with --region on a donut centre to
ASCII-render the glyphs and eyeball the number.
"""
import sys

from PIL import Image


def row_profile(im):
    px = im.load()
    w, h = im.size
    for y in range(h):
        n = sum(1 for x in range(w) if px[x, y][3] > 25)
        if n:
            print(f"{y:3d} {n:4d} " + "#" * int(n / 6))


def region(im, x0, y0, x1, y1, step=2):
    px = im.load()
    for y in range(y0, y1, step):
        print("".join(
            "#" if px[x, y][3] > 90 else ("." if px[x, y][3] > 25 else " ")
            for x in range(x0, x1)
        ))


if __name__ == "__main__":
    path = sys.argv[1]
    im = Image.open(path).convert("RGBA")
    print(f"{path}  size={im.size}")
    if "--region" in sys.argv:
        i = sys.argv.index("--region")
        x0, y0, x1, y1 = (int(v) for v in sys.argv[i + 1:i + 5])
        region(im, x0, y0, x1, y1)
    else:
        row_profile(im)
