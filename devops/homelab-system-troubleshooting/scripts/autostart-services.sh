#!/bin/bash
# autostart-services.sh — Levanta los stacks de docker compose al arrancar el host
# Llamado por docker-autostart.service (systemd)
#
# Cada stack se levanta con docker compose up -d en secuencia.
# Los stacks que ya están corriendo se detectan y se saltan.
# Si un stack falla, se loguea el error pero se continúa con el siguiente.

set -uo pipefail

# ─── Configuración ───────────────────────────────────────────────────────────

LOG_PREFIX="[autostart-services]"
STACKS_DIR="/home/arkantu/produccion"

# Lista de stacks a levantar (nombre_dir relativo a STACKS_DIR)
# Orden: primero los críticos, luego los pesados
STACKS=(
    "ia-services-stack/docker-compose.yml"
    "genomic-stack/reev/docker-compose.yml"
    "neuropeds-lab-stack/medical-translator/docker-compose.yml"
    "zotero-rag-local/docker-compose.yml"
    "immich-stack/docker-compose.yml"
    "homeassistant/docker-compose.yml"
)

# ─── Funciones ───────────────────────────────────────────────────────────────

log() {
    echo "$LOG_PREFIX $*" | tee -a /tmp/autostart-services.log
}

wait_for_docker() {
    local retries=30
    while [ $retries -gt 0 ]; do
        if docker info >/dev/null 2>&1; then
            log "Docker daemon listo."
            return 0
        fi
        sleep 2
        retries=$((retries - 1))
    done
    log "ERROR: Docker daemon no disponible después de 60s."
    return 1
}

stack_is_running() {
    local compose_file="$1"
    local project_name
    project_name=$(basename "$(dirname "$compose_file")")
    docker compose -f "$compose_file" ps --status running 2>/dev/null | grep -q 'Up'
}

start_stack() {
    local compose_file="$1"
    local stack_path="$STACKS_DIR/$compose_file"
    local stack_name
    stack_name=$(basename "$(dirname "$compose_file")")

    if [ ! -f "$stack_path" ]; then
        log "WARN: No existe $stack_path, saltando."
        return 0
    fi

    if stack_is_running "$stack_path"; then
        log "OK: $stack_name ya está corriendo."
        return 0
    fi

    log "Levantando stack: $stack_name ($stack_path)"
    if docker compose -f "$stack_path" up -d 2>&1; then
        log "OK: $stack_name levantado."
    else
        log "ERROR: Fallo al levantar $stack_name."
        return 1
    fi
}

# ─── Main ────────────────────────────────────────────────────────────────────

log "Iniciando autostart de stacks Docker..."

if ! wait_for_docker; then
    exit 1
fi

FAILED=0
for stack in "${STACKS[@]}"; do
    start_stack "$stack" || FAILED=$((FAILED + 1))
done

if [ $FAILED -gt 0 ]; then
    log "Completado con $FAILED errores."
    exit 1
fi

log "Todos los stacks levantados correctamente."
exit 0