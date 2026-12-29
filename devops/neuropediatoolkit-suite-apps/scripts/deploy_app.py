#!/usr/bin/env python3
"""Sube una app de neuropediatoolkit-suite a Hostinger por FTP.

Uso:
    python3 deploy_app.py haizea-llevant [--dry-run] [--files a.js b.css]

Las credenciales se leen del deploy_hostinger.py del suite (constantes
FTP_HOST/FTP_USER/FTP_PASS); no se duplican aquí.

Destino: /domains/neuropediatoolkit.org/public_html/app/<app>/
(OJO: el deploy_hostinger.py del suite usa 'neuropediatoolkit-org' con
guion, que NO existe. Aquí se usa el nombre real con punto.)

Sube todos los archivos visibles del directorio local de la app
(se salta .git, __pycache__ y dotfiles).
"""
import argparse
import ftplib
import importlib.util
import os
import sys

SUITE = os.environ.get("NPT_SUITE", "/home/arkantu/workspace/neuropediatoolkit-suite")
REMOTE_SEGMENTS = ["domains", "neuropediatoolkit.org", "public_html", "app"]
SKIP_DIRS = {".git", "__pycache__", "node_modules"}


def load_creds():
    path = os.path.join(SUITE, "deploy_hostinger.py")
    spec = importlib.util.spec_from_file_location("npt_deploy_cfg", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # solo define constantes bajo __main__ guard
    return mod.FTP_HOST, mod.FTP_USER, mod.FTP_PASS


def collect(app_dir, files=None):
    if files:
        return [f for f in files if os.path.isfile(os.path.join(app_dir, f))]
    out = []
    for name in sorted(os.listdir(app_dir)):
        if name.startswith(".") or name in SKIP_DIRS:
            continue
        if os.path.isfile(os.path.join(app_dir, name)):
            out.append(name)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--files", nargs="*", default=None)
    args = ap.parse_args()

    app_dir = os.path.join(SUITE, "apps", args.app)
    if not os.path.isdir(app_dir):
        sys.exit(f"No existe {app_dir}")

    remote_dirs = REMOTE_SEGMENTS + [args.app]
    files = collect(app_dir, args.files)
    print(f"App: {args.app}  local: {app_dir}")
    print(f"Destino: /{'/'.join(remote_dirs)}/")
    for f in files:
        print(f"  - {f} ({os.path.getsize(os.path.join(app_dir, f))} B)")
    if args.dry_run:
        print("dry-run: no se sube nada")
        return

    host, user, password = load_creds()
    ftp = ftplib.FTP(host, timeout=60)
    ftp.login(user, password)
    try:
        ftp.cwd("/")
        for seg in remote_dirs:
            try:
                ftp.cwd(seg)
            except ftplib.error_perm:
                print(f"Creando directorio remoto: {seg}")
                ftp.mkd(seg)
                ftp.cwd(seg)
        for f in files:
            with open(os.path.join(app_dir, f), "rb") as fh:
                ftp.storbinary(f"STOR {f}", fh)
            print(f"subido {f}")
        print("LIST remoto:")
        ftp.retrlines("LIST")
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()
    print("OK: subida completada. Verifica con md5 + cache-buster (ver SKILL.md).")


if __name__ == "__main__":
    main()
