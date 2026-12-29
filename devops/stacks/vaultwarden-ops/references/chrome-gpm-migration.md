# Google Password Manager (Chrome Linux) → Vaultwarden: extraer y verificar

Antes de que el usuario borre GPM hay que poder demostrar que todo está en Vaultwarden.
GPM en Linux se puede descifrar localmente; la bóveda se lee con el CLI `bw`.

## 1. Leer los logins de Chrome

- DB: `~/.config/google-chrome/Default/Login Data` (SQLite; copiar a /tmp antes de abrir
  para evitar locks; el perfil puede estar en uso).
- Tabla `logins`. Comprobar columnas con `pragma table_info(logins)`: en versiones
  recientes la columna cifrada se llama **`password_value`**, no `encrypted_value`.
- Entradas con `password_value` vacío (`blacklisted_by_user=1` o androide sin pass) = lista
  "nunca guardar" de Chrome → no son contraseñas; contarlas aparte en el informe.

## 2. Descifrar (OSCrypt v11, Linux)

- Secreto: ítem de gnome-keyring `Chrome Safe Storage` vía Secret Service
  (`org.freedesktop.secrets`). `secret-tool` puede no estar instalado; usar python + gi:
  ```python
  import gi; gi.require_version('Secret','1')
  from gi.repository import Secret
  svc = Secret.Service.get_sync(Secret.ServiceFlags.LOAD_COLLECTIONS, None)
  for col in svc.get_collections():
      for it in col.get_items():
          if it.get_label() == 'Chrome Safe Storage':
              ok = it.load_secret_sync(None)   # devuelve bool, no el objeto
              sec = it.get_secret().get_text()
  ```
- Clave: `PBKDF2-HMAC-SHA1(secret, b'saltysalt', 1, 16)`.
- AES-128-CBC, IV = 16 bytes espacio (`b' ' * 16`), quitar prefijo `v10`/`v11` del valor.
- Unpad PKCS7; si el resultado mide >= 32 bytes, los primeros 32 son SHA256(host) →
  descartarlos y quedarse con el resto (la contraseña).
- Guardar el resultado en JSON temporal (chmod 600) y no volcar contraseñas al chat.

## 3. Normalizar y comparar (GPM vs bóveda)

- Agrupar por `(url, username)`; contar duplicados. **Filtrar contraseñas vacías en ambos
  lados antes de comparar**: una fila de `logins` puede tener `password_value` no vacío
  pero descifrar a cadena vacía (solo trae el prefijo SHA256(host)); y la bóveda tiene
  ítems sin password (apps Android). `sha256("") = e3b0c442…` hace que todos esos casen
  entre sí y reporten "contraseña presente en otro ítem" en falso. Contar aparte.
- Normalización de host en ambos lados (case-insensitive, quitar `www.`):
  - GPM: `android://<hash>@<package>/` → `android:<package>`; web → `urlparse.hostname`.
  - Vaultwarden/Bitwarden: las URIs Android se llaman **`androidapp://<package>`** →
    normalizarlas también a `android:<package>` (si no, ninguna app Android casa nunca).
- Algoritmo de veredicto por cada entrada GPM:
  1. Existe ítem login en Vaultwarden con mismo (host, username en minúsculas, password
     igual) → **OK**.
  2. Si no, pero el password existe en otro ítem login de la bóveda → **"presente en otro
     ítem"** (típico de contraseñas compartidas/antiguas: Google accounts, `mail.google.com`).
     No es un hueco; listar los nombres de los ítems.
  3. Si existe ítem en el host+usuario pero con password distinta → comparar fechas antes
     de opinar: GPM `date_password_modified` (microsegundos WebKit/Chrome desde
     1601-01-01 UTC) vs Vaultwarden `revisionDate` (ISO). La más nueva es la buena; NO
     sobreescribir la bóveda con la de GPM sin confirmar; la contraseña antigua de GPM
     puede no estar en la bóveda (decirle al usuario que se pierde si borra).
  4. Si no hay ítem con ese host+usuario → **FALTA** (crear ítem, flujo de import).
- Nunca imprimir contraseñas: comparar en proceso o reportar hash sha256 truncado.
- `bw sync` antes de listar; `bw list items --session "$(cat sesión)"`; filtrar `type==1`.
  El total puede incluir ítems de otros tipos (nota, tarjeta): no asumir que todo es login.
  Passkeys en bóveda = campo `login.fido2Credentials` no vacío (contar y listar
  nombre/usuario; no sale en el CSV de exportación).
- Script re-ejecutable: `scripts/gpm_vs_bw_audit.py` (descifra, compara y resume sin volcar
  secretos; usa `~/.cache/bw_session` o la sesión que se le pase).

## 4. Leer la bóveda con `bw`

- El CLI puede estar `locked` aun con caches locales: `bw status` solo indica estado, no
  valida sesión (ver SKILL.md).
- Si existe `~/.bw_master` (modelo `bwget` de esta máquina): desbloquear sin preguntar al
  usuario, p.ej. `bw unlock "$(cat ~/.bw_master)" --raw > ~/.cache/bw_session` o usar
  directamente `bwget`. NUNCA pedir la master password por el chat.
- Si no hay `~/.bw_master`, pedir al usuario que ejecute ÉL:
  `bw unlock --raw > ~/.cache/bw_session && chmod 600 ~/.cache/bw_session`
  (la contraseña se teclea en su terminal), y después leer el token del fichero.

## 5. Passkeys

- En Linux, Chrome guarda passkeys en su store WebAuthn (tabla `webauthn_credentials` en
  `Login Data` si existe). Si no aparece, el perfil no tiene passkeys locales → 0 que
  verificar aquí; los de la cuenta Google (creados en móvil) viven en el servidor y no se
  pueden exportar (CXP solo Android 14+/iOS 26+ con la app Bitwarden).
- Para tener un passkey en Vaultwarden hay que crearlo de nuevo desde el plugin Bitwarden.

## 6. Borrado de GPM (tras dar el visto bueno)

- Chrome: ⋮ → **Contraseñas y autocompletar → Gestor de contraseñas de Google →
  Configuración → "Eliminar todos los datos del Gestor de contraseñas de Google" →
  Eliminar datos → Eliminar**. Afecta a toda la cuenta Google y borra contraseñas **y
  passkeys**. En la misma pantalla, desactivar **"Preguntar si quiero guardar contraseñas
  y llaves de acceso"** para que deje de guardar.
- Android: Ajustes → Google → Gestionar tu cuenta → Seguridad → Gestor de contraseñas →
  Configuración (mismo toggle y borrado).
- La exportación CSV de Chrome es solo contraseñas: no incluye passkeys.
- Antes de borrar, avisar: la verificación local del perfil no ve passkeys creados con
  GPM desde el móvil; si existen, se borran también → comprobar `passwords.google.com`
  (Llaves de acceso) si el usuario usa GPM en el móvil.
- Al terminar la auditoría, borrar los temporales con secretos en claro (JSON de GPM
  descifrado, volcado de `bw list items`, copias de `Login Data`) y avisar de que la
  sesión de `bw` (`~/.cache/bw_session`) también se puede borrar.