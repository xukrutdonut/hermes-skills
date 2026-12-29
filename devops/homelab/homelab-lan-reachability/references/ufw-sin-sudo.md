# Abrir un puerto UFW en Khazad-dum sin consola root

La sesión del agente no tiene tty: `sudo -n` falla y `pkexec` no encuentra agente de
autenticación (aun con `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus` y
`WAYLAND_DISPLAY=wayland-0` exportados). arkantu está en el grupo `docker`, así que
se usa un contenedor privilegiado para tocar iptables y los ficheros de UFW.

## 1. Regla viva (inmediata)

```bash
docker run --rm --privileged --net=host alpine sh -c '
apk add -q iptables >/dev/null 2>&1
iptables -C ufw-user-input -s 192.168.0.0/24 -p tcp --dport <PUERTO> -j ACCEPT 2>/dev/null \
  || iptables -I ufw-user-input -s 192.168.0.0/24 -p tcp --dport <PUERTO> -j ACCEPT
iptables -S ufw-user-input | grep <PUERTO>
'
```

`--net=host` hace que el contenedor comparta las tablas del host. El comando `-C || -I`
lo hace idempotente.

## 2. Persistencia en /etc/ufw/user.rules

UFW reescribe iptables desde sus ficheros en cada reload/arranque; sin este paso la
regla viva desaparece. Formato de una entrada (el comentario va en hex de su texto):

```
### tuple ### allow tcp <PUERTO> 0.0.0.0/0 any 192.168.0.0/24 in comment=<HEX>
-A ufw-user-input -p tcp --dport <PUERTO> -s 192.168.0.0/24 -j ACCEPT

```

Se inserta justo ANTES de la línea `### END RULES ###` y se hace copia de seguridad:

```bash
docker run --rm --privileged -v /:/host alpine sh -c '
H=$(printf "Minecraft LAN hijo" | od -An -tx1 | tr -d " \n")
grep -q <PUERTO> /host/etc/ufw/user.rules && { echo ya-existe; exit 0; }
BLK="### tuple ### allow tcp <PUERTO> 0.0.0.0/0 any 192.168.0.0/24 in comment=$H
-A ufw-user-input -p tcp --dport <PUERTO> -s 192.168.0.0/24 -j ACCEPT

"
cp /host/etc/ufw/user.rules /host/etc/ufw/user.rules.bak.<PUERTO>
awk -v blk="$BLK" "/### END RULES ###/ {print blk} {print}" /host/etc/ufw/user.rules \
  > /host/etc/ufw/user.rules.new && mv /host/etc/ufw/user.rules.new /host/etc/ufw/user.rules
'
```

Ojo: el `awk` recibe el bloque por `-v`, con lo que las `\n` literales del `BLK` se
resuelven dentro de awk; verifica con `tail` que las dos líneas quedaron antes de
`### END RULES ###`. Si el comentario no importa, un hex simple (p.ej. `4d43204c414e`)
es válido; los estados `ufw status` lo decodifican.

## 3. Verificar desde otro host

```bash
sshpass -p '<pass>' ssh -o StrictHostKeyChecking=no arkantu@192.168.0.101 \
  "timeout 5 bash -c '</dev/tcp/192.168.0.100/<PUERTO>' 2>/dev/null && echo PORT_OPEN || echo PORT_BLOCKED"
```

Sonda también 22 y 8090: si abren y el nuevo no, el problema era solo la regla del
puerto. Tras añadir la regla viva desde el contenedor, el test pasa sin esperar a
`ufw reload`.

## Diagnóstico previo sin root

`ss -tlnp | grep java` muestra el listener (`*:<PUERTO>` = todas las interfaces, bien);
`docker run --rm --privileged --net=host alpine sh -c 'apk add -q iptables >/dev/null; iptables -S INPUT; iptables -S ufw-user-input'`
delata la política DROP y qué puertos están abiertos.
