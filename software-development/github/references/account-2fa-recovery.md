# GitHub account access: 2FA, passkeys, security keys, sudo mode

## Lost authenticator (TOTP) — what actually works

- GitHub Support does NOT reset 2FA on personal accounts. Do not send the user there as
the first option.
- Recovery paths at login: password → *More options* → *2FA recovery code* → *Begin
account or email recovery*, verified with a **recovery code**, a **verified device**, an
**SSH key**, a **PAT**, or a **security key/passkey**.
- Before declaring the user locked out, check for an active session and local factors:
  - Chrome cookies: `~/.config/google-chrome/Default/Cookies` (SQLite) — presence and
    expiry of `user_session` for `github.com` proves a logged-in browser session.
  - `gh auth status`: a `gho_` OAuth token is NOT a PAT and does not work for login
    recovery; note the scopes anyway.
  - `ssh -T git@github.com` → `Permission denied (publickey)` means the local SSH key is
    not registered, so SSH is not a recovery factor.
- With an active session, the TOTP app can be reconfigured without the old code:
  Settings → Password and authentication → **Authenticator app → Edit** → scan the new
  QR or use the setup key → enter a code from the NEW app → Save. When logged in, this
  does not ask for the old TOTP.
- Same page: **Recovery codes → View/Download** (store them in the password manager), and
  add a **passkey** or **security key** as extra factor.
- Also worth having: a classic PAT created while logged in as a recovery factor.

## Sudo mode

- It is not a page or a setting. It is the inline prompt (*Confirm access to your
  account* / *Sudo mode*) that appears when clicking **Edit**, **View** or any sensitive
  action in Settings → Password and authentication.
- Options offered depend on configured factors: security key, passkey, GitHub Mobile, TOTP
  code, and **password** (*Use password* / *Confirm with password*). Sudo lasts ~2 hours.
- If only the TOTP field appears, look for the "Use password" link; if GitHub does not
  offer it for that action, fall back to the login recovery flow above.

## Passkeys vs security keys on GitHub

- GitHub distinguishes **Passkeys** (discoverable credentials) from **Security keys**
  (2FA). A hardware FIDO key (e.g. Feitian `096e:0854`) can hold both; `lsusb` shows it,
  `fido2-token -L` / `ykman` may be absent.
- A hardware key's private key cannot be exported or copied into a software manager
  (Bitwarden/Vaultwarden) — by design. To have a portable passkey, create a NEW passkey
  and choose Bitwarden in the browser prompt (extension setting: Settings → Notifications →
  "Ask to save and use passkeys"), then keep the hardware key as a parallel factor.
- Adding a passkey in GitHub requires sudo mode.