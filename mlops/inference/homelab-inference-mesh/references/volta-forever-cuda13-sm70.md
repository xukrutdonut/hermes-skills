# CUDA 13 sobre sm_70: volta-forever

Capa de compatibilidad (`github.com/nbald/volta-forever`) para ejecutar binarios CUDA 13 sobre una V100.
CUDA 13 dejó de emitir sm_70 y con ello quedan fuera los wheels `cu130`, vLLM/SGLang modernos y los
llama.cpp oficiales nuevos.

## Cómo funciona y qué requiere

- Se usa como **prefijo**, no como motor: `vf ./programa`. Intercepta las cargas de módulos, retargetea PTX
  y **traduce código máquina sm_75→sm_70**; cachea lo traducido y desvía cuBLAS/cuDNN a sus implementaciones
  CUDA 12.9.2 (las descarga el instalador). Emula instrucciones de BF16, FP8 y NVFP4.
- El programa ve capability **7.5** por defecto; los que traen kernels Volta nativos se quedan en 7.0.
  `VF_CAPABILITY=8.0 vf ...` le dice 8.0 (toma PTX de Ampere) a cambio de que PyTorch rechace su atención.
- Requisitos: V100 + driver **R580** + Linux x86-64 + glibc ≥ 2.34. El instalador oficial del repo deja `vf`
  en `~/.local/bin` y se baja cuBLAS/nvJitLink 12.9.2; después `vf doctor` valida driver y librerías.
  `vf venv .venv` para wheels normales; `vf fetch --all` si falta alguna librería 12.9.
- Instalarlo **no altera** driver ni sistema: solo actúa en procesos lanzados con `vf`, así que es reversible
  y no compite con los motores que ya compilan para sm_70.

## Qué rinde (V100-SXM2-32GB, Qwen3.5-35B-A3B, MTP y todo speculative OFF, 3 prompts de 227 tok, 64 tok)

| motor | CUDA 12 prefill/decode | CUDA 13 + vf prefill/decode |
|---|---:|---:|
| Strata (RustingStrata) | 1.968,8 / 105,2 | 2.000,0 / 109,1 |
| SGLang | no arranca | 2.010,0 / 79,6 |
| vLLM (1Cat, CUDA 12.8) | 1.443,3 / 76,1 | 1.450,0 / 80,2 |
| llama.cpp | 494,6 / 101,3 | **1.089,6 / 101,1** |
| NInfer (build CUDA 13) | no arranca | 556,5 / **117,1** |
| FreeToken | no arranca | 905,7 / 108,8 |
| ZML/LLMD | no arranca | 774,6 / 50,2 |
| TensorFold | no arranca | 462,9 / 57,7 |

Lecturas: el decode tope sin speculative es NInfer (117 t/s), de donde sale cualquier cifra mayor con
drafter (≈ base × aceptación). El caso más rentable de la capa es **llama.cpp, que dobla prefill** (494→1.090)
sin perder decode, y ya está validado con pesos NVFP4 en V100. Para Strata no aporta nada: rinde igual nativo.

## Límites que muerden

- **Triton a 7.5 no usa tensor cores**: `tl.dot` fp16/bf16 corre 3-150× más lento que a 8.0. Se arregla con
  `VF_TRITON_TC=1` (opt-in) o `VF_CAPABILITY=8.0`, pero entonces PyTorch pierde su atención. Afecta a
  vLLM/SGLang, no a llama.cpp ni NInfer.
- **Kernels cuyo único cuerpo es un trap se rechazan con error 218** al lanzarlos; y los traps que se cuelan
  (dynamic parallelism, llamadas indirectas, linkers propios) **matan el contexto con Xid 43**. En una tarjeta
  por OCuLink eso es un susto caro: probar primero con un modelo pequeño y `VF_SAFE=1`.
- NCCL CUDA 13 compila ~15 min en el primer arranque; preferir `vf fetch --only libnccl` (build CUDA 12).
- Con `CUDA_MODULE_LOADING=EAGER`, PyTorch tarda >10 min en arrancar.
- La traducción de código sm_80 **no la valida** su validador independiente (solo lee sm_75). PyTorch sí está
  validado (924 ops, 32 modelos) y vLLM/SGLang token a token con un modelo pequeño; el resto es «compila y
  corre», no «está verificado».

## Cuándo usarlo en este homelab

- **No** para lo que ya va nativo: ninfer-asha, RustingStrata y llama.cpp compilan sm_70 y no necesitan capa.
- **Sí** para (a) wheels `cu130`/PyTorch nuevos, (b) vLLM/SGLang actuales, (c) NVFP4 real por llama.cpp
  (validado en el repo), (d) no quedarse fuera cuando el ecosistema deje de emitir sm_70 — ya pasó con CUDA 13.
- Evaluación segura: `vf doctor`, un `torch.cuda.get_device_name()` y una generación corta con un modelo
  pequeño; nunca hornearlo en el CMD de producción hasta tener un A/B con el corpus real.
