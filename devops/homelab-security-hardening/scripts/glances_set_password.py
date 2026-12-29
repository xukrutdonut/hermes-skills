#!/usr/bin/env python3
"""Write a Glances hashed web password file for the service user.

Usage (as root, on the target host):
    python3 glances_set_password.py <plaintext> [username] [home]

Defaults: username='glances', home=that user's pw_dir.
Glances (web mode, `-u glances --password`) reads
<home>/.config/glances/<username>.pwd without prompting. The hash format is
salt$pbkdf2_hmac(sha256, pbkdf2_hmac(sha256, plain), salt, 100000).
The file is chowned to the service user and chmod 600.
"""
import os
import pwd
import sys

from glances.password import GlancesPassword


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    plain = sys.argv[1]
    username = sys.argv[2] if len(sys.argv) > 2 else "glances"
    if len(sys.argv) > 3:
        home = sys.argv[3]
        uid = pwd.getpwnam(username).pw_uid if _exists(username) else os.getuid()
        gid = pwd.getpwnam(username).pw_gid if _exists(username) else os.getgid()
    else:
        pw = pwd.getpwnam(username)
        home, uid, gid = pw.pw_dir, pw.pw_uid, pw.pw_gid

    cfg_dir = os.path.join(home, ".config", "glances")
    os.makedirs(cfg_dir, exist_ok=True)
    p = GlancesPassword(username)
    data = p.hash_password(p.get_hash(plain))
    path = os.path.join(cfg_dir, p.password_filename)
    with open(path, "w") as fh:
        fh.write(data)
    os.chown(path, uid, gid)
    os.chmod(path, 0o600)
    print(path)
    return 0


def _exists(name: str) -> bool:
    try:
        pwd.getpwnam(name)
        return True
    except KeyError:
        return False


if __name__ == "__main__":
    raise SystemExit(main())
