---
name: neuralsplice-stack-ops
description: Use when checking, updating or rebuilding neuralsplice.
version: 1
author: arkantu
license: MIT
metadata:
  hermes:
    tags: [neuralsplice, docker, homelab, khazad-dum]
    related_skills: [ninfer-inference-ops, homelab-system-troubleshooting]
---

# NeuralSplice stack ops

## When to Use

El usuario pregunta si neuralsplice (o su engine ninfer-volta) se ha actualizado, o pide hacer pull + rebuild + reinicio del stack.

Orquestador `neuralsplice` (plano de control Python + nativos Zig) en Khazad-dum, con tres containers: `neuralsplice` (door/up), `neuralsplice-auto` (auto_router en :18096) y `neuralsplice-front` (nginx).

## Comprobar si hay actualización

1. Repo local: `~/workspace/neuralsplice` (origin `joshuaswarren/neuralsplice`). `git fetch` + `git status -sb` dice si va detrás de `origin/main`.
2. Upstream: `curl https://api.github.com/repos/joshuaswarren/neuralsplice/commits?per_page=3` y compara el sha con el HEAD local; releases en `/releases` para versión etiquetada.
3. Engine asociado `ninfer-volta`: el commit desplegado vive en `~/modelos-local/ninfer-volta/state.json` (campo `commit`); compáralo con `https://api.github.com/repos/drcain1/ninfer-volta/commits?per_page=3` (rama `volta`).

## Actualizar (pull + rebuild + reinicio)

1. `git -C ~/workspace/neuralsplice pull --ff-only`.
2. Rebuild DESDE el compose de producción: `cd ~/produccion/ia/ia-services-stack && docker compose build neuralsplice` — el build context es `~/workspace/neuralsplice` y el Dockerfile es `~/produccion/ia/ia-services-stack/neuralsplice/Dockerfile` (variante CPU, python:3.12-slim + Zig 0.17.1). NO usar los Dockerfile de `~/workspace/neuralsplice-docker` (son de prueba y el compose de producción no los referencia).
3. `docker compose up -d neuralsplice neuralsplice-auto neuralsplice-front` (auto y front reutilizan la misma imagen `neuralsplice:local`).
4. Verificar: `docker ps --filter name=neuralsplice`, que el door responde en :18093 (`curl -s http://127.0.0.1:18093/v1/models`), que :18096 hace 200 y que el commit dentro del container es el nuevo: `docker exec neuralsplice git log --oneline -1`.

El build compila Zig + nativos + llama.cpp (~6-7 min); lanzarlo en background con notify.

**Dependencia `rx480-auth-proxy`:** el servicio `neuralsplice` del compose tiene `depends_on: rx480-auth-proxy: condition: service_healthy`. Si el upstream de la RX480 (:8081) está caído, el proxy queda unhealthy y `docker compose up -d` aborta con `dependency failed to start` dejando `neuralsplice-auto` en estado `Created` (el `neuralsplice` principal sí puede quedar recreado). No lo trates como fallo del build: o arreglas el upstream/arrancas el proxy, o completas con `docker compose up -d --no-deps neuralsplice-auto neuralsplice-front`. Ver `rx480-polaris-ops` para la RX480.

## Pitfalls

- No hacer `grep -r` sobre `~/modelos-local` entero: el directorio es enorme y el comando tarda minutos; acotar a subdir o nombre de archivo.
- `sudo -n` falla en Khazad-dum (pide pass interactivo); para inspeccionar rutas root usar docker inspect o leer vía el container.
- Los containers usan `network_mode: host`; el door escucha en 127.0.0.1 del host.
