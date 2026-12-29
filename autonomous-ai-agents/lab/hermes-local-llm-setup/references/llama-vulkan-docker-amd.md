# Standalone llama.cpp Vulkan Docker Container (AMD RX 480)

Container de inferencia LLM que usa la **AMD Radeon RX 480** (Polaris 10,
GCN 4.0) mediante el backend **Vulkan** de llama.cpp. Sin llmster, sin LM
Studio — solo llama-server puro, igual que el patron SYCL pero con Vulkan.

## Por que Vulkan y no ROCm?

La RX 480 es arquitectura GCN 4.0 (Polaris 10). **No soporta ROCm** (requiere
RDNA2+ o Vega+). Pero funciona perfectamente con el backend Vulkan de
llama.cpp usando los drivers Mesa RADV del host.

## Arquitectura multi-GPU

```
Host (Intel Arc Pro 130T)          Dock eGPU USB4 (AMD RX 480)
├── llama-sycl (puerto 8080)       └── llama-vulkan (puerto 8081)
│   Intel Arc + SYCL                   AMD RX 480 + Vulkan
│   /dev/dri/renderD128               /dev/dri/renderD129
└── Host desktop (Intel i915)
```

Aislamiento de GPUs:
- El host ignora la RX 480 via `/etc/environment`:
  - `VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/intel_icd.json`
  - `MESA_VK_DEVICE_SELECT=8086:7d51!`
  - `DRI_PRIME=0`
- El contenedor selecciona SOLO la RX 480:
  - `MESA_VK_DEVICE_SELECT=1002:67df!`
  - `DRI_PRIME=1`
  - `GGML_VK_VISIBLE_DEVICES=0`

## Imagen oficial pre-built

A diferencia del contenedor SYCL (que copia binarios de LM Studio), el
contenedor Vulkan usa la imagen oficial de llama.cpp:

```bash
docker pull ghcr.io/ggml-org/llama.cpp:light-vulkan
```

### Quirks de la imagen oficial

- El binario es `/app/llama` (un wrapper), NO `/app/llama-server`.
- El comando del server es `/app/llama serve` (subcomando), no `llama-server`.
- Flags usan la nueva sintaxis: `--gpu-layers` (aunque `--n-gpu-layers` sigue
  aceptado), `--flash-attn on|off|auto` (default auto).
- `--jinja` esta **enabled por defecto** (no hay flag `--no-webui`; la imagen
  no incluye webui).
- Para listar dispositivos Vulkan: `/app/llama serve --list-devices`.
- Version observada: `0.1.1-dev (build 10481, commit 25ae3a9b3)`.

## docker-compose.yml

```yaml
services:
  llama-vulkan:
    image: ghcr.io/ggml-org/llama.cpp:light-vulkan
    container_name: llama-vulkan
    restart: unless-stopped
    ports:
      - "8081:8080"
    volumes:
      - /home/arkantu/.lmstudio/models:/models:ro
      - ./entrypoint.sh:/app/entrypoint.sh:ro
    devices:
      # AMD RX 480 eGPU - isolated PCI device mapping
      - /dev/dri/renderD129:/dev/dri/renderD129
      - /dev/dri/card5:/dev/dri/card5
      - /dev/kfd:/dev/kfd
    group_add:
      - "992"  # render group
      - "44"   # video group
    environment:
      - MESA_VK_DEVICE_SELECT=1002:67df!
      - DRI_PRIME=1
      - GGML_VK_VISIBLE_DEVICES=0
      - MODEL=/models/matrixportalx/Ministral-8B-Instruct-2410-Q4_K_M-GGUF/ministral-8b-instruct-2410-q4_k_m.gguf
      - CTX_SIZE=32768
      - N_GPU_LAYERS=999
      - PORT=8080
      - THREADS=6
      - BATCH_SIZE=512
      - UBATCH_SIZE=256
      - FLASH_ATTN=on
    ipc: host
    shm_size: 8g
    entrypoint: ["/bin/sh", "/app/entrypoint.sh"]
```

## entrypoint.sh

```sh
#!/bin/sh
set -e

echo "[llama-vulkan] Starting llama-server (Vulkan / AMD RX 480)"
echo "[llama-vulkan] Model: $MODEL"

MODEL="${MODEL:-/models/ministral-8b-instruct-2410-q4_k_m.gguf}"
CTX_SIZE="${CTX_SIZE:-32768}"
N_GPU_LAYERS="${N_GPU_LAYERS:-999}"
PORT="${PORT:-8080}"
THREADS="${THREADS:-6}"
BATCH_SIZE="${BATCH_SIZE:-512}"
UBATCH_SIZE="${UBATCH_SIZE:-256}"
FLASH_ATTN="${FLASH_ATTN:-on}"
HOST="${HOST:-0.0.0.0}"

# Verify Vulkan devices visible before starting (prevents silent CPU fallback)
/app/llama serve --list-devices 2>&1 || true

exec /app/llama serve \
    --model "$MODEL" \
    --host "$HOST" \
    --port "$PORT" \
    --ctx-size "$CTX_SIZE" \
    --n-gpu-layers "$N_GPU_LAYERS" \
    --parallel 1 \
    --batch-size "$BATCH_SIZE" \
    --ubatch-size "$UBATCH_SIZE" \
    --flash-attn "$FLASH_ATTN" \
    --threads "$THREADS" \
    --cache-type-k f16 \
    --cache-type-v f16 \
    --jinja
```

## Diferencias clave con llama-sycl

| Aspecto | llama-sycl (Intel) | llama-vulkan (AMD) |
|---------|--------------------|--------------------|
| Backend | SYCL / Level-Zero | Vulkan / Mesa RADV |
| Imagen | Build local con binarios LM Studio | oficial `ghcr.io/ggml-org/llama.cpp:light-vulkan` |
| Comando | `llama-server` | `/app/llama serve` |
| Puerto | 8080 | 8081 |
| Device | `/dev/dri/renderD128` (Intel Arc) | `/dev/dri/renderD129` + `card5` (RX 480) |
| VRAM | ~16GB (Arc Pro) | 8GB (RX 480) |
| CTX_SIZE | 65536 (capado 32768) | 32768 |
| GPU select | `ONEAPI_DEVICE_SELECTOR=level_zero:gpu` | `MESA_VK_DEVICE_SELECT=1002:67df!` |
| oneAPI mount | Si (`/opt/intel/oneapi:ro`) | No necesario |
| shm_size | 16g | 8g |

## RX 480 eGPU: problema VBIOS y power-cycle

La RX 480 esta conectada via dock eGPU USB4/Thunderbolt. El driver amdgpu
puede fallar al inicializar con:

```
amdgpu 0000:2e:00.0: Invalid PCI ROM header signature: expecting 0xaa55, got 0xffff
amdgpu 0000:2e:00.0: Unable to locate a BIOS ROM
amdgpu 0000:2e:00.0: Fatal error during GPU init
amdgpu 0000:2e:00.0: probe with driver amdgpu failed with error -22
```

Esto significa que la GPU NO tiene nodos `/dev/dri/renderD129`. El driver no
se vincula. Sintomas:

- `lspci -k -s 2e:00.0` muestra "Kernel modules: amdgpu" pero sin "Kernel
  driver in use"
- `/dev/dri/` solo tiene `renderD128` (Intel)
- `cat /sys/bus/pci/devices/0000:2e:00.0/enable` devuelve `0`

### Solucion: power-cycle fisico del dock

NO se puede fixar por software (bind falla sin VBIOS). Procedimiento:

1. Apagar el host
2. Apagar el interruptor fisico del dock eGPU
3. Esperar 15-20 segundos (descarga de condensadores)
4. Encender el dock (la fuente ATX arranca con el puente PS_ON#)
5. Encender el host

### Verificacion post-power-cycle

```bash
dmesg | grep amdgpu | grep "Initialized amdgpu"
# Debe mostrar: [drm] Initialized amdgpu 3.x for 0000:2e:00.0
ls /dev/dri/renderD129
# Debe existir
```

Indicadores de exito en dmesg:
- `Fetched VBIOS from ROM BAR`
- `GPU posting now...`
- `VRAM: 8192M ... Detected VRAM RAM=8192M, BAR=8192M`
- `RAM width 256bits GDDR5`
- `[drm] Initialized amdgpu 3.64.0 for 0000:2e:00.0 on minor 5`

## Modelos recomendados para 8GB VRAM (RX 480)

| Modelo | Quant | Size | tok/s esperado |
|--------|-------|------|----------------|
| Qwen2.5-3B-Instruct | Q4_K_M | ~2GB | ~50-60 |
| Hermes-3-Llama-3.2-3B | Q4_K_M | ~2GB | ~50-58 |
| Qwen2.5-Coder-7B | Q4_K_M | ~4.5GB | ~25-30 |
| Ministral-8B-Instruct | Q4_K_S | ~4.5GB | ~25-28 |
| Llama-3.1-8B-Instruct | Q4_K_M | ~4.6GB | ~20-26 |

## Archivos del contenedor

```
/home/arkantu/workspace/docker/llama-vulkan/
├── docker-compose.yml
├── entrypoint.sh
├── Dockerfile          # FROM ghcr.io/ggml-org/llama.cpp:light-vulkan (no build needed)
└── README.md
```