# Ninfer V100: build dockerizado e instalación

Motor en ~/workspace/ninfer-v100/src. Artefacto `.ninfer` del modelo en
`~/workspace/ninfer-v100/models/` (verificar antes de usar: `sha256sum` contra
`models/sha256.txt` — un mismatch significa descarga/LFS incompleta).

## Cuándo dockerizar

La maquina es Ubuntu con CUDA 13 del repo; el port sm_70 de ninfer exige CUDA >= 12.8
(desde el host el configure aborta con 12.4). Compilar dentro de
`nvidia/cuda:12.8.1-devel-ubuntu24.04` montando /src evita instalar CUDA duales.

## Procedimiento

1. Contenedor:

```bash
docker run --rm -d --name ninfer-build \
  --device nvidia.com/gpu=all --security-opt seccomp=unconfined \
  -v ~/workspace/ninfer-v100/src:/src \
  nvidia/cuda:12.8.1-devel-ubuntu24.04 bash -c "sleep infinity"
docker exec ninfer-build nvidia-smi --query-gpu=name,compute_cap --format=csv,noheader
```

2. Herramientas dentro (la imagen devel no trae toolchain completa):

```bash
docker exec ninfer-build bash -c "apt-get update -qq && DEBIAN_FRONTEND=noninteractive \
  apt-get install -y build-essential cmake ninja-build git \
  python3 libcurl4-openssl-dev libavformat-dev libavcodec-dev libavutil-dev libswscale-dev"
```

3. Configure (sm_70 explícito; nvcc 12.8 sigue soportando Volta, CUDA 13 no):

```bash
docker exec ninfer-build bash -c "cd /src && cmake -S . -B build-v100 -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc \
  -DCMAKE_CUDA_ARCHITECTURES=70"
```

4. `cmake --build build-v100 -j$(nproc)` → binarios en `build-v100/apps/`:
   `ninfer`, `ninfer-serve`, `ninfer-perplexity` (~295 MB cada uno, estáticos).
5. Verificar con tráfico real: lanzar `ninfer-serve models/qwen3_6_35b_a3b.ninfer` y
   hacer una petición POST a la API; no validar solo con `--help` ni el binario.

## Pitfalls

- `docker run --gpus all` falla con "AMD CDI spec not found" si hay una spec CDI
  AMD en la máquina: usar `--device nvidia.com/gpu=all --security-opt
  seccomp=unconfined`, que funciona igual.
- CUTLASS (dependencia del configure) llama `find_package(Python3)`: sin python3
  instalado el configure aborta en `_deps/cutlass-src` y el error parece otro.
- Un `build-v100/` creado en otra ruta (p.ej. scratch) deja un CMakeCache con paths
  viejos: al reutilizar/reescribir el build dir, `rm -rf` primero — el cache nunca
  se reedita.
- El upstream enlaza `ninfer_cli_options_test` sin `ninfer_product_logging`, y da
  un undefined reference a `parse_log_level` que frena la compilación justo
  cuando todo lo demás ya enlazó: añadir `LIBRARIES ninfer_product_logging` a ese
  target en `tests/CMakeLists.txt` (los binarios de apps/ ya están bien).
- Los builds largos en docker no caben en un comando foreground (>600 s se
  convierte en background con notify): lanzar `cmake --build` una vez y esperar con
  process_manage; el wait se recorta a 180 s por invocación, pollear de nuevo.
- Strata/llama-swap/LM Studio compiten por la V100: `nvidia-smi --query-compute-apps`
  antes de una prueba de inferencia, y esperar a que el usuario libere si hay otro
  motor en marcha.
