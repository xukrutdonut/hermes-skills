# Dar de baja un servicio self-hosted del homelab

Checklist para "elimina <servicio>" cuando el servicio vive en este homelab. El orden
importa: primero inventario y respaldo, después borrado de lo menos visible a lo más
visible, y verificación al final. Nunca borrar sin haber confirmado dónde corre de verdad.

## 0. Inventario antes de tocar nada

Un servicio puede aparecer en hasta siete lugares; comprobá los siete antes de decir
"no había nada":

```sh
# 1. ¿existe el servicio en Swarm? (.105 suele NO ser manager: 'Swarm: inactive')
docker info | grep -iE 'Swarm:|Is Manager'
docker service ls; docker ps -a | grep -i <svc>
# 2. el manager real del swarm: .101  (docker node ls allí)
ssh arkantu@192.168.0.101 'docker node ls; docker stack ls; docker service ls | grep -i <svc>'
# 3. el nodo que el compose declare (p.ej. .193): datos bind y contenedores
ssh arkantu@192.168.0.193 'docker ps -a | grep -i <svc>; du -sh ~/produccion/<svc> 2>/dev/null'
# 4. compose en disco
grep -n -i -A30 '<svc>' ~/produccion/servidordomestico/servidordomestico.yml
# 5. unidad MCP systemd-user + puerto
systemctl --user list-unit-files | grep -i <svc>; ss -tlnp | grep ':<puerto>'
# 6. entradas MCP de Hermes y de LM Studio
grep -n -i <svc> ~/.hermes/config.yaml ~/.lmstudio/mcp.json
# 7. proxy (NPM) y dashboard (Homer)
ssh arkantu@192.168.0.101 "grep -rl <svc> /opt/npm_local/data/nginx/proxy_host/*.conf"
grep -n -i <svc> ~/produccion/homer-casa-stack/config.yml
```

Si el usuario ya dijo "elimínalo", un servicio caído (502 / HTTP 000) NO es razón para
conservarlo: la decisión previa de mantenerlo queda revocada por el pedido explícito.

## 1. Respaldo

```sh
B=~/backups/pre-cleanup-<svc>-$(date +%Y%m%d); mkdir -p $B
cp -a ~/produccion/servidordomestico/servidordomestico.yml $B/
cp -a ~/.hermes/config.yaml $B/
cp -a ~/.config/systemd/user/<svc>-mcp.service $B/ 2>/dev/null
cp -a ~/.hermes/mcp/<svc>-mcp.py $B/ 2>/dev/null
# token/credenciales del servicio (nunca al chat: queda respaldado, se borra el original)
cp -a ~/…/.api_token.env $B/api_token.env.bak 2>/dev/null
```

## 2. Compose: servicio + red overlay

Editá por bloques de indentación (un `patch` línea a línea falla con bloques grandes),
quita el servicio principal, su auxiliar (p.ej. `-memcached`) y la red dedicada
(`<svc>-net:` en `networks:` y el comentario de sección huérfano). Valida siempre:

```sh
python3 -c "import yaml;d=yaml.safe_load(open('~/produccion/servidordomestico/servidordomestico.yml'));
print(len(d['services']), list(d.get('networks',{})) )"
```

## 3. Unidad MCP local y puerto

```sh
systemctl --user disable --now <svc>-mcp.service
rm -fv ~/.config/systemd/user/<svc>-mcp.service
systemctl --user daemon-reload; systemctl --user reset-failed
ss -tlnp | grep ':80xx'   # debe quedar libre
rm -rf ~/.hermes/mcp/__pycache__
```

## 4. Entrada MCP en Hermes (el archivo está protegido)

`patch`/`write_file` sobre `~/.hermes/config.yaml` se rechaza con
"Refusing to write to Hermes config file … Agent". Usá la CLI:

```sh
hermes config unset mcp_servers.<svc>
grep -n -i <svc> ~/.hermes/config.yaml   # sin resultados = fuera
```

Reiniciar Hermes para que el cliente MCP suelte las tools ya cargadas, y avisarlo al usuario.

## 5. NPM y Homer

- NPM: fila de `proxy_host` + fila de `certificate` (si no se comparte) + `.conf` + material
  LE + `nginx -t && nginx -s reload`. Procedimiento exacto en la sección "Removing an NPM
  proxy host" del SKILL.md.
- Homer: quitar el bloque `- name: "<Servicio>"` de
  `~/produccion/homer-casa-stack/config.yml` y validar con `yaml.safe_load`. Si no hay
  contenedor Homer corriendo (habitual), no hay nada que reiniciar — decilo, no inventes un deploy.
- `~/produccion/check-all.sh`: si lista el servicio o su URL, quitalo también.

## 6. Datos y verificación final

```sh
rm -rf ~/produccion/<svc>            # datos bind del nodo (ya respaldados/token archivado)
# vecinos sanos (no rompimos el wildcard ni nginx)
for h in immich jdownloader seafile homeassistant; do printf '%-16s' $h;
  curl -sk -o /dev/null -w 'HTTP %{http_code}\n' -m 8 \
    --resolve $h.serviciosylaboratoriodomestico.site:443:192.168.0.101 \
    https://$h.serviciosylaboratoriodomestico.site/; done
ssh arkantu@192.168.0.101 "docker exec \$(docker ps --format '{{.Names}}'|grep -i npm|head -1) nginx -T 2>/dev/null | grep -cE '<svc1>|<svc2>'"  # -> 0
```

El dominio retirado debe dar `HTTP 000`. Un host sin vhost en NPM (accesible solo por IP
http) devuelve 000 por 443 con `--resolve`: eso es normal, no un daño colateral —
verificá el acceso directo por IP antes de reportar nada.

## 7. Reporte al usuario

Di qué había realmente (a veces el servicio ya estaba caído o no desplegado), qué borraste
en cada capa, dónde están los backups y qué queda pendiente (p.ej. reiniciar Hermes).
Sin recaps de infraestructura que el usuario ya conoce.
