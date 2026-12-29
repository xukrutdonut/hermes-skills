---
name: homer-dashboard-ops
description: "Use when updating the homer dashboards or their links."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [homer, dashboard, swarm, homelab]
    category: devops
    requires_toolsets: [terminal]
---

# Homer dashboards (homer-casa / homer-lab)

Dos dashboards Homer en el swarm servidordomestico:

- **homer-casa**: servicio swarm `homer-casa_homer-casa` en .105, puerto 8082.
  Config fuente `~/produccion/homer-casa-stack/config.yml` en .105; el contenedor lee
  `/www/assets/config.yml` montado desde Gluster `/mnt/gv1/swarm-storage/homer-casa`.
  Hay que escribir BOTH (fuente + assets) y arrancar de nuevo el servicio.
- **homer-lab**: stack `homer-lab-stack.yml` en .193 (fuente) y .105 (despliegue),
  puerto 8083. Assets en Gluster `/mnt/gv1/swarm-storage/homer-lab` (volumen bind
  `type: none, o: bind`). El NFS de .193 está DESHABILITADO (migrado a Gluster en
  sep-2026): cualquier yml que aún apunte a `addr=192.168.0.193 … nfsvers=4` falla con
  "permission denied" al montar el volumen.

## Procedimiento de actualización de enlaces

1. **Inventario vivo**: lista los proxy hosts de NPM (.101,
   `/opt/npm_local/data/database.sqlite`, tabla `proxy_host`, columnas
   `domain_names,forward_host,forward_port`) y los servicios swarm de cada nodo.
2. **Sondea cada enlace** con `curl -sk -o /dev/null -w "%{http_code}" -m 8 -L <url>`.
   Interpreta: `000` = backend caído o puerto sin publicar; `200` tras redirect puede
   ser la página de login de Authelia (no significa backend vivo) — contrasta con el
   probe directo al backend LAN (`http://<forward_host>:<forward_port>/`).
3. **Reescribe el config.yml** conservando title/theme/colors/links y la estructura de
   secciones; fuera los enlaces muertos, dentro los vivos (los que no tienen dominio
   propio apuntan directo a `http://<ip>:<puerto>` LAN).
4. **Despliega**: homer-casa → scp a las dos rutas en .105 +
   `docker service update --force homer-casa_homer-casa`. homer-lab → scp a la fuente
   .193 y a los assets Gluster + `docker stack deploy -c homer-lab-stack.yml homer-lab`
   desde un manager (.105).
5. **Verifica** pidiendo el config servido: `curl -s http://192.168.0.105:808<2|3>/assets/config.yml`
   (la raíz `/` devuelve el HTML de la SPA, no el config) y comprueba title + nº de `url:`.

## Pitfalls

- **Volumen con nombre reutilizado**: si cambias el volumen de un stack (p.ej. de NFS a
  bind) y redepliegas con el MISMO nombre, los nodos reutilizan el volumen viejo con sus
  driver_opts antiguas y el servicio queda Rejected con el mount viejo. Renombra el
  volumen (`-v2`) o bórralo en cada nodo (`docker volume rm <stack>_<vol>`) antes de
  redeplegar.
- **El contenedor homer lee `/www/assets/config.yml`**: editar solo la fuente en
  `~/produccion/...` no cambia nada hasta copiar a los assets y reiniciar/forzar el
  servicio.
- **homer-lab no corre por defecto en ningún nodo**: el stack existe en .193 pero hay
  que desplegarlo a mano en un manager; comprueba `docker service ls | grep homer` antes
  de asumir que está caído.
- **Backends que mueren en silencio**: los puertos de .105 (7001, 8042, 8044, 8083-8116,
  8281, 3006…) han estado caídos durante periodos largos; nunca des por vivo un enlace
  homer sin el probe directo del paso 2.
- **DNS**: los subdominios de neuropedialab.org y serviciosylaboratoriodomestico.site
  resuelven a la IP pública 84.121.152.223 (túnel Hostinger → NPM .101); desde LAN el
  tráfico sale y vuelve. Para probar el path LAN directo usa
  `curl --resolve <dominio>:443:192.168.0.101`.
