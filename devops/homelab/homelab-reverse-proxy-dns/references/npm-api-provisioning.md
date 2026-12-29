# Provisionar hosts y certificados en NPM 2.x por API

Crear el vhost por API es preferible a editar `database.sqlite` + escribir el `.conf` a mano:
NPM genera el conf, registra el certificado con su nombre `npm-<certID>` y su renovación
automática queda bien enlazada. El puerto de administración es `http://192.168.0.101:81`.

## 0. ¿Existe ya un usuario de automatización?

En este NPM ya existe: **`ops-hermes`** (id 2, admin, fila en `user_permission` con `visibility='all'` y
`manage` en todo). Sus credenciales (user/pass) están centralizadas en **Vaultwarden** y se obtienen con
el helper `bwget`:
```sh
NPM_USER=$(bwget username "NPM API ops-hermes (produccion)")
NPM_PASS=$(bwget password "NPM API ops-hermes (produccion)")
```
(antes vivían en `~/produccion/npm-api.env`; ya no existe). Para obtener el token API: `curl -s -X POST
http://192.168.0.101:81/api/tokens -d '{"identity":"'$NPM_USER'","secret":"'$NPM_PASS'"}'`.
Si se perdió la contraseña no hace falta crear otro usuario: se resetea el `auth` de ese user sin tocar
al humano (bcrypt vive en `/app/node_modules`, hace falta `-w /app`; pasar el hash y la password como
argv para que el shell no expanda `$`):

```sh
NEWPASS=$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-20)
ssh host "docker exec -w /app <npm> node -e \"
const bc=require('bcrypt'); const db=require('/app/node_modules/better-sqlite3')('/data/database.sqlite');
const h=bc.hashSync(process.argv[1],10);
db.prepare(\\\"update auth set secret=?, modified_on=datetime('now') where user_id=2 and type='password'\\\").run(h);
console.log('len', h.length);\" '$NEWPASS'"
```

Luego `POST /api/tokens` con esa password. Detalle: `curl --data @~/ruta` no expande `~` — usar `$HOME/...`.

## 0.0 Crear un usuario de automatización desde cero

No guardes ni pidas la contraseña del usuario humano. Los tokens se piden a `POST /api/tokens`:

```sh
curl -s -X POST http://192.168.0.101:81/api/tokens -H 'Content-Type: application/json' \
  -d '{"identity":"<user>","secret":"<pass>"}' | jq -r .token
```

Si no hay cuenta de automatización, se puede crear directamente en la BD. **Dos trampas:**

1. `user` tiene columnas `NOT NULL` que la UI rellena sola: `avatar`, `is_deleted`, `roles`.
   El `auth` asociado exige `created_on`/`modified_on`.
2. Tras insertar el usuario, la API devuelve **403 "Permission Denied" en TODOS los endpoints**
   hasta que exista una fila en `user_permission` (modelo de permisos de NPM ≥2.16):
   `visibility='all'` y `manage` en `proxy_hosts`, `redirection_hosts`, `dead_hosts`,
   `streams`, `access_lists`, `certificates`.

```sh
# hash bcrypt con el propio bcrypt del contenedor (el módulo está en /app/node_modules)
docker exec -w /app <npm-container> node -e \
  "const b=require('bcrypt'); console.log(b.hashSync(process.argv[1], 10))" '<password>'
```

**El hash contiene `$`, y dentro de un heredoc SSH sin comillas el shell lo expande a basura**
(el campo queda con 12 caracteres y el login falla con "Invalid email or password"). Pasa el
hash en base64 y decodifícalo en el destino:

```sh
B64=$(printf '%s' "$HASH" | base64 -w0)
ssh host "python3 - <<'EOF'
import sqlite3, base64
h = base64.b64decode('$B64').decode()
...INSERT INTO auth (user_id, type, secret, meta, created_on, modified_on) VALUES (?, 'password', ?, '{}', datetime('now'), datetime('now'))
EOF"
```

Comprobación rápida: `select secret, length(secret) from auth` debe dar 60.

## 1. Crear el proxy host (payload mínimo)

```sh
TOKEN=$(curl -s -X POST http://192.168.0.101:81/api/tokens -H 'Content-Type: application/json' \
  -d "{\"identity\":\"$USER\",\"secret\":\"$PASS\"}" | jq -r .token)

curl -s -X POST http://192.168.0.101:81/api/nginx/proxy-hosts \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{
  "domain_names": ["app.ejemplo.site"],
  "forward_scheme": "http", "forward_host": "192.168.0.100", "forward_port": 8089,
  "access_list_id": 0, "certificate_id": 0, "ssl_forced": true,
  "caching_enabled": false, "block_exploits": true,
  "advanced_config": "include /data/nginx/custom/authelia.conf;",
  "allow_websocket_upgrade": true, "http2_support": true,
  "meta": {"letsencrypt_agree": false, "dns_challenge": false}, "locations": []
}'
```

- **`data must NOT have additional properties` = un campo que el esquema 2.16 no admite.**
  No adivines: `curl /api/schema` devuelve el OpenAPI 3.1 completo y cada endpoint trae sus
  `required`/`properties`. Extras que fallan habitualmente: `owner_user_id`, `enabled`,
  `hsts_enabled`, `trust_forwarded_proto`.
- El error `"<dominio> is already in use"` tras un primer intento exitoso significa que el alta
  anterior **sí** funcionó — listá `GET /api/nginx/proxy-hosts` antes de reintentar.

## 2. Certificado: endpoint propio, no `meta` del host

En 2.16 `meta.letsencrypt_agree` / `letsencrypt_email` **no** disparan la emisión (el PUT
devuelve `certificate_id: 0` y el `.conf` sale sin `ssl_certificate`). `meta` del certificado
solo acepta `dns_challenge`, `key_type`, `propagation_seconds`, `dns_*`, `certificate*`.

```sh
curl -s -X POST http://192.168.0.101:81/api/nginx/certificates \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{
  "provider": "letsencrypt",
  "domain_names": ["app.ejemplo.site"],
  "nice_name": "app.ejemplo.site",
  "meta": {"dns_challenge": false, "key_type": "ecdsa"}
}'
# -> devuelve el objeto con id (p.ej. 195) y meta.letsencrypt_certificate con fechas
```

Luego enlázalo con un PUT del host (mismo payload mínimo + `certificate_id`):

```sh
curl -s -X PUT http://192.168.0.101:81/api/nginx/proxy-hosts/<id> \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{ ...payload..., "certificate_id": 195, "meta": {"dns_challenge": false} }'
```

## 3. Recargar y verificar

El `.conf` se reescribe pero nginx puede seguir sirviendo la versión anterior: haz `nginx -s reload`
dentro del contenedor (un `nginx: [warn] conflicting server name ... ignored` de otros vhosts es
ruido preexistente, no tu error).

```sh
curl -sk -o /dev/null -w 'https %{http_code} -> %{redirect_url}\n' \
  --resolve app.ejemplo.site:443:192.168.0.101 https://app.ejemplo.site/
curl -s  -o /dev/null -w 'http  %{http_code} -> %{redirect_url}\n' \
  --resolve app.ejemplo.site:80:192.168.0.101  http://app.ejemplo.site/
```

Esperado con Authelia: `302 -> https://auth.../?rd=https://app.ejemplo.site/` en HTTPS y
`301` a HTTPS en HTTP (antes de recargar verás `404` en :80 y `000` en :443).
Otros chequeos útiles: que el upstream responda desde el propio contenedor de NPM
(`docker exec <npm> curl -s -o /dev/null -w %{http_code} http://<upstream>:<port>/health`) y que
`Remote-User` inyectado a mano **no** salte la protección (el `auth_request` se evalúa antes).

## 4. Cambiar de dominio: subdominio → dominio raíz (o cualquier reemplazo)

Un `server_name` solo puede estar en UN vhost. Dos vhosts con el mismo dominio conviven en disco
pero nginx sirve uno y loguea `conflicting server name ... ignored` para el otro, así que el
resultado depende del orden de carga: nunca dejes los dos «un rato».

Orden obligatorio: **borrar el vhost que ocupa el dominio, después el PUT que lo cambia, después
recargar.** Al revés, el PUT falla con `400 {"message":"<dominio> is already in use"}` y mientras
tanto el dominio raíz se queda sin vhost (los `curl --resolve` dan `000`).

```sh
# 1. comparar los dos vhosts antes de borrar (mismo forward_host/port, distinto cert)
curl -s http://192.168.0.101:81/api/nginx/proxy-hosts -H "Authorization: Bearer $TOKEN" \
 | python3 -c 'import sys,json;print([(h["id"],h["domain_names"],h["forward_host"],h["forward_port"],h["certificate_id"]) for h in json.load(sys.stdin) if "<dominio>" in "".join(h["domain_names"])])'
# 2. borrar el que ocupa el nombre
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE http://192.168.0.101:81/api/nginx/proxy-hosts/<viejo> -H "Authorization: Bearer $TOKEN"
# 3. PUT del que se queda, con domain_names nuevo + certificate_id del cert nuevo
# 4. reload y verificar (ver §3)
```

- **Borrar por API sí elimina el `.conf`** (`http=200` y el fichero desaparece). El `rm` manual
  del `.conf` solo hace falta cuando se borra la fila del SQLite a mano.
- El puerto/upstream no cambia en este tipo de migración: reusa el payload con los mismos
  `forward_*`, `advanced_config` (el `include` de Authelia incluido) y `ssl_forced`.

## 5. Certificados que ya no se pueden renovar (autenticador DNS desaparecido)

`POST /api/nginx/certificates/<id>/renew` devuelve `500` con
`The requested dns-hostinger plugin does not appear to be installed` cuando el cert se emitió con
un plugin certbot (DNS-01) que ya no está en la imagen. No reinstales el plugin para un solo
nombre: **emite uno nuevo por HTTP-01** (`meta.dns_challenge: false`, §2), enlázalo y borra el
caducado.

Antes de borrar un cert, comprueba que nadie lo referencia:

```sh
curl -s http://192.168.0.101:81/api/nginx/proxy-hosts -H "Authorization: Bearer $TOKEN" \
 | python3 -c 'import sys,json;print([(h["id"],h["domain_names"]) for h in json.load(sys.stdin) if h["certificate_id"]==<n>])'   # -> []
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE http://192.168.0.101:81/api/nginx/certificates/<n> -H "Authorization: Bearer $TOKEN"
```

Un wildcard `*.dominio` caducado emitido así solo se puede recuperar reinstalando el plugin y
repitiendo DNS-01, o emitiendo certs individuales host a host; dilo al usuario antes de prometer
«renovación automática».

Verificación de que el cert servido es el de la BD (el `.conf` se regenera al hacer PUT, así que
debe cuadrar solo):

```sh
docker exec <npm> sh -c 'grep -H "server_name\|ssl_certificate " /data/nginx/proxy_host/<id>.conf'
curl -svk --resolve <dominio>:443:192.168.0.101 https://<dominio>/ 2>&1 | grep -E 'subject:|expire date:'
```

