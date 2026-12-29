---
name: homelab-checkall-script-ops
description: "Usa al editar o ampliar el script check-all.sh."
version: 1.0.0
author: Alberto (arkantu), Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [homelab, check-all, docker, monitoring, bash]
    related_skills: [jupyterlab-swarm-ops, docker-swarm-repair, portainer-ops]
---

# check-all.sh (monitor homelab) — Ops

Script `/produccion/scripts/check-all.sh` (alias `check-all` en ~/.bashrc): verifica conectividad, CPU/mem/disco/temp, docker local, Swarm, registry, Hailo, systemd y journalctl en todos los hosts del homelab. Bucle principal en la función con `for entry in "${HOSTS[@]}"`. Se edita con frecuencia: añadir checks, corregir falsos positivos, ajustar umbrales. Tras cada edición: `bash -n` y ejecutar `--host <nombre> --quiet` para verificar que no se rompió nada y que el contador de checks cuadra.

## Copias del script y credenciales

El script vive en dos sitios que pueden divergir; tras cualquier edición,
sincroniza ambos (o unifícalos) o seguirán derivando:

- **Activa**: `/produccion/scripts/check-all.sh` — ahí apunta el alias
  `check-all` de ~/.bashrc; es la que lleva `--purge/--yes` y `df -hT`.
- **Versionada**: `check-all.sh` en el repo `homelab-produccion`
  (`~/produccion` → GitHub `xukrutdonut/homelab-produccion`). Commitear ahí
  NO dispara deploy del stack (el workflow de CI filtra por
  `security-stack-rpi3b.yml` + `workflow_dispatch`), así que es seguro.

Las credenciales (SSH_PASS/SUDO_PASS) no van en ninguna de las dos copias:
viven en `~/produccion/.check-all-secrets` (chmod 600, gitignored), que el
script sourcea si existe; `.check-all-secrets.example` es la plantilla
commiteada. Al sanear un script antes de commitear: el regex que retira los
literales debe casar también los valores que empiezan por caracteres
especiales (`$`…), no solo `[^"$]` — si no, sobreviven literales y hay que
hacer amend + `push --force-with-lease`; tras el push, re-descarga la copia
remota y verifica con grep que quedan cero literales.

## When to Use
- Añadir, corregir o ampliar un check en check-all.sh.
- Investigar por qué el script reporta un falso positivo (discos snap al 100%, contenedores `NO EXISTE`, etc.).
- Añadir un nuevo modo/flag al script (p.ej. un purge).

## Reglas al añadir o corregir un check

1. **`df` DEBE llevar `-T`** si produces la salida a un pipeline que filtra por tipo de filesystem. `df -h` NO emite la columna de tipo, así que un `grep -vE "squashfs"` nunca casa y los mounts snap (loop sobre squashfs de solo lectura, que SIEMPRE reportan 100% de uso aunque el disco real vaya al 79%) falsean como fallos. Usa `df -hT`.
   - Con `df -hT` además se desplazan las columnas: awk con la versión sin `-T` queda fuera por uno (p.ej. el % pasa de `$5`->`$6` y el mount point de `$6`->`$7`). Ajusta el parseo awk junto al cambio.
2. **La lista `expected_containers` de producción debe reflejar los nombres REALES desplegados**, no un inventario que ya no existe. Contenedores viejos retirados (`open-webui`, `ia-gpu-amd-rx480`, `guacd`/`guacamole`/`guac-postgres`, `medical-translator`, `zotero-rag-app`) y árboles de servicios movidos de host producen cascadas de `NO EXISTE`. Compruébalo con `docker compose ls` + `docker ps -a --format '{{.Names}}'` y alinea la lista.
   - Los nombres reales llevan prefijo de proyecto compose (`ia-services-stack-*`) y sufijo de réplica (`-1`). Resuelve al nombre real con `docker ps -a --filter "name=$cname" --format '{{.Names}}' | head -1` DENTRO del bucle, no fuera. Los init-containers (p.ej. `hermes-agent-init`) salen con estado `Exited 0` normal — no los listes como esperados o reportarán siempre.
3. **No hagas `docker system prune -af --volumes` en hosts swarm como purge por defecto**: borra volúmenes de stacks detenidos, que SON dato. El `-af` sin `--volumes` ya limpia contenedores parados, redes huérfanas e imágenes dangling. Si se llega a limpiar volúmenes, que sea una opción explícita.
4. **Todo behavior destructivo va tras un flag opt-in** (`--purge` + `--yes` para no confirmar en cron), no en la ruta de checkeo normal.

## Verificación tras editar

1. `bash -n /produccion/scripts/check-all.sh` → sintaxis.
2. `/produccion/scripts/check-all.sh --host khazad-dum --quiet` → el número de fallos baja y no aparecen nuevos falsos positivos.
3. El usuario prefiere que los fallos REALES del sistema (Hailo sin /dev, réplicas swarm a 0) sigan reportándose — corrige el script, no añadas excepciones que los oculten.
