# Portainer agent: association, AGENT_SECRET y exposición del 9001

## Síntoma típico
Un entorno aparece "down" en Portainer mientras los demás van bien. En los logs del agente:
`403 Missing request signature headers` o `Invalid request signature`.

Causa: el agente valida ECDSA en TODAS las peticiones. Sin `AGENT_SECRET`, el agente se
asocia a la primera clave pública que ve y a partir de ahí rechaza cualquier otra. Tras un
reset/restore de `portainer.db` la clave del servidor cambia y el agente sigue con la vieja.

Arreglo rápido (sin secreto): `docker service update --force portainer-agent` en el swarm
(las tareas nuevas arrancan sin clave cacheada) y `docker restart portainer-agent` en hosts
sin swarm. El primer request firmado de Portainer reasocia.

## Arreglo definitivo: AGENT_SECRET compartido
1. `openssl rand -hex 32` -> guardar en `~/.secrets/portainer_agent_secret` (chmod 600).
2. Servidor Portainer: `AGENT_SECRET` como variable de entorno (soportado; en
   `api/cmd/portainer/main.go` lee `os.Getenv("AGENT_SECRET")` para el ECDSA service y para
   `settings.AgentSecret`). `docker service update --env-add AGENT_SECRET=$S ...` y ademas
   ponerlo en el compose para que sobreviva a un redeploy.
3. Todos los agentes con el MISMO valor: `docker service update --env-add AGENT_SECRET=$S <svc>`
   o recrear el contenedor con `-e AGENT_SECRET=$S`.
4. Verificar: `GET /api/endpoints` (Status debe ser 1) y `GET /api/endpoints/<id>/docker/info`
   para cada entorno. Con secreto puesto no hace falta reasociar nada.

## Pitfalls comprobados
- La imagen `portainer/agent` no tiene shell: `docker exec ... sh` falla ("executable file not
  found"). Diagnostico con `nsenter -t <pid> -n` o un sidecar busybox en la misma red.
- Recrear un agente en host sin swarm: hay que **parar** el contenedor viejo antes del
  `docker run`, o falla con `Bind for 0.0.0.0:9001 failed: port is already allocated`.
  Secuencia: `docker rename old`, `docker stop old`, `docker rm -f` del fallido, `docker run`.
- Ojo con `S=$(cat f) ssh host "... $S ..."`: la asignación como prefijo de comando no expande
  la variable dentro de la cadena; exportar antes o pasar el secreto como argumento a `bash -s`.
- En nodos donde el usuario no tiene DBUS, `systemctl` falla con "Failed to connect to system
  scope bus"; usar `sudo -n systemctl ...` para comprobar estado.
- Endpoint URL `tcp://<ip-lan>:9001` viaja por el puerto publicado, asi que el puerto debe
  seguir publicado; en el swarm que aloja Portainer se puede usar `tasks.portainer-agent:9001`
  por overlay y prescindir del publish.

## Cerrar el 9001 a Internet (publicar sin exponer)
El puerto publicado en Swarm/bridge es accesible desde WAN si el router lo reenvía o hay DMZ.
Comprobar desde fuera (VPS Hostinger): `curl -sk -m 8 https://<ip-publica>:9001/` -> 403 = expuesto.
Mitigación por host (Swarm ingress y bridge pasan por FORWARD):

```bash
/usr/local/sbin/portainer-agent-fw.sh   # cadena PORTAINER_AGENT + jump en FORWARD
# PORTAINER_AGENT: ACCEPT 192.168.0.0/16, 10.0.0.0/8, 172.16.0.0/12 ; DROP resto
```

Instalar como `portainer-agent-fw.service` (Type=oneshot, After=docker.service,
RemainAfterExit=yes, WantedBy=multi-user.target) porque DietPi/Debian no trae
netfilter-persistent. Aplicar en TODOS los nodos del swarm: cualquier nodo puede recibir
ngress del puerto publicado. Incluir 172.16.0.0/12 es obligatorio: el propio contenedor de
Portainer conecta al 9001 desde docker_gwbridge y se auto-bloquearía.

Verificacion final: desde fuera `curl` -> 000/timeout, y `GET /api/endpoints/<id>/docker/info`
sigue OK con Status=1.
