# Docker deployment

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


### Dockerfile essentials

The current container uses `python:3.11-slim` as base (NOT `openvino/ubuntu24.10_runtime`).
Intel Compute Runtime is installed from Intel's apt repo (noble):
  - intel-level-zero-gpu, intel-opencl-icd, libze1, libigc1, libigdgmm12

```dockerfile
FROM python:3.11-slim
# Add Intel apt repo and install compute runtime
RUN apt-get update && apt-get install -y gnupg && \
    wget -qO - https://repositories.intel.com/graphics/intel-graphics.key | gpg --dearmor -o /usr/share/keyrings/intel-graphics.gpg && \
    echo "deb [signed-by=/usr/share/keyrings/intel-graphics.gpg] https://repositories.intel.com/graphics/ubuntu noble arc" > /etc/apt/sources.list.d/intel-graphics.list && \
    apt-get update && apt-get install -y intel-level-zero-gpu intel-opencl-icd libze1 libigc1 libigdgmm12
RUN pip install openvino-genai==2026.3.0.0 optimum-intel==1.27.0 nncf==3.3.0 fastapi uvicorn
# Mount server.py and models as volumes
```

### Pitfall: containers created with numeric DRM nodes keep crashing (exit 139 / `no supported devices found`)

On dual-GPU hosts `cardN`/`renderDNNN` numbers SWAP between boots. A container created once with `/dev/dri/card1` + `/dev/dri/renderD128` keeps those device nodes forever (docker does not re-evaluate devices on restart), so after a swap it gets handed the WRONG GPU (e.g. an AMD RX 480 instead of the Intel iGPU) and the OpenVINO GPU plugin exits 139 in a restart loop, logging `no supported devices found`. Fixing the compose file is NOT enough: check the container's `Created` timestamp with `docker inspect <c> --format '{{.Created}}'` and recreate it (`docker compose up -d --force-recreate --no-deps <svc>`). Always map stable sources to conventional names inside the container, e.g. `/dev/dri/by-path/pci-0000:00:02.0-render:/dev/dri/renderD128` (+ `-card:/dev/dri/card0`, and `/dev/accel/accel0` for the NPU); `docker run --device` resolves the symlink and creates the node under the container-side name, so in-container paths stay conventional. Docker resolves the symlink only ONCE, at container creation, and stores the resulting major:minor — so an old container keeps pointing at the wrong GPU after a re-enumeration even though the compose file is already fixed; on this host `drm-node-guard.timer` (config `/etc/drm-node-guard.conf`) checks each GPU container's inner `stat -Lc %t:%T` against the by-path target every 15 min and recreates mismatched ones from compose. `stat -c %t:%T` without `-L` on a symlink returns `0:0` — always use `-L`.

### docker-compose essentials

```yaml
services:
  intel-gemma4-optimum:
    image: ia-services-stack-lms-optimum-intel:latest
    devices:
      - /dev/dri:/dev/dri
    environment:
      - ONEAPI_DEVICE_SELECTOR=level_zero:*
      - ZE_AFFINITY_MASK=0
      - PRELOAD_MODELS=qwen2.5-3b-int4-ov,qwen2.5-7b-int4-ov
    volumes:
      - ./modelos/.openvino-ir:/models:ro
      - ./intel-gemma4-optimum/server.py:/app/server.py:ro
      - ov_cache:/tmp/ov_cache          # PERSIST compilation cache
    ports:
      - "8006:8000"
volumes:
  ov_cache:
```

### Pitfall: `docker compose start` does not propagate env changes

Changing environment variables in docker-compose.yml requires `docker compose stop && docker compose rm -f && docker compose create && docker compose start` (or `docker compose up -d --force-recreate`). Plain `stop` + `start` reuses the old container config.

