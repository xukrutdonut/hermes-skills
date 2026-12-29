---
name: portainer-ops
description: "Use when operar Portainer del homelab swarm."
---

# Portainer ops (homelab swarm)

## Arquitectura conocida (verificar con `docker service ls` en .101)
- **Servidor UI/API**: servicio swarm en el líder (.101) → UI/API en `http://192.168.0.101:9000` (HTTP) y `:8000` (edge). Puerto 9443 HTTPS **no** responde — usar 9000.
- **Agentes**: `portainer-agent` por nodo en `:9001`. Puede haber un `portainer-agent` independiente/standalone local con `AGENT_SECRET` —
  **ese secreto NO sirve para autenticar la UI/API** (es solo para que el agente hable con el servidor).
- Instancia actual: Portainer CE en `.101` (confirmada 2.45.2 via `GET /api/status`).

## Cómo da acceso Hermes a los contenedores
No hay conector MCP de Portainer en el catálogo. Vías reales:
1. **REST API + token** (preferida): cabecera **`X-API-Key: <token>`** (NUNCA `Authorization: Bearer` — ese header devuelve `Invalid JWT token`; los API keys de Portainer NO van como Bearer). `GET /api/status` es público; el resto devuelve `Unauthorized` sin token.
2. **SSH al nodo swarm** (`docker service ls`, `docker ps`), para lectura/inspección sin token.

## Token guardado
El token API de Portainer vive en el archivo local protegido `~/.config/portainer/api_token` (chmod 600). Leerlo así para cada llamada:
```
TOKEN=$(cat ~/.config/portainer/api_token)
curl -s -H "X-API-Key: $TOKEN" http://192.168.0.101:9000/api/endpoints
```
URL base API: `http://192.168.0.101:9000/api` (NO 9443, no responde).

## Endpoints (entornos) verificados
- Id 4 → `Khazad-dum` (agent, tcp://192.168.0.100:9001)
- Id 6 → `Swarm-rpi5` (agent, tcp://192.168.0.105:9001)
- Id 7 → `Swarm-rpi3b` (agent, tcp://192.168.0.101:9001)

LLamadas útiles sobre un entorno (reemplazar `{id}`):
- Listar contenedores: `GET /api/endpoints/{id}/docker/containers/json?all=1`
- Listar stacks: `GET /api/stacks`
- Servicios swarm: `GET /api/endpoints/{id}/docker/services`

## Diagnóstico: nodo swarm marcado `down` pero responde a ping/SSH (PITFALL)
Síntoma: un nodo aparece down/Unreachable en `docker node ls`, sus contenedores del security-stack se quedan sin reubicar, pero el host responde a ping y SSH.
- Revisar el montaje de la raíz: `mount | grep " / "`. Si dice `ro`, el daemon Docker no puede escribir en `/var/lib/docker` y quedará en `failed`.
- Causa frecuente en DietPi/RPi: apagado sucio deja la "unprocessed orphan inode list" de ext4, y el flag **`fastboot`** en `/boot/firmware/cmdline.txt` DESACTIVA el fsck de arranque en cada boot → los orphans nunca se limpian y la raíz vuelve a montar `ro` siempre.
- Fix: quitar `fastboot` de `/boot/firmware/cmdline.txt` (hacer backup antes), reiniciar; al arrancar `fsck.repair=yes` (ya está en el cmdline) limpia los orphans y la raíz monta `rw`. Confirmar con `mount | grep " / "` y que el daemon arranque.
- OJO: los nodos rpi3b .102/.104 no tienen dbus (systemctl falla por bus); usar `sudo reboot` directo (la conexión se corta igual). El swarm necesita quórum de managers (≥2 de 3): si reinicias un manager, puede perder el líder temporalmente hasta que vuelva.

## Limpiar imágenes no usadas en un swarm (PITFALLS)
**Ruta correcta**: `GET /api/endpoints/{id}/docker/images/json` (imprescindible el `/json`; sin él el agente devuelve `{"message":"page not found"}`).

**Filtro de "no usada"**: en swarm hay que comparar contra contenedores (incl. `exited`) **Y** contra el `TaskTemplate.ContainerSpec.Image` de CADA servicio — no solo contra contenedores vivos. Un servicio a 0 réplicas, o un nodo `down`, sigue necesitando su imagen en disco; borrarla rompe el redeploy.

**`DELETE /docker/images/{id}?force=false` solo hace UNTAG**: quita la referencia de las imágenes tagged pero deja las capas huérfanas (dangling) en pie. No confundir tener el tag borrado con haber liberado espacio — hay que recargar la lista de imágenes para confirmar el efecto real.

**En swarm, el prune por API NO libera nada** si los dangles viven en workers: `POST /docker/images/prune` actúa solo sobre el daemon al que apunta el agente (el manager), y responde `{"SpaceReclaimed":0}` aunque haya dangles en otros nodos. Vía correcta: por SSH a CADA nodo (`docker image prune -f`, y `-af` para forzar liberar capas compartidas). Verificar con `docker system df` (columna reclaimable) o `docker images -q --filter dangling=true`.

**`docker images -q --filter dangling=true` puede seguir listando entradas tras `-af` con 0 B reclamable** — son residuos no reclamables, no espacio perdido; juzgar el resultado por el reclaimable de `docker system df`, no por el conteo de dangling.

**`update-all.sh` (~/produccion) NO toca Docker**: es 100% apt (update/upgrade, `--clean` = autoremove+clean del SO). La limpieza Docker real está dispersa en scripts por app bajo `~/produccion/neuropeds-lab-stack/` (p.ej. `docker system prune -f` en `normapp/manage.sh` y `devel-tracking/docker-manager.sh`).

## Generar un API token (PITFALL CLAVE)
La opción de generación de tokens está en la configuración **de la cuenta de usuario**, NO en el Settings del servidor.
- Correcto: menú del usuario en la **barra lateral abajo** (avatar + nombre) → Settings → sección **API tokens** → Generate access token.
- Incorrecto / trampa: `#!/settings` (Application settings del servidor) — ahí NO está; no guiar al usuario ahí.
- Ruta admin alternativa si el layout difiere: Settings → Users → clic en el usuario → pestaña API tokens.
- El token se muestra UNA sola vez; pedir guardarlo (vault/gestor de claves), nunca en el chat como si fuera contraseña.
- Para navegar a la UI usa el navegador local del usuario (browser local / preview), no el cloud — el login está en su sesión y no pedir la password admin por chat.

## Flujo para montar el acceso
1. Pedir al usuario el token (o que lo genere siguiendo la ruta de arriba).
2. Probar end-to-end con una llamada real, p.ej. listar endpoints/contenedores: `GET /api/endpoints` y `GET /api/containers?all=1` con el Bearer.
3. Guardar el token en el vault/gestor de claves del usuario, no en texto plano.
4. Opcional: crear skill/reference de llamadas útiles una vez verificado (no antes).

No capturar el token, la password admin ni credenciales del servidor como contenido persistente del skill.

## Endurecer Portainer: sin TLS nativo en el build desplegado (PITFALL)

El build CE del swarm rechazó `--tls` / `--tlscert` / `--tlskey` en el `command` del
servicio (tasks en fallo con "unknown long flag"; hubo que restaurar el command anterior).
No insistas con flags de TLS nativo: las vías soportadas de protección son (1) vhost
Delante de NPM + Authelia (include del snippet — ver skill `homelab-reverse-proxy-dns`)
o (2) acceso solo por túnel SSH al nodo. Si Portainer se actualiza, vuelve a comprobar
si el build acepta los flags antes de suponer.

Estado actual (verificado): vía (1) activa — vhost NPM `portainer.serviciosylaboratoriodomestico.site`
→ `http://192.168.0.101:9000`, cert LE `npm-137`, Authelia `two_factor` (regla *Admin panels*,
delante del wildcard `one_factor`). El `:9000` directo en la LAN sigue abierto (residual
aceptado por el usuario). Verificación tras cualquier cambio: `/`, `/api/status` y
`POST /api/tokens` → 302 a `auth...?rd=...`; cert válido sin `-k` (`ssl_verify_result=0`);
upstream 200 desde el propio contenedor NPM.

Estado actual (verificado): vía (1) activa — vhost NPM `portainer.serviciosylaboratoriodomestico.site`
→ `http://192.168.0.101:9000`, cert LE `npm-137`, Authelia `two_factor` (regla *Admin panels*,
delante del wildcard `one_factor`). El `:9000` directo en la LAN sigue abierto (residual
aceptado por el usuario). Verificación tras cualquier cambio: `/`, `/api/status` y
`POST /api/tokens` → 302 a `auth...?rd=...`; cert válido sin `-k` (`ssl_verify_result=0`);
upstream 200 desde el propio contenedor NPM.

Regla general tras CUALQUIER `docker service update` que cambie `command`/args: verifica
`docker service ps <svc>` (tasks Running, sin Failed) y la respuesta HTTP real al puerto
publicado (`curl -s -o /dev/null -w '%{http_code}\n' http://<node>:<puerto>/`) antes de
dar el cambio por bueno; si las tasks fallan, rollback inmediato al command/args anteriores.
