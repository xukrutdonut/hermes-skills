# Contener un servicio expuesto que ya recibió fuerza bruta

Aplica cuando un vhost de NPM estuvo (o está) público sin forward-auth y hay intentos
de login repetidos. El orden importa: primero cerrás el login, después bloqueás.

## 1. Medir el ataque desde el log de la aplicación, no del proxy

El log de acceso de NPM cuenta peticiones; el log de la app dice si hubo intento de
autenticación y desde qué IP (si el proxy pasa `X-Forwarded-For`).

```sh
L=/opt/npm_local/data/logs/proxy-host-<id>_access.log
# top clientes externos (NPM marca el cliente real como "[Client <ip>]")
{ cat $L; zcat $L.1.gz $L.2.gz; } 2>/dev/null \
 | grep -aoE 'Client [0-9.]+' | awk '{print $2}' \
 | grep -vE '^(10\.|172\.1[6-9]\.|172\.2[0-9]\.|172\.3[01]\.|192\.168\.)' \
 | sort | uniq -c | sort -rn | head -15
# intentos de auth por IP (formato Guacamole: "authentication FAILED ... from <ip>")
docker logs --tail 5000 <app> 2>&1 | grep -o 'Authentication attempt from [0-9.]*' | awk '{print $4}' | sort | uniq -c | sort -rn
```

- Los timestamps de `docker logs` van en hora local del host; comparalos con `date -u`
  antes de concluir "sigue atacando": un `--since 24h` mal interpretado da 0 falsos.
- Patrón típico de evasión: N intentos repartidos entre muchas IPs (1-3 fallos cada una)
  para no disparar el lockout por IP de la app. Un contador `1/5` repetido con IPs
  distintas es exactamente esto; el lockout por IP **no** te protege.
- Buscá éxitos: un `POST /api/tokens` con 200 desde una IP externa = credenciales
  comprometidas. Los 200 de `10.0.0.x` suelen ser tus propios clientes por VPN.

## 2. Bloquear a nivel de host (los puertos publicados por Docker no pasan por INPUT)

Un puerto publicado por Docker se DNATea en `nat/PREROUTING`, así que las reglas en
`filter/INPUT` llegan tarde o nunca. Bloqueá en `mangle/PREROUTING` (antes del DNAT) y
también en `DOCKER-USER`:

```bash
#!/bin/bash
# /usr/local/sbin/guac-blocklist.sh — idempotente, reconstruye la cadena
set -u
IPT=/usr/sbin/iptables
NETS="185.136.15.0/24 138.226.239.0/24"   # redes del ataque
build() { $IPT -t $1 -N GUACBLOCK 2>/dev/null; $IPT -t $1 -F GUACBLOCK
  for n in $NETS; do $IPT -t $1 -A GUACBLOCK -s $n -m comment --comment guac-bruteforce -j DROP; done
  $IPT -t $1 -A GUACBLOCK -m comment --comment guac-bruteforce-end -j RETURN; }
build mangle; $IPT -t mangle -C PREROUTING -j GUACBLOCK 2>/dev/null || $IPT -t mangle -I PREROUTING 1 -j GUACBLOCK
build filter; $IPT -C INPUT -j GUACBLOCK 2>/dev/null || $IPT -I INPUT 1 -j GUACBLOCK
$IPT -n -L DOCKER-USER >/dev/null 2>&1 && { $IPT -C DOCKER-USER -j GUACBLOCK 2>/dev/null || $IPT -I DOCKER-USER 1 -j GUACBLOCK; }
```

- Persistencia: en estos hosts el firewall se reconstruye con
  `/usr/local/sbin/lan-only-ports.sh` (`lan-only-ports.service`, enabled, oneshot). Añadí
  la llamada al final de ese script en vez de crear una unidad nueva — un `iptables` a
  mano desaparece al reiniciar.
- `ipset` y `-m set` no están disponibles: usá CIDR literales en la cadena.
- Verificá la cadena y el orden de los saltos (`iptables -t mangle -S PREROUTING`) después
  de `systemctl restart lan-only-ports.service`, y el servicio entero con el curl de 302.

## 3. Cerrar el login

Poner el vhost detrás del snippet de Authelia (ver SKILL.md) o retirar la publicación.
Comprobá con `curl --resolve <dominio>:443:127.0.0.1` desde el propio host: sirve para
validar el flujo completo sin salir a Internet, y desde la workstation para confirmar que
la exposición pública ya redirige.

## 4. Detección automática: fail2ban en el nodo del proxy, no CrowdSec del swarm

Un CrowdSec que corre en otro nodo del swarm **no puede ver** los logs de NPM (viven en
`/opt/npm_local/data/logs`, disco local de `.101`, no en gluster) y su `acquis.yaml`
formato `{"source":"file","filename":...}` es inválido (CrowdSec espera lista con
`filenames`), así que parsea 0 líneas. Si el agente no aporta nada, retiralo
(`docker service scale <svc>=0`) y hacé el baneo donde llega el tráfico.

fail2ban en el nodo de NPM, con la acción apuntando a `DOCKER-USER` (INPUT no ve los
puertos publicados):

```ini
# /etc/fail2ban/jail.d/stack.local
[DEFAULT]
backend = polling
banaction = iptables-multiport
chain = DOCKER-USER
action = %(banaction)s[name=%(__name__)s, port="%(port)s", protocol="tcp", chain="%(chain)s"]
ignoreip = 127.0.0.1/8 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12
```

Filtro para el formato propio de NPM (`[fecha] - <upstream_status> <status> - METODO https host "/path" ... [Client <ip>]`):

```ini
[Definition]
failregex = - \S+ (?:401|403) - POST https \S+ "/api/firstfactor".*\[Client <HOST>\]
```

Dos trampas que cuestan media hora cada una:
- **No ancles con `^\[...\]` ni declares `datepattern`**: fail2ban quita el prefijo de
  fecha antes de aplicar la failregex, así que el ancla nunca matchea (0 hits, sin error).
- **No uses grupo explícito `(?P<host>...)`**: esta versión responde "No failure-id
  group" y el filtro queda con 0 regex. Usá el tag `<HOST>`.

Probá siempre el filtro contra el log real antes de recargar:
`fail2ban-regex <log> <filtro> | grep -A2 Failregex` (buscá "1) [N]" con N>0).
Después un ban de prueba: `fail2ban-client set <jail> banip 203.0.113.9` y comprobá el
salto en `iptables -S DOCKER-USER`, luego `unbanip`. Orden de arranque:
drop-in `After=docker.service` (si no, Docker recrea `DOCKER-USER` y se pierde el salto).

## 5. Dejar el vhost solo en LAN/VPN (nginx, sin tocar el router)

Cuando ya hay forward-auth pero el servicio no necesita Internet, un `map` en
`/data/nginx/custom/http_top.conf` (se incluye en `http{}` **antes** de `proxy_host/*.conf`,
por eso los `map` están definidos a tiempo) resuelve el ACL sin romper el reto ACME:

```nginx
map "$remote_addr $request_uri" $guac_deny {
    default                                                      1;
    "~^(?:192\.168\.|10\.|172\.(?:1[6-9]|2[0-9]|3[01])\.|127\.)"  0;
    "~ /\.well-known/acme-challenge/"                           0;
}
```

y en el vhost (ámbito `server`, sirve también dentro de `advanced_config`):

```nginx
if ($guac_deny) { return 403; }
```

- **No concatenes variables** (`$a$b = "00"`): nginx falla con `unknown variable`.
  Un `map` con clave compuesta (`"$remote_addr $request_uri"`) hace las dos condiciones
  en una sola variable.
- El `if` de ámbito `server` corre en la fase rewrite, antes de `access`, así que el
  `allow/deny` no sirve para esto y un `deny all` a nivel server también bloquearía ACME.
- Verificá el caso externo con un fetcher de fuera (p. ej. `https://r.jina.ai/<url>`):
  debe devolver 403 de openresty. Desde la LAN el mismo curl da 302 a Authelia, y
  `/.well-known/acme-challenge/probe` debe dar 404 (no 403).

## 6. Endurecimiento que queda pendiente (decirlo al usuario)

- Usuario por defecto (`guacadmin` y similares) como objetivo nominal del ataque: renombrar
  y rotar contraseña.
- 2FA de la propia app (p. ej. `TOTP_ENABLED`) sigue desactivado aunque Authelia exija
  segundo factor: son capas distintas y conviene no depender de una sola.
- Si el servicio no necesita Internet (acceso por VPN disponible), proponer cerrar la
  publicación en el router en vez de solo autenticarla.
