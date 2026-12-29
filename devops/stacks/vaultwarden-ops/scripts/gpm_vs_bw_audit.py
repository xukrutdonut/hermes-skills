#!/usr/bin/env python3
"""Audit Google Password Manager (Chrome Linux) against a Vaultwarden/Bitwarden vault.

Decrypts ~/.config/google-chrome/Default/Login Data with the GNOME keyring
'Chrome Safe Storage' secret, reads the vault with `bw list items` and reports per
existing GPM entry: OK / password in another item / different password (with dates) /
missing. Never prints passwords.

Usage:
  python3 gpm_vs_bw_audit.py [--profile DIR] [--session-file FILE] [--bw PATH]
"""
import argparse, collections, datetime, hashlib, json, os, shutil, sqlite3, subprocess, sys, tempfile, urllib.parse


def keyring_secret():
    import gi
    gi.require_version('Secret', '1')
    from gi.repository import Secret
    svc = Secret.Service.get_sync(Secret.ServiceFlags.LOAD_COLLECTIONS, None)
    for col in svc.get_collections():
        for it in col.get_items():
            if it.get_label() == 'Chrome Safe Storage':
                it.load_secret_sync(None)  # returns bool; secret via get_secret()
                return it.get_secret().get_text()
    raise SystemExit("No 'Chrome Safe Storage' item in keyring")


def decrypt_chrome_logins(profile):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    sec = keyring_secret().encode()
    key = hashlib.pbkdf2_hmac('sha1', sec, b'saltysalt', 1, 16)
    src = os.path.join(profile, 'Login Data')
    tmp = tempfile.mktemp(suffix='.sqlite')
    shutil.copy(src, tmp)
    try:
        db = sqlite3.connect(tmp)
        cols = [r[1] for r in db.execute('pragma table_info(logins)')]
        if 'password_value' not in cols:
            raise SystemExit('unexpected schema: %s' % cols)
        rows = db.execute(
            'select origin_url, username_value, password_value, date_password_modified '
            'from logins').fetchall()
        has_webauthn = bool(db.execute(
            "select 1 from sqlite_master where type='table' and name='webauthn_credentials'").fetchone())
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    out, empty, bad = [], 0, 0
    for url, user, enc, modified in rows:
        if not enc or enc[:3] not in (b'v10', b'v11'):
            empty += 1
            continue
        try:
            d = Cipher(algorithms.AES(key), modes.CBC(b' ' * 16)).decryptor()
            p = d.update(enc[3:]) + d.finalize()
            pad = p[-1]
            if pad < 1 or pad > 16:
                raise ValueError('bad pad')
            p = p[:-pad]
            if len(p) >= 32:
                p = p[32:]
            pw = p.decode('utf-8', 'replace')
        except Exception:
            bad += 1
            continue
        if not pw:
            empty += 1
            continue
        dt = datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=modified)
        out.append({'url': url, 'user': user, 'pass': pw,
                    'modified': dt.isoformat(timespec='seconds')})
    return out, empty, bad, has_webauthn


def norm_host(u):
    u = (u or '').strip()
    if u.startswith('android://'):
        return 'android:' + u.split('@')[-1].strip('/').lower()
    if u.startswith('androidapp://'):
        return 'android:' + u.split('://', 1)[1].strip('/').lower()
    if '://' not in u:
        u = 'https://' + u
    h = (urllib.parse.urlparse(u).hostname or '').lower()
    return h[4:] if h.startswith('www.') else h


def load_bw(bw, session_file):
    sess = open(session_file).read().strip()
    subprocess.run([bw, 'sync', '--session', sess], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    r = subprocess.run([bw, 'list', 'items', '--session', sess],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit('bw list items failed: ' + r.stderr.strip()[:300])
    return json.loads(r.stdout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--profile', default=os.path.expanduser('~/.config/google-chrome/Default'))
    ap.add_argument('--session-file', default=os.path.expanduser('~/.cache/bw_session'))
    ap.add_argument('--bw', default='bw')
    a = ap.parse_args()

    gpm, empty, bad, has_webauthn = decrypt_chrome_logins(a.profile)
    items = load_bw(a.bw, a.session_file)
    logins = [i for i in items if i.get('type') == 1 and not i.get('deletedDate')]

    def pw(it):
        return ((it.get('login') or {}).get('password') or '')

    def un(it):
        return ((it.get('login') or {}).get('username') or '').lower()

    by_hu = collections.defaultdict(list)
    all_pw = collections.defaultdict(list)
    for it in logins:
        for u in ((it.get('login') or {}).get('uris') or []):
            by_hu[(norm_host(u.get('uri')), un(it))].append(it)
        if pw(it):
            all_pw[pw(it)].append(it)

    ok = 0
    issues = []
    for g in gpm:
        c = by_hu.get((norm_host(g['url']), g['user'].lower()), [])
        if any(pw(it) == g['pass'] for it in c):
            ok += 1
        elif g['pass'] in all_pw:
            issues.append(('OTRO_ITEM', g['url'], g['user'],
                           [it['name'] for it in all_pw[g['pass']][:4]]))
        elif c:
            issues.append(('PW_DISTINTA', g['url'], g['user'],
                           [(it['name'], it.get('revisionDate')) for it in c], g['modified']))
        else:
            issues.append(('FALTA', g['url'], g['user'], ''))

    fido = [it for it in logins if (it.get('login') or {}).get('fido2Credentials')]
    print('GPM con contraseña: %d | sin contraseña / blacklist: %d | fallos decrypt: %d'
          % (len(gpm), empty, bad))
    print('Vaultwarden: %d items, %d logins, %d con passkey' % (len(items), len(logins), len(fido)))
    print('Passkeys locales en GPM (tabla webauthn_credentials): %s' % ('sí' if has_webauthn else 'no'))
    print('Exactos host+usuario+password: %d/%d' % (ok, len(gpm)))
    for i in issues:
        print(' ', i)
    for it in fido:
        d = it.get('login') or {}
        print('BW passkey:', it['name'], d.get('username'))


if __name__ == '__main__':
    main()
