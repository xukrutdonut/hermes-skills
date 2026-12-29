# llama.cpp multi-backend heterogéneo: un GGUF en V100 + RX480 + Arc iGPU

Alternativa a NInfer cuando se quiere usar **una sola respuesta** repartida entre las 3 GPUs del host
(no composición por petición como NeuralSplice). Verificado en la V100-32G + RX480 (RADV, eGPU/USB4) +
Intel Arc (ARV, memoria compartida).

## Build: CUDA + Vulkan en un solo binario

```bash
cd ~/workspace && git clone --depth 1 https://github.com/ggml-org/llama.cpp.git llama.cpp-multi
cd llama.cpp-multi && cmake -B build-multi -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DGGML_CUDA=ON -DGGML_VULKAN=ON -DCMAKE_CUDA_ARCHITECTURES=70 \
  -DCMAKE_CUDA_HOST_COMPILER=/usr/bin/g++-13 -DLLAMA_CURL=OFF -DGGML_NATIVE=OFF
cmake --build build-multi --target llama-server llama-cli -j 16
```

- Build en el host (no contenedor): host ya tiene `libvulkan-dev/glslc`, Mesa RADV/ANV, `gcc-13` y el
  driver CUDA; nvcc 12.4 compila sm_70 con `g++-13`. El `.cu` de CUDA tarda ~15-20 min en 16 hilos.
- **Ver dispositivos**: `env -u VK_DRIVER_FILES -u VK_ICD_FILENAMES -u MESA_VK_DEVICE_SELECT -u GGML_VK_VISIBLE_DEVICES ./build-multi/bin/llama-cli --list-devices`
  → `CUDA0` V100, `Vulkan0` Intel Arc (70 GiB compartida), `Vulkan1` RX 480 (8 GiB). Si se dejan
  `VK_DRIVER_FILES`/`VK_ICD_FILENAMES` puestos (apuntan a Intel) o `MESA_VK_DEVICE_SELECT=1002:67df!`
  (entorno del servicio `rx480-llama`), Vulkan solo ve un dispositivo y el split falla o no arranca.
- `--split-mode tensor` (PR backend-agnóstico de 2026) es experimental y **no está implementado para
  varias familias MoE/híbridas** (incluida Qwen4-Exp): para Qwen4 usar siempre `-sm layer` (pipeline).

## Comando de split de 3 dispositivos

```bash
llama-server -m /mnt/data/.../Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf \
  --host 127.0.0.1 --port 8098 -ngl 99 -sm layer \
  -dev CUDA0,Vulkan1,Vulkan0 -ts 84,11,5 -fa on -c 4096 --threads 6 --jinja
```

- Pasar el primer shard (`-00001-of-00003.gguf`) y llama.cpp carga los demás; `-ts` va en el orden de
  `-dev` (V100 84 % / RX480 11 % / Arc 5 %). Antes de medir: parar `rx480-llama` (libera 8 GiB de la
  RX480) y `ninfer-mgr.py unload` (deja la V100 a ~4 MiB).
- DFlash2 con `-md <DFlash2.gguf> --spec-type draft-dflash2 --spec-draft-n-max 7` funciona (el GGUF de
  Qwen4 DFlash2 de 240 MB vale), pero ver resultados.
- Limitar el split a 2 dispositivos (`-dev CUDA0,Vulkan1`) cuando la Arc no aporte; 70 GB de "VRAM" de
  la iGPU es RAM del sistema compartida con todo el stack.

## Resultados medidos (Qwen4-35B-A3B Q4_K_M, 3 prompts × 128 tok, temp 0, 2 runs)

| Config | Decode tok/s | Prefill tok/s | Draft aceptado |
|---|---:|---:|---:|
| NInfer V100 (MTP 3) | ~175 | 360 | 454/642 (71 %) |
| llama.cpp solo V100 + DFlash2 | 90,5 | 153 | 496/1812 (27 %) |
| llama.cpp solo V100 | 78,2 | 180 | — |
| **llama.cpp 3 GPUs** (`-ts 84,11,5`) | **26,2** | 63 | — |
| llama.cpp 3 GPUs + DFlash2 | 20,0 | 64 | 498/1806 (28 %) |

- **Conclusión**: multi-dispositivo llama.cpp sirve para **capacidad** (que un modelo que no cabe en una
  GPU quepa entre varias), no para velocidad en este host. El pipeline secuencial por RX480 (USB4 ~3 GB/s)
  y Arc (RAM compartida) lo hace 6-7× más lento que NInfer en la V100.
- Al mezclar backends el log avisa y **desactiva** `Flash Attention over K/V rows` y `direct depthwise conv`
  (`resolve_fused_ops ... set to disabled`): son ops que se asignan a otro dispositivo en el meta-backend.
  Es esperable en híbridos Qwen4/Qwen3; no es un fallo de flags.
- Speculative por modelo: DFlash2 en V100 sola sube 78,2→90,5 (+16 %, hasta 126 en texto predecible); en
  3 dispositivos **estorba** (20 vs 26) porque cada verificación de bloque paga el salto entre etapas.
- Publicado: repo `xukrutdonut/llama-cpp-multidevice-bench` con `bench_multi.py` y JSON crudos.
