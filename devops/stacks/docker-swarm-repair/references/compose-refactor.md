# Docker Compose Refactor

Use when renaming Docker Compose services/containers/directories, integrating a standalone compose into an existing stack, or restructuring a multi-service compose file. Covers the full path from "rename this service" to "containers running with new names and all references updated."

## When to use

- User says "renombrar X a Y" / "rename this container/service"
- User says "incorporar/fusionar este stack en el stack principal"
- A standalone `docker-compose.yml` needs to become a service inside another stack
- Service names, container names, or directory names need to change in a live stack

## Steps

### 1. Map all references before touching anything

Before renaming, find every reference to the old name across the entire codebase (use `search_files` target=content, pattern: old-service-name|old-container-name|old-network-name). Reference locations: `docker-compose.yml` (service, `container_name`, `build.context`, `image`, `volumes`, `environment` URLs, `networks`, comments), `entrypoint.sh` ([old-name] log prefixes), benchmark/test scripts, MCP server configs (env vars `http://old-name:port`), `README.md`, other services' `environment`, the standalone stack's own compose.

### 2. Rename directories

```bash
cd /path/to/stack
mv old-service-dir new-service-dir   # git detects the rename if content stays similar
```

### 3. Copy standalone stacks into the target stack

```bash
cp -a /path/to/standalone-stack /path/to/target-stack/new-service-dir
rm new-service-dir/docker-compose.yml   # main stack compose is the single source of truth
```

`cp -a` preserves permissions/symlinks but fails on root-owned files (devcoredump*, logs) — those aren't needed in the repo; gitignore `logs/`, `*.log`, `devcoredump*`.

### 4. Rewrite the main docker-compose.yml

- **Networks**: replace external networks with internal ones; remove the standalone bridge; all services share the stack's main network.
- **Volumes**: the critical step — see Pitfalls (external volume trap).
- **Service**: merge the standalone service; update service/key name, `container_name`, `image`, `build.context -> ./new-service-dir`, all volume mount paths, network references.
- **Cross-service refs**: update every `http://old-name:port` in other services' `environment`.

### 5. Update all other files (from the map in step 1)

Entrypoint log prefixes, benchmark `docker stats` names, MCP `app.py` URL comments/defaults, README tables/architecture.

### 6. Validate compose syntax

```bash
docker compose config --quiet && echo VALID || echo ERROR
```

### 7. Build new images

```bash
docker compose build <new-service>…    # old images stay orphaned; prune later
```

### 8. Stop old containers, deploy new ones

```bash
docker stop old-container && docker rm old-container     # explicit — `up -d` won't remove them
cd /path/to/standalone-stack && docker compose down      # only if it had its own compose
cd /path/to/target-stack && docker compose up -d
```

`up -d` recreates only changed containers. It trips the foreground "long-lived process" guard on the terminal tool: run with `background=true`, wait, verify from a separate call.

### 9. Verify

```bash
docker ps --format "table {{.Names}}\t{{.Image}}\t{{.Ports}}\t{{.Status}}" | grep <new-name>
curl -s -m 60 -w "\nHTTP %{http_code} in %{time_total}s\n" -X POST http://localhost:<port>/endpoint \
  -H 'Content-Type: application/json' -d '{"realistic":"payload"}'
docker logs <new-container> --tail 20
```

A `200` proves only that the route exists — a service that swallows a downstream error still returns 200 with an empty body. Assert on a value inside the body; keep status as secondary. Some services (GPU/Vulkan) take 30-60 s to become healthy: wait, then re-check.

### 10. Commit and push

```bash
git add -A
git status --short      # renames should show as R, not D+A
git commit -m "refactor: rename X -> Y + integrate Z into stack"
git push
```

## Pitfalls

- **CRITICAL — external volumes become empty**: integrating a standalone stack that used an external volume (e.g. `lms_amd_profile`) WITHOUT marking `external: true` makes Docker create a NEW empty volume under the stack's namespace; the container fails because its data lives in the old volume. Fix: `volumes: <name>: {external: true, name: <name>}`. Inspect first: `docker volume inspect <name>` + `sudo ls -la /var/lib/docker/volumes/<name>/_data/`.
- **Standalone compose left behind**: two compose files for the same service → confusion. Remove it after integrating.
- **External network refs**: services that referenced the old external network must move to the stack's internal one or `up` fails with "network not found".
- **Container name collisions**: old containers must be stopped+removed explicitly, else they keep running with old names and hold ports.
- **`docker restart` keeps the old env**: `environment`/`image`/volume changes in compose have no effect on a restarted container (config frozen at creation). Use `docker compose up --detach --force-recreate` from the compose dir.
- **Cross-service env vars with old names**: `LMS_API_URL=http://old-name:1235` must be updated — containers reach each other by the compose service key.
- **DRM node names are not stable** across kernel upgrades (card/renderD shift): map both DRM nodes into the container and pick by PCI id / env (`MESA_VK_DEVICE_SELECT`, `ZE_AFFINITY_MASK`), or scan `/sys/class/drm/card*/device/vendor` in the entrypoint. `docker run --device` rejects a `by-path` symlink source.

## User preferences (homelab context)

- Auto-push when work is done; don't ask before pushing. Homelab prod stacks at `/home/arkantu/produccion/`. GitHub: `xukrutdonut` (via `gh auth`). Stack repos follow `ia-services-*`.
