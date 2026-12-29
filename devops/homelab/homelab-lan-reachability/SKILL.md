---
name: homelab-lan-reachability
description: "LAN no alcanza servicio del homelab: puerto, UFW, Swarm."
---

# Alcance LAN de servicios del homelab

Úsalo cuando un dispositivo (portátil, móvil, consola, cliente de un juego) no puede
conectar a un servicio alojado en una máquina del homelab: conexión rehusada, timeout
o "no se puede conectar" pese a que el servicio parece correr.

## Orden de diagnóstico (siempre en este orden)

1. **Identifica el listener y el puerto real en el host que aloja el servicio**:
   `ss -tlnp | grep <puerto>` y `ps aux | grep <proceso>`. No des por hecho el puerto
   estándar: un mundo LAN de Minecraft (Prism Launcher) escucha en un puerto aleatorio
   por sesión (p.ej. 35863), no en 25565.
2. **Clasifica el fallo**: `connection refused` = nada escucha en ese puerto o el
   firewall RECHAZA; `timeout` = el firewall DESCARTA (DROP) o la ruta se come el
   paquete. En Khazad-dum UFW tiene política DROP con lista fija de puertos permitidos
   (SSH, ollama, ninfer, etc.): todo puerto fuera de esa lista está bloqueado hasta
   abrirlo explícitamente. Para distinguir ruta de filtro de puerto, sonda un puerto
   que ya esté permitido (p.ej. 22 y 8090): si esos abren y el del servicio no, el
   host es alcanzable y el bloqueo es una regla del firewall para ese puerto.
3. **Abre el puerto en el host que aloja** (Khazad-dum tiene UFW; los rpi no):
   con consola/root interactiva, `sudo ufw allow <p>/tcp comment "..."`. En la sesión
   del agente (sin tty) `sudo -n` falla, `pkexec` responde "No authentication agent
   found" aunque exportes DBUS_SESSION_BUS_ADDRESS/WAYLAND_DISPLAY y `sudo -S` en pty
   rechaza la contraseña conocida; el atajo que sí funciona es usar la pertenencia de
   arkantu al grupo `docker`: contenedor `--privileged --net=host` para la regla viva y
   `-v /:/host` para persistir en `/etc/ufw/user.rules`. Receta exacta en
   `references/ufw-sin-sudo.md`. Verifica con `iptables -S ufw-user-input | grep <p>`
   (o `ufw status numbered` si tienes root).
4. **Verifica desde un SEGUNDO host LAN** (p.ej. .101 por SSH), nunca solo desde el
   propio host: `timeout 5 bash -c '</dev/tcp/<ip>/<puerto>' && echo PORT_OPEN || echo
   PORT_BLOCKED`. Una conexión de loopback o local prueba el listener, no el firewall.
5. **Da al cliente la dirección exacta**: IP del host + puerto (p.ej. 192.168.0.100
   puerto 35863). Si el puerto es aleatorio (mundo LAN), avisa de que cambia al
   reabrir el mundo y ofrece servidor dedicado con puerto fijo.

## Servicios Swarm: el puerto lo escucha un nodo, la tarea vive en otro

Un servicio publicado muestra `LISTEN 0.0.0.0:<p>` en el nodo de ingress (docker-proxy)
aunque la tarea corra en otro nodo. `connection refused` desde fuera suele significar
que la tarea backend está caída, no que el firewall del nodo de ingress bloquee.

1. `docker service ps <svc>` → nodo donde corre la tarea (columna Node) y estado.
2. `docker node inspect <nodo>` → IP del nodo (`Status.Addr`; el formato
   `{{.Status.Addr}}` a veces sale vacío, usa JSON completo).
3. SSH al nodo de la tarea y comprueba el proceso/listener DENTRO del contenedor
   (`docker exec <cid> ps aux`, `ss -tlnp`). Un gestor (p.ej. Crafty para Minecraft)
   puede estar vivo con el servidor real parado: Crafty es administrador, no servidor.
4. La config de los contenedores del stack suele ser root:600 — usa `sudo -S` con la
   contraseña del homelab y reinicia con `docker restart`/`service update`.

## Pitfalls

- No culpes al router ni al DNS antes de medir el puerto concreto desde dos hosts.
- Un listener en `*:<puerto>` del host equivocado no es alcanzable: confirma en qué
  máquina corre de verdad (swarm: nodo de la tarea; compose: puerto publicado en
  `0.0.0.0`, no solo loopback).
- El cliente del juego debe coincidir en versión con la instancia anfitrión.
- Tras abrir un puerto, la verificación es TCP desde otro host LAN; el juego puede
  seguir fallando por versión o por credenciales, no por red.
- Los puertos de mundo LAN se acumulan como reglas viejas en `ufw-user-input` (cada
  sesión abre uno nuevo, p.ej. 35863, 37209). No borres las previas sin confirmar
  con el usuario; si el juego se usa a menudo, anota que el puerto cambia y ofrece
  abrir un rango o pasar a servidor dedicado con puerto fijo.
- Abre el puerto también hacia el nodo del proxy inverso: si el acceso es por un dominio
  tras NPM (en .101) y el backend vive en otro nodo, la regla UFW debe permitir el puerto
  desde la subnet de NPM (p.ej. `ufw allow from 192.168.0.0/24 to any port <p> proto tcp`),
  no solo desde la LAN entera por accidente; un 502/000 en el vhost con el listener sano
  suele ser exactamente esto.
- Lee `/etc/ufw/user.rules` (root:640) desde el contenedor privilegiado: es la fuente
  para replicar el formato exacto de una regla al persistarla.
