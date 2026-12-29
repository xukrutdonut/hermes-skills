# NPM + Authelia: rutear un dominio y depurar bucles de login

Portado de `nginx-proxy-authelia-routing` (fusionada 2026-12-18).

## Cuándo usar

- Alta o cambio de proxy host en Nginx Proxy Manager (dominio → upstream interno).
- Queda un 302 a Authelia esperado pero el usuario se queda bucleado tras contraseña + OTP.
- 502/504 tras cambiar el upstream o recargar.

No es para montar NPM desde cero ni para diagnosticar el contenedor de la app: eso va por las
herramientas y logs del host de la app.

## Reglas duras

- El proxy se configura en el host que corre NPM, no en el host de la app. Verifica primero dónde
  está el contenedor (`docker ps | grep nginx-proxy-manager`) y en qué puerto expone 80/443/81;
  no des por hecho el host.
- El proxy host se define por `server_name` (dominio) + `set $server` / `set $port` +
  `proxy_pass $forward_scheme://$server:$port$request_uri`. El `proxy_pass` queda dentro del
  include `conf.d/include/proxy.conf`; si buscas una IP literal en `nginx -T` y no aparece, es
  normal: el destino está en `$server`/`$port` (ver también la sección del cuerpo sobre medir el
  upstream real).
- Authelia va como `auth_request` + `error_page 401 =302 https://auth.example.site/?rd=$target_url`
  incluido en el vhost. Un 302 a `auth.…` con `rd=` es comportamiento correcto (todavía no
  autenticado), NO un fallo.
- Tras editar ficheros en `/data/nginx/proxy_host/` o `/data/nginx/custom/`, validar (`nginx -t`)
  y recargar (`nginx -s reload`) en el propio contenedor. El panel/API de NPM regenera esos
  ficheros: si el cambio no aplica, corrige desde el panel (proxy host equivalente), no solo
  editando el fichero.
- Antes de tocar nada, mira el log de error del vhost (`proxy-host-<id>_error.log`) y el de
  acceso (`proxy-host-<id>_access.log`). El acceso dice a qué upstream se envió la petición
  (`[Sent-to …]`); el error dice el último upstream que falló. Un log antiguo no es el tráfico
  actual.

## Orden de comprobación

1. ¿Dónde está NPM y qué contenedor de la app está vivo? (`docker ps` en cada candidato; la app
   puede estar en otro nodo).
2. ¿Responde la app directa desde el host de NPM? `curl -s -o /dev/null -w '%{http_code}'
   http://<app-ip>:<puerto>/` → 200 esperado.
3. ¿Qué dice `nginx -T` del vhost? Busca el bloque por `server_name <dominio>` y comprueba
   `set $server`/`set $port`. Ojo: si el `nginx -T` no lista ese `server_name`, el fichero
   editado no está incluido (glob distinto o nombre con sufijo `.bak`).
4. Prueba desde el host de NPM con `Host:` explícito: `curl -sI -H 'Host: <dominio>'
   https://<ip-npm>/` y compara con la petición por dominio público.
5. Recarga y reintento; luego revisa `proxy-host-<id>_access.log` para ver la nueva petición y
   el `[Sent-to]` real.
6. Si hay 502/504: el upstream falla (app caída, puerto malo, firewall entre hosts). Si hay 302
   a Authelia y el usuario queda bucleado: ve a las secciones de bucles.

## Bucle de login en dominios neuropedialab.org (causa conocida)

- Authelia define `session.cookies` por dominio: `serviciosylaboratoriodomestico.site` →
  `https://auth.serviciosylaboratoriodomestico.site`, y `neuropedialab.org` →
  `https://auth.neuropedialab.org`. Una cookie emitida en el portal `auth.servicios...` NO viaja
  a `*.neuropedialab.org`.
- Por tanto, todo vhost de `*.neuropedialab.org` con Authelia debe usar el include
  `/data/nginx/custom/authelia-neuro.conf` con
  `error_page 401 =302 https://auth.neuropedialab.org/?rd=$target_url;` (no `auth.servicios...`).
  Si el include apunta al portal del otro dominio, el usuario se autentica y vuelve a recibir 401
  en bucle; en los logs de Authelia aparece `Access to https://<app> ... is not authorized to
  user <anonymous>` en ráfaga.
- El vhost `auth.neuropedialab.org` (proxy host id 1) sirve ambos nombres; el certificado debe
  incluir AMBOS SAN (`auth.neuropedialab.org` y
  `auth.serviciosylaboratoriodomestico.site`). Comprobar con
  `openssl s_client -servername auth.neuropedialab.org`; si el SAN no lo incluye, crear cert
  combinado vía POST `/api/nginx/certificates` con
  `meta:{dns_challenge:false,key_type:"ecdsa"}` y asignarlo al host 1 con PUT.
- Tras editar el include, `nginx -s reload` puede tardar ~1 s en aplicarse; verificar con
  `curl -sk -D - -o /dev/null --resolve <dominio>:443:192.168.0.101 https://<dominio>/` que el
  `location:` apunta ya a `auth.neuropedialab.org`.

## Bucle de login tras contraseña + OTP

- Distingue dos cosas: (a) el aviso del navegador (`Unrecognized feature: 'interest-cohort'` /
  `Permissions-Policy`) es ruido de una feature deprecada de Privacy Sandbox presente en la
  cabecera de Authelia; no es la causa del bucle. No lo «arregles» tocando la cabecera.
- Diagnóstico del bucle: en la consola del navegador mira si se repite la redirección a `/login`
  con el mismo `rd`, y la URL final (dominio de la app vs dominio de auth). Si el `rd` se pierde
  o se repite, es de cookie/sesión o del `auth_request` devolviendo 401.
- Busca el contenedor/servicio de Authelia y su log (`access_control`, `verify`, `http`). Confirma
  que el backend `authelia:9091` resuelve desde el contenedor del NPM (DNS de Docker) y que la
  política `access_control` incluye el dominio de la app y el `rd`.
- Si Authelia está en otro host, el `resolver 127.0.0.11` solo sirve para nombres de la red de
  Docker del NPM: usa IP o un resolver externo correcto.

## Verificación final

- `http` → 301 a https; `https` sin sesión → 302 a Authelia con `rd=<dominio>`; tras login → 200
  con el HTML real de la app (no el cuerpo de un 302 de nginx).
- Repite desde una red externa (no desde la LAN del servidor) para descartar que el
  navegador/cache esté sirviendo una respuesta vieja.
- Anota en el README de la app: dominio, upstream host:puerto, política de auth y cómo recargar.
