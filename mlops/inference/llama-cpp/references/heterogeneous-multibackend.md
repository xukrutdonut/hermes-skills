# Heterogeneous multi-backend llama.cpp (CUDA + Vulkan + iGPU) on one process

llama.cpp master (`ggml-org/llama.cpp`) trae un meta-backend backend-agnóstico y un `--split-mode
layer` que reparte un mismo GGUF entre dispositivos de backends distintos; también hay RPC
(`ggml-rpc-server` + `--rpc`) y orquestadores tipo `ilima` para repartir por red. Esta es la vía
cuando un modelo no cabe en una sola GPU y se quiere usar capacidad de varias GPUs de distinto
fabricante; NO espera acelerar si una sola GPU ya es rápida.

## Build (V100 sm_70 + Vulkan en el mismo binario)

```bash
cmake -B build-multi -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DGGML_CUDA=ON -DGGML_VULKAN=ON -DCMAKE_CUDA_ARCHITECTURES=70 \
  -DCMAKE_CUDA_HOST_COMPILER=/usr/bin/g++-13 -DLLAMA_CURL=OFF -DGGML_NATIVE=OFF
cmake --build build-multi --target llama-server llama-cli -j 16
```

- Host con nvcc 12.4 y g++-13 funciona para sm_70; `glslc`/`libvulkan-dev` del host bastan para Vulkan.
- `llama-cli --list-devices` muestra el orden real: p.ej.
  `CUDA0: Tesla V100-PCIE-32GB`, `Vulkan0: Intel(R) Graphics (ARL)` (iGPU, memoria compartida),
  `Vulkan1: AMD Radeon RX 480 (RADV POLARIS10)`. Los índices Vulkan dependen del sistema: verificar.
- Entorno: quitar `VK_DRIVER_FILES`, `VK_ICD_FILENAMES`, `MESA_VK_DEVICE_SELECT` y
  `GGML_VK_VISIBLE_DEVICES` (los servicios que fijan un dispositivo AMD concreto, p.ej.
  `MESA_VK_DEVICE_SELECT=1002:67df!`, ocultan la iGPU Intel).

## Uso

```bash
llama-server -m Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf \
  --host 127.0.0.1 --port 8098 -ngl 99 -sm layer \
  -dev CUDA0,Vulkan1,Vulkan0 -ts 84,11,5 -fa on -c 4096 --threads 6 --jinja
```

- `--tensor-split` en modo layer reparte proporcional al valor y en el orden de `--device`.
- El GGUF split se pasa por el primer shard (`-00001-of-0000N.gguf`).
- Spec decoding opcional: `-md <drafter>-DFlash2-Q4_K_M.gguf --spec-type draft-dflash2
  --spec-draft-n-max 7` (en Qwen4 híbridos/recurentes el servidor puede desactivar fused ops por el
  meta-backend; comprobar log).

## Límites observados

- Log: `resolve_fused_ops: Flash Attention over K/V rows is assigned to device <otro> ... set to disabled`
  (y similares en depthwise conv). Sin FA el prefill/decode penalizan.
- `--split-mode tensor` (meta device) es experimental, sólo CUDA bien optimizado y falla en varias
  arquitecturas MoE/híbridas: no prometerlo para Qwen/MoE.
- Medido en V100+RX480+Arc con Qwen4-35B-A3B Q4_K_M (~33 GB): carga y genera correcto, pero ~3× más
  lento que llama.cpp sólo en la V100 y ~6-7× más lento que NInfer con MTP en esa misma V100; con draft
  DFlash2 en 3 dispositivos baja aún más (en la V100 sola sí sube). La iGPU y la eGPU por USB4 suman
  latencia de traspaso entre etapas.
- Respuesta no-stream de llama-server incluye `timings` (`prompt_per_second`, `predicted_per_second`,
  `draft_n`, `draft_n_accepted`), útil para benches.
- Alternativas con más ingeniería si el split layer nativo no basta: `ggml-rpc-server` por dispositivo
  (probado cross-backend ROCm+CUDA) o el orquestador `buto0071/ilima` (Rust, auto tensor-split por VRAM
  y drafts dflash/mtp), con el coste de red/serialización.
