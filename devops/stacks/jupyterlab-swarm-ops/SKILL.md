---
name: jupyterlab-swarm-ops
description: "Opera el entorno de practicas del curso, swarm .105:8100."
version: 1.0.0
author: Alberto (arkantu), Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [jupyter, swarm, moodle, neuropediatria, bash]
    related_skills: [docker-swarm-repair]
---

# JupyterLab de prácticas bash (swarm rpi5) — Ops

Entorno de prácticas del curso IA-neuropediatría: un JupyterLab (jupyter/base-notebook arm64) corriendo como servicio docker swarm en el nodo raspberrypi5-2-manager (.105), puerto 8100:8888. Material en volumen bind /mnt/gv1/jupyterlab-practicas:/home/jovyan/work (gluster gv1, compartido .105<->.193). Compose en Khazad ~/workspace/moodle/jupyterlab-swarm.yml y en .105. La clave de acceso a JupyterLab vive como variable de entorno JUPYTER de ese compose. URL: http://192.168.0.105:8100/lab (con token). El Moodle real (Hostinger) enlaza en la sección 3 del curso 27 una página con el acceso y el ZIP descargable público https://moodle.neuropedialab.org/recursos/todo.zip.

## When to Use
- Diagnosticar o re-desplegar el JupyterLab de prácticas del curso cuando no responde o se reinicia.
- Cambiar el puerto, el volumen o el token del entorno.
- Añadir/subir nuevos ejercicios al entorno (residen en gv1, no en el contenedor).
- Re-enlazar la página de Moodle del Módulo 2 tras un cambio de URL.

## Prerequisites
- SSH a .105: alias `wp105` en ~/.ssh/config; sudo passwordless via `sudo -n`.
- Clave de acceso de JupyterLab: variable JUPYTER del compose jupyterlab-swarm.yml.
- Token REST de Moodle en /tmp/moodle_token.txt (moodle.neuropedialab.org). Plugins expuestos: local_ia_moodle_editor_{add_page,delete_module,update_section,...}.

## Procedure

### Desplegar / actualizar el servicio
1. Subir/revisar ejercicios en gv1: se copian a /mnt/gv1/jupyterlab-practicas (sudo -n chown arkantu:docker + chmod 2775 la 1a vez; la raiz /mnt/gv1 es root, arkantu no la escribe).
2. Editar compose en Khazad ~/workspace/moodle/jupyterlab-swarm.yml y en .105.
   - PUERTO: 8100:8888 con `PublishMode: host` OBLIGATORIO (ver Pitfalls).
   - Volume bind /mnt/gv1/jupyterlab-practicas:/home/jovyan/work.
   - Constraint `node.hostname == raspberrypi5-2-manager` (solo ese nodo monta gv1; .193 tiene gv1 pero no se fuerza disponibilidad).
   - restart_policy condition any.
3. Desplegar: `docker stack deploy -c /home/arkantu/jupyterlab-swarm.yml jupyterlab` (en .105).
4. Cambiar puerto/publish: `docker service update jupyterlab_jupyterlab --publish-add published=8100,target=8888,mode=host --publish-rm ...`.
5. Verificar REAL: `curl -o /dev/null -w %{http_code} http://192.168.0.105:8100/lab` -> 200, y `curl .../api/status` devuelve JSON. Comprobar los ficheros: `docker exec <c> ls /home/jovyan/work`.

### Actualizar la página de Moodle tras un cambio de URL
1. add_page SIEMPRE crea página nueva (no edita). Fluor: borrar la vieja con delete_module (cmid) y crear de nuevo. Leer la estructura (core_course_get_contents courseid=27) para el cmid correcto.
2. La pagina vive en seccion 3 (Modulo 2).

## Pitfalls
- **INGRESS MESH ROTO EN ESTE ARM64:** con PublishMode por defecto (ingress) el puerto published NUNCA se materializa (ss -ltn no muestra el bind; curl 000/7), aunque el contenedor sirva bien interno. El subagente instalo ipset y reinicio el daemon; NO fue suficiente. La solucion definitiva es `mode=host` en el publish (bind directo en el nodo). Con modo host el stack services puede seguir mostrando 0/1 y la tarea 'Starting' mientras health:starting, pero el puerto ya responde 200 — verificar por HTTP, no por el contador de replicas.
- Puerto 8098 NO se puede usar: esta ocupado por el servicio moodle-course-studio.
- El health de jupyter/base-notebook tarda ~60-90 s en pasar tras arrancar; el estado '0/1 Starting' puede estar desincronizado con el puerto host ya escuchando.
- **Healthcheck con curl NO funciona en jupyter/base-notebook**: la imagen no trae curl (solo python); un healthcheck `curl -f http://localhost:8888/lab` falla siempre (command not found) → unhealthy → `restart_policy: any` reinicia en loop (~92 s por ciclo, exit 0, no es crash ni OOM). Usar `python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8888/lab?token=<TOKEN>').status==200 else 1)"` con `CMD-SHELL`, y reflejar el mismo cambio en el yml (comillas YAML escapadas `\"`, validar con `python3 -c "import yaml; yaml.safe_load(...)"`). Verificar estabilidad esperando >2 ciclos (~3 min) antes de dar el fix por bueno.
- Raiz /mnt/gv1 no es escribible por arkantu: requiere sudo una primera vez para crear el dir del volumen y ceder 2775.
- **DELEGACION QUE SE TRUNCA:** un subagente que golpea `max_iterations` devuelve `status=completed` con prefijo TRUNCATED y deja sin hacer la ultima verificacion (en este despliegue, el mesh quedó sin confirmar). NUNCA das por bueno un despliegue por el resumen del subagente — verifica tu mismo el artefacto (HTTP 200, ficheros, contenedor) antes de reportar exito al usuario.
