# Vulkan/RADV y motores de inferencia en la RX 480 8 GB

## Trampas de entorno

El shell de Khazad-dum fija la iGPU Intel:
`VK_DRIVER_FILES=/usr/share/vulkan/icd.d/intel_icd.json`, `VK_ICD_FILENAMES` igual y
`MESA_VK_DEVICE_SELECT=8086:7d51!`. Con las tres puestas, Vulkan no enumera la RX 480.
Lanzar con `env -u VK_DRIVER_FILES -u VK_ICD_FILENAMES -u MESA_VK_DEVICE_SELECT`; orden típico de devices:
GPU0 Intel, GPU1 RX 480 (RADV POLARIS10), GPU2 llvmpipe → en RS `--device 1`. Alternativa:
`MESA_VK_DEVICE_SELECT=1002:67df!` deja solo la AMD (device 0).

RADV en GFX8 (Polaris, wave64 fijo) reporta `shaderFloat16=false` → RustingStrata aborta con
`no usable Vulkan device 0 (…: missing shaderFloat16)`. Se expone con `~/.drirc`:

```xml
<?xml version="1.0"?>
<driconf>
  <device driver="radv">
    <application name="all" application_name_match=".*">
      <option name="radv_enable_float16_gfx8" value="true" />
    </application>
  </device>
</driconf>
```

`application_name_match="rustingstrata"` no siempre prende; `".*"` sí. Verificar con `vulkaninfo`
(`shaderFloat16 = true` en GPU AMD). `radv_device_coherent_memory=true` NO añade
`VK_AMD_device_coherent_memory` en Polaris.

## RustingStrata (Vulkan) en RX 480 8 GB

RS ≥ 1.8.4 soporta `--gpu --backend vulkan` sobre RADV y `--device N` (y `--split`). Requisitos de
`docs/AMD.md`: Vulkan 1.3 + subgroup 32/64 fijo (gfx8 encaja), pero gfx8 NO está en SUPPORTED_GPUS: es
material de prueba. `--backend hip` necesita ROCm/RDNA, no vale para Polaris. Con CUDA presente en el host
el backend por defecto es CUDA: pedir `--backend vulkan --gpu --device N` explícitamente.

```bash
cd ~/rustingstrata && env -u VK_DRIVER_FILES -u VK_ICD_FILENAMES -u MESA_VK_DEVICE_SELECT \
  ./rustingstrata bench --model <gguf> --gpu --backend vulkan --device 1 --kv q4 --ctx 65536 --pp 512 --tg 32 --reps 1
```

Medido con `Qwen3-4B-Instruct-2507-Q4_K_M` (2,38 GB):

| ctx / kv | GPU memory | prefill | decode |
|---|---|---|---|
| 1024 / f16 | 2644 MB (KV 144 MB) | 128,6 tok/s | 32,3 tok/s |
| 65536 / q4 | 5385 MB (KV 2592 MB) | 146,1 tok/s | 31,3 tok/s |

`serve --addr 0.0.0.0:8081 --alias qwen3-4b-rx480 --kv q4 --ctx 65536` responde a ~34,5 tok/s decode
(puerto distinto de `:8080` de la V100). Requiere `amdgpu` vivo y `/dev/dri` correcto.

MoE grande (Qwen4-35B-A3B Q4_K_M, 32 GB) **no es viable** en RS Vulkan:
- 4B residente: `0 of 10240 experts on the GPU`, prefill 4,7 tok/s, decode 0,2 tok/s.
- 8 GB libres: `2810 of 10240 experts on the GPU in 4742 MB`, hit rate 74,7 %, prefill 8,8 tok/s,
  decode 0,2 tok/s, `worker stalls 284`, `worker busy 139 ms/token`.
Causa: RADV/Polaris no expone `VK_AMD_device_coherent_memory`; los expertos en CPU pasan por el worker
lento. No es falta de RAM ni de kernel.

## llama.cpp Vulkan

`/opt/llama-cpp-intel-arc/build/bin` (build 2bacf9e, ggml-vulkan) funciona tal cual:
`ggml_vulkan: AMD Radeon RX 480 (radv) | uma:0 | fp16:1 | bf16:0 | warp size 64 | shared memory 65536 | int dot 0 | matrix cores: none`.
Qwen3-4B: pp 283,7 ± 15 tok/s, tg 37,6 ± 0,4 tok/s (mejor que RS). Ese binario no conoce `arch=qwen4exp`
(`unknown model architecture 'qwen4exp'`): para Qwen4 compilar llama.cpp actual
(`git clone https://github.com/ggml-org/llama.cpp; cmake -B build -DGGML_VULKAN=ON; cmake --build build -j16 --target llama-bench llama-server`).
Para MoE existe `-ncmoe/--n-cpu-moe N` (aleja N capas de expertos a CPU). Los parches de Polarisen Windows
(`GGML_VK_ALLOW_GRAPHICS_QUEUE=1`, `andrewdhannah/vulkan-polaris-llama`) no hacen falta en Linux RADV.

Medido con llama.cpp actual (con `qwen4exp`, Vulkan) en la RX 480 **por USB4**: `Qwen4-35B-A3B-UD-Q4_K_M`
merged (33 GB), `-ngl 99 -ncmoe 30 -fa on -ctk q8_0 -ctv q8_0 -p 128 -n 32 -t 16` → **pp 1,74 / tg 1,64 tok/s**.
No viable para el 35B sobre USB4 (el `-n-cpu-moe` tampoco arregla el cuello CPU↔GPU); por PCIe una RX 580
da ~12–16 tok/s en el mismo reparto.

Unir shards antes de usar tools que esperan GGUF único: `llama-gguf-split --merge <shard1> <salida.gguf>`.
Si el shard 00001 es solo metadatos (11 MB de 3), `qwen4_split_gguf.py` lee 0 tensores y genera trunk vacío:
mergear primero (el UD-Q4_K_M de 2 shards, shard1 de 23 GB, sí contiene tensores).

## MoE con offload RAM↔VRAM: Strata gfx803 (ROCm/HIP)

`vramcalculator/strata-gfx803` = Strata (C++, `Niko1221/Strata`) portado a gfx803 sobre ROCm
`Schaka/rocm-gfx803`. Bundle Linux `strata-v0.2.35-gfx803-linux-x86_64.tar.gz` (release v0.3.0) con
`run-strata.sh` (Qwen4-35B-A3B) y `run-strata-inkling.sh`. **En USB4 falla**: `amdkfd` la salta con
`PCI rejects atomics` → `cannot pin 333 MiB: no ROCm-capable device is detected`. Sobre OCuLink/root port
real KFD la acepta.

Preparación del GGUF Qwen4 (tools de `Niko1221/Strata`, rama `v0.2.35`):
```bash
python3 terminal/tools/qwen4_split_gguf.py --gguf <merged>.gguf --out <O>/trunk40.gguf
python3 terminal/tools/iq_pack.py --gguf <O>/trunk40.gguf --out <O>/pack --compat-bf16
python3 terminal/tools/make_profile.py --no-base --n-layer 40 --n-expert 256 --out <O>/expert-profile.bin
```
El pack es ~0,8 GB; los expertos se leen del GGUF original (`--ple-gguf`). Tokens con
`terminal/tools/strata_tokenizer.py` (`Tokenizer.from_gguf(trunk40.gguf)`). Lanzamiento (pack nativo obliga
`--spec` ≥2 y `--prefill`):
```bash
./run-strata.sh --pack <O>/pack --native <O>/trunk40.gguf --native-dense-gguf <O>/trunk40.gguf \
  --ple-gguf <merged>.gguf --expert-profile <O>/expert-profile.bin --expert-cache auto \
  --max-context 8192 --kv int8 --vram-reserve-mib 256 --spec 2 --prefill 4096 \
  --tokens-file <tok> --max-new 8
```
Cifras del repo (RX 580 8 GB, Qwen4-35B-A3B, `--kv int8 --prefill 4096`, `STRATA_ARENA_PIN_GIB=none`):
- ISTA/DASLab `Qwen4-35B-A3B-GSQ-RCO-GGUF` IQ3_S (16,61 GB) + MTP `blk.40` (`--spec 3 --spec-min-p 0.5`):
  decode 24,8–28,8 tok/s a 64K (prompt 1K–8K), prefill 125–215 tok/s, VRAM 7,8 GB, 2.624 slots residentes.
- `UD-Q2_K_XL` a 64K: decode 21–24 tok/s, prefill 132–215 tok/s (llama.cpp Vulkan `--n-cpu-moe 29`: 11,6–13,9).
- `--kv-resident 20480` a 256K: paridad exacta 64/64; swap-bound 6,4 tok/s con 16 GB RAM; 32 GB+ para 256K rápido.
- Estabilidad: ≥512 MiB VRAM libres; bajar a 96K si a 128K quedan ~196 MiB; `STRATA_ARENA_PIN_GIB=none` si
  el arena supera ~13,25 GiB.
Inkling 2 Mini en gfx803 (RX 580 8 GB, `--kv fp8`, sin draft): prefill 31 t/s, decode 4–5 tok/s.

## Modelos locales

- `~/modelos-local/rx480/Qwen3-4B-Instruct-2507-Q4_K_M.gguf` (2,38 GB, denso, para Vulkan pequeño).
- `/mnt/data/modelos/gguf/qwen4-35b-a3b-q4km-ggml/Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf` (32 GB, 3 shards;
  pasar shard 00001 como `-m`). También `qwen4-35b-a3b-ud`, `qwen4-q8`, Inkling 2 Mini IQ4_NL (17 GB).
- Mejor para 8 GB con gfx803: IQ3_S de ISTA/DASLab (16,6 GB) + tabla n-gram Q8_0 (~21,8 GB) o `UD-Q2_K_XL`.
