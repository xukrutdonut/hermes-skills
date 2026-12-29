# IA GPU Stack Rename — Session Transcript

## Context

User had two separate Docker Compose stacks in `/home/arkantu/produccion/`:
- `ia-services-stack/` — multi-service stack with MCP servers, Open WebUI, and Intel OpenVINO GPU backend
- `lms-amd-rx480/` — standalone stack with AMD RX480 Vulkan backend (LM Studio)

The Intel service was named `intel-gemma4-optimum` (directory, service, container, image).
The AMD service was named `lms-amd-rx480` (directory, service, container, image).

User asked to:
1. Rename `intel-gemma4-optimum` to `ia-gpu-intel-openvino`
2. Integrate `lms-amd-rx480` into `ia-services-stack` as `ia-gpu-amd-rx480`

## What was done

### Reference mapping (30 matches found)

search_files with pattern `intel-gemma4-optimum|lms-amd-rx480|lms-amd-rx480-net` found references in:
`docker-compose.yml` (12), `intel-gemma4-optimum/entrypoint.sh` (4), `mcp-servers/nano-fs-tools-mcp/app.py` (2), `benchmark/benchmark_dual_gpu.py` (1), `benchmark/bench_openvino.py` (1), `README.md` (5), `ia-gpu-amd-rx480/run_benchmark.py` (1), `ia-gpu-amd-rx480/docker-compose.yml` (1).

### Directory operations

```bash
mv intel-gemma4-optimum ia-gpu-intel-openvino
cp -a /home/arkantu/produccion/lms-amd-rx480 ia-gpu-amd-rx480
rm ia-gpu-amd-rx480/docker-compose.yml
```

`cp -a` failed on `logs/devcoredump_*.txt` (root-owned) — not needed; gitignored `logs/`, `*.log`, `devcoredump*`.

### Compose rewrite

Removed external network `lms-amd-rx480-net`; all services on `ia-routing-stack`; `intel-gemma4-optimum` → `ia-gpu-intel-openvino`; added `ia-gpu-amd-rx480`; updated cross-service URLs to new names.

### Volume pitfall (CRITICAL)

Initial compose had `lms_amd_profile: null` (stack-managed) → Docker created empty `ia-services-stack_lms_amd_profile`; container failed "lms no encontrado tras 60s". Diagnosis: `docker volume inspect lms_amd_profile` (has bin/credentials/hub/models/) vs the new empty one. Fix:

```yaml
volumes:
  lms_amd_profile:
    external: true
    name: lms_amd_profile
```

Then `docker compose up -d ia-gpu-amd-rx480 --force-recreate`. Healthy after ~30 s (Vulkan init + LM Studio startup + model indexing + LMLink).

### Deployment sequence

1. `docker compose build ia-gpu-intel-openvino ia-gpu-amd-rx480`
2. `docker stop lms-amd-rx480 && docker rm lms-amd-rx480`
3. `docker stop intel-gemma4-optimum && docker rm intel-gemma4-optimum`
4. `docker compose up -d` → AMD failed (empty volume) → fixed extern → force-recreate
5. Verified: Intel admin :8006/admin 200; AMD API :1235/v1/models returns list

### Git

16 files changed; git detected all 6 Intel files as renames (R, 82-100%). Commits `e5f58d7` (refactor) + `1492105` (volume fix). Pushed to github.com/xukrutdonut/ia-services-gpu-stack.

## Lessons

1. Always inspect existing Docker volumes before integrating a standalone stack.
2. Standalone volumes must be marked `external: true` with original `name:` or Docker creates empty namespaced volumes.
3. `docker compose up -d` does NOT remove old containers — `docker stop` + `docker rm` explicitly.
4. GPU services (Vulkan/Level-Zero) take 30-60 s to init; health "starting" during that — wait.
5. DRM node names are unstable across kernel upgrades; map both nodes and select by PCI id / env. `docker run --device` rejects a `by-path` symlink source.
6. `cp -a` fails on root-owned files but succeeds on everything else.
