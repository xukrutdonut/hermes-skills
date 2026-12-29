---
name: rx480-polaris-ops
description: Use when operating or benchmarking the RX 480.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [rx480, polaris, gfx803, vulkan, oculink, egpu]
    related_skills: [rustingstrata-v100-ops, pcie-egpu-diagnostics, lm-studio-ops]
---

# RX 480 8 GB (Polaris / gfx803) en Khazad-dum

## When to Use

Enumerar/enchufar la RX 480 (USB4 u OCuLink), comprobar enlace/estado, lanzar o repetir un benchmark en
ella, servir modelos en sus 8 GB (Vulkan o ROCm gfx803) o recuperarla de un cuelgue.


Tarjeta **separada de la V100** (V100 = CUDA, `rustingstrata-v100-ops` / `ninfer-inference-ops`).
Aquí va todo lo de la RX 480: enumeración por USB4 u OCuLink, Vulkan/RADV, ROCm gfx803, modelos que
caben en 8 GB, benchmarks y recuperación. Host: Khazad-dum (Geekom GT2 Mega, Arrow Lake-H, iGPU Intel Arc
00:02.0, 91 GB RAM). La RX 480 es `1002:67df` (Ellesmere, 36 CU, 8 GB GDDR5, PCIe Gen3).

## Enumeración: qué mirar primero

- **USB4/Thunderbolt** (caja ADTLINK UT4G, ASM2464PD): la tarjeta cuelga de un túnel ASMedia
  (`2b/2c/2d:00.0` → `2e:00.0`, rango de bus detrás de `00:07.1`). El túnel expone puentes ASMedia que el
  kernel reprograma al conectar; tras cada ciclo de corriente BARs/ventanas quedan a 0 y hay que
  reescribirlas (ver `references/hardware-and-recovery.md`).
- **OCuLink** (adaptador M.2→OCuLink): es un root port PCIe real, sin túnel. En el GT2 Mega el M.2 es
  Root Port #3 = `00:1c.0` (bus `a9`, LnkCap 16 GT/s x1). La V100 se vio por OCuLink en `00:06.0` →
  `01:00.0`. Enlazado sano = `LnkSta` del **root port** a 8 GT/s x4 (o x1 según cable/placa); si el root
  port marca `2.5 GT/s x0` y `SltSta PresDet-`, no hay link físico/enumerado: la tarjeta no está
  posteada. Rescan de un root port vacío es inocuo; NO hacer rescan del puente con `amdgpu` cargado y
  VRAM a `0xffffffff` (cuelga la máquina).
- **POST hang con OCuLink M.2**: el BIOS puede intentar Gen4 sobre un adaptador/GPU Gen3 y colgarse en
  POST sin device. Solución: switches PERST#/CLKREQ# del adaptador (ADT-Link R43SG/K43SG) o variables
  UEFI ocultas para fijar Gen3/hotplug. Detalle en `pcie-egpu-diagnostics` y en el fichero
  `oculink-egpu-post-hang` de `homelab-system-troubleshooting`.
- Comprobar estado vivo siempre con `lspci -Dnn | grep 1002:67df`, `cat /sys/bus/pci/devices/<bdf>/resource`
  y `ls /dev/dri`; el índice DRM (`cardN`/`renderD*`) no es estable entre arranques.

## Motores y qué esperar (resumen)

| vía | estado | uso |
|---|---|---|
| **llama.cpp Vulkan** (`/opt/llama-cpp-intel-arc/build/bin` o `~/workspace/llama.cpp-rx480/build/bin`) | el mejor en densos (Qwen3-4B: pp 284-312 / tg 38-53 tok/s; `-fa on` + build rx480 da las cifras altas) | densos ≤ ~4 GB; MoE 35B en USB4 se hunde (1,7 tok/s) |
| **RustingStrata Vulkan** (`~/rustingstrata`, RS ≥ 1.8.4) | funciona (Qwen3-4B: pp 146 / tg 31-34 tok/s) | alternativa; no usar para MoE con offload (RADV Polaris no tiene coherent memory) |
| **strata-gfx803** (ROCm/HIP, `vramcalculator/strata-gfx803`) | sobre USB4 solo con kernel parcheado (KFD rechaza USB4 por atomics; ver sección ROCm) | MoE grande Qwen4-35B-A3B / Inkling con 8 GB + RAM (20–31 tok/s en RX 580) |
| **LM Studio** (puerto 1235, `lms-amd-rx480`) | histórico | modelos 1B–3B; 7B+ provocó ring timeouts |

Trampas Vulkan (siempre): quitar `VK_DRIVER_FILES`, `VK_ICD_FILENAMES`, `MESA_VK_DEVICE_SELECT` del
entorno (apuntan a la iGPU Intel); `~/.drirc` con `radv_enable_float16_gfx8=true` en `device driver="radv"`
y `application_name_match=".*"`; en RS `--backend vulkan --device 1` (o `MESA_VK_DEVICE_SELECT=1002:67df!`).
Ver `references/vulkan-rx480.md`.

## Protocolo de benchmark

1. Verifica tarjeta viva y enlace antes de medir (BDF, `LnkSta` del root port, `renderD*`).
2. Si es necesario, timeout razonable y sin rescan peligroso; la tarjeta puede degradarse tras un
   device-lost: **una medida por arranque** (control + una escalada → reboot).
3. Usa el binario ya compilado; no recompiles para un bench puntual.
   - llama.cpp: `llama-bench -m <gguf> -ngl 99 -p 512 -n 128 -r 3` (opcional `-fa on`, `-ctk/-ctv q8_0`).
   - RustingStrata: `env -u VK_DRIVER_FILES -u VK_ICD_FILENAMES -u MESA_VK_DEVICE_SELECT ./rustingstrata bench --model <gguf> --gpu --backend vulkan --device 1 --kv q4 --ctx 65536 --pp 512 --tg 32 --reps 1`.
   - Si la petición es de servidor, validar con una generación real (`/completion` o `/v1/chat/completions`,
     `temperature:0`, `cache_prompt:false`); `/health` y `/v1/models` de un router responden aunque el hijo
     Vulkan haya muerto.
4. Anota prompt_n, prefill y decode por modelo/ctx/kv; no mezcles cifras USB4 con OCuLink: el cuello en
   MoE es el enlace/CPU↔GPU, no solo la GPU.
5. Modelos candidatos para 8 GB: densos ≤ 4 GB (Qwen3-4B, Qwen3.5-9B solo con KV comprimido), MoE que
   quepa entero (Granite 4.0 H-Tiny) o, por gfx803, Qwen4-35B-A3B IQ3_S/UD-Q2_K_XL e Inkling 2 Mini IQ4_NL.

### Bench de densos 7-8B Q4_K_M en la RX 480 (repo `rx480-llm-bench`)

Arnés: `~/workspace/neuralsplice-docker/bench_rx480.py` (copia en `~/workspace/rx480-llm-bench/`),
resultados publicados en https://github.com/xukrutdonut/rx480-llm-bench. Para cada modelo para
`rx480-llama.service` (pkexec), arranca `llama-server` en :8082 con los mismos flags que
producción (`--ctx-size 8192 --parallel 1 -ngl 99 -fa on --cache-type-k/v q4_0 --batch-size 512
--ubatch-size 256 --threads 6 --jinja`), mide `/v1/completions` no-stream (timings de llama.cpp,
2 runs con nonce para saltar caché KV) y restaura el servicio en `finally`. VRAM desde
`mem_info_vram_used` de la tarjeta del vendor `0x1002`.

| Modelo Q4_K_M | VRAM | Carga | Prefill tok/s | Decode n=1 |
|---|---:|---:|---:|---:|
| Qwen3-4B-Instruct-2507 (producción) | 2,76 GiB | 4,5 s | 243,8 | **39,4** |
| Qwen2.5-7B-Instruct | 4,38 GiB | 8,5 s | 150,7 | 26,3 |
| DeepSeek-R1-Distill-Qwen-7B | 4,38 GiB | 8,5 s | 149,4 | 26,3 |
| Qwen2.5-Coder-7B-Instruct | 4,38 GiB | 15,0 s | 142,5 | 25,3 |
| Meta-Llama-3.1-8B-Instruct | 4,77 GiB | 9,0 s | 138,4 | 25,0 |
| Gemma-2-9B-it | 6,16 GiB | 10,6 s | 110,9 | 20,5* |

\* Gemma-2 corta a 2 tokens con el prompt repetitivo (`<end_of_turn>`); prefill fiable, decode
poco fiable → relanzar con `"natural": true` (usa `PROMPT_NATURAL`). Conclusión: los 7-8B
caben (dejan 1,5-3 GiB) pero rinden ~2/3 del 4B denso; el 4B actual sigue siendo el mejor para
subagentes. Un 9B Q4_K_M ya consume 6,16 GiB de 8.

Pitfall de descarga: un `aria2c` por fichero y una sola vez; dos aria2c concurrentes sobre el
mismo `.gguf`/`.aria2` corrompen el fichero (borrarlo y reiniciar). `aria2c -x16 -s16` desde la
URL directa de HF va más rápido que `hf download` en esta máquina. Los caminos `Path`/`models.json`
del arnés no están en el repo: los GGUF viven en `/mnt/data/modelos/gguf/rx480-bench/`.

## Servidor llama.cpp Vulkan para subagente (Qwen3-4B, :8081)

Build propio `~/workspace/llama.cpp-rx480/build/bin/llama-server` (`GGML_VULKAN=ON`, commit reciente) sirve
`Qwen3-4B-Instruct-2507-Q4_K_M` en la RX 480: **~312 t/s prefill / ~53 t/s decode** con
`-fa on`, ctx 65536 y KV `q4_0` (~5.1/8.2 GB VRAM, 0,9 GB libres). Tool-calling OpenAI funciona con
`--jinja` (respuesta `finish_reason: tool_calls`), así que vale como modelo de `delegate_task`.
Verificado end-to-end desde el perfil `localai` (:8090 V100 como main → `:8081` RX480 subagente).

Unidad systemd de sistema (`rx480-llama.service`, `User=arkantu`, `Restart=on-failure`) con:

```ini
Wants=rx480-amdgpu.service
After=rx480-amdgpu.service network.target
ConditionPathExists=/sys/bus/pci/devices/0000:2e:00.0/driver   # NO .../driver/amdgpu (esa ruta no existe)
Environment=HOME=/home/arkantu                                # para ~/.drirc (float16 gfx8)
UnsetEnvironment=VK_DRIVER_FILES VK_ICD_FILENAMES               # NO Environment=VK_...= (vacío rompe Vulkan)
Environment=MESA_VK_DEVICE_SELECT=1002:67df!
ExecStart=.../llama-server --model .../Qwen3-4B-Instruct-2507-Q4_K_M.gguf --alias qwen3-4b-rx480 \
  --host 127.0.0.1 --port 8081 --api-key <clave> --ctx-size 98304 --parallel 4 --kv-unified \
  -ngl 99 -fa on --cache-type-k q4_0 --cache-type-v q4_0 --batch-size 512 --ubatch-size 256 --threads 6 --jinja
```

Concurrencia medida (build 1.2.0-dev, 200 tok/req, temp 0, cache_prompt=false):
- n=1: 43-46 tok/s; n=2: 68,6 agg (36/req); n=4: 80-83 agg (22/req); n=8: 82 agg
  (misma saturación, 11 tok/s/req) → **el codo es 4 slots**; más slots no dan
  agregado, solo cola.
- `--kv-unified` es imprescindible al subir `--parallel`: el pool `--ctx-size` se
  comparte entre slots (un slot puede usar hasta 98k). Sin `-kvu` llama.cpp divide
  `-c` entre slots (16384 c/u con -c 65536) y los prompts largos de subagente fallan.
- VRAM: ctx 98304 + np4 = ~6,4/8,6 GiB usados (~2,2 GiB libres); ctx 65536 = 5,3 GiB.
  ~40 KiB/token de KV (q4_0) para Qwen3-4B (36 capas, 8 kv heads, 128 dim).
- Emparejar en el cliente: Hermes `delegation.max_concurrent_children` = nº de slots.
  La Arc iGPU (OVMS :8006, Qwen3B-4B-int4-ov) tolera ~4 concurrentes más (42,5 tok/s
  agg, tool-calling OK) si hay que repartir subagentes entre GPUs.
- `systemctl stop/start` suele ir sin sudo en Khazad-dum (polkit), pero `pkexec`/`systemctl` pueden
  quedarse colgados esperando al agente polkit (devuelven rc=124 con `timeout`). En scripts de bench:
  `timeout` a cada llamada y rearrancar el servicio en un `finally`/trap; si el stop queda bloqueado el
  servicio ni se paró y tras el timeout puede quedar caído. Para editar la unidad en /etc:
  `pkexec install -m 644 ...` cuando polkit responda.

## Aceleración (MTP / DFlash / DSpark) y Qwen3.5-4B

`llama-server --help` de este build acepta `--spec-type` con `draft-mtp`, `draft-dflash`,
`draft-dflash2`, `draft-dspark`, `draft-eagle3` y los ngram (estos ya medidos sin ganancia
en Qwen3-4B). Distinción importante: `--mtp`/`--dflash`/`--eagle3` son flags de DESCARGA
(`-hf`, registran el sidecar/head); la inferencia se activa con `--spec-type draft-…`.

- No hay Qwen4-4B: la serie Qwen4 solo tiene `Qwen4-35B-A3B` (demasiado para 8 GB). El 4B
  actual es **Qwen3.5-4B** (262k nativos, thinking ON por defecto → desactivar con
  `enable_thinking=false`, híbrido Gated DeltaNet + visión; el build ya trae `qwen35.cpp`).
- GGUF Q4 ~2,5 GB y sidecars públicos: `unsloth/Qwen3.5-4B-MTP-GGUF` (el GGUF lleva
  incrustada la cabeza MTP → `--spec-type draft-mtp` sin `--spec-draft-model`),
  `Anbeeld/Qwen3.5-4B-DFlash-GGUF` (`qwen35-4b-dflash-Q4_K_M.gguf` → `--spec-type
  draft-dflash --spec-draft-model`), variantes DSpark. Antes de sustituir el servicio actual
  (`Qwen3-4B-Instruct-2507`, 43-46 t/s n=1, 80-83 agg n=4), benchmark n=1 y n=4 con el
  mismo bench; solo cambiar si gana en ambos.
- **Medido en esta RX480 (200 tok/req, temp 0, `enable_thinking:false`, 65k/KV q4_0/4 slots)**:
  Qwen3.5-4B Q4 sin spec = 36,1 t/s n=1 y 61,4 agg n=4; con `draft-mtp` = 42,0-42,4 t/s n=1
  (aceptación ~57 %) pero **cae a 34,2 agg n=4** (9 t/s/slot: el draft MTP comparte contexto
  entre slots y degrada el paralelo); con `draft-dflash` = 33,9 t/s n=1 (aceptación ~48 %,
  penaliza). Por eso NO sustituye a Qwen3-4B para subagentes: MTP solo sirve para un
  único stream; el Qwen3-4B da más agregado en paralelo. Probar siempre n=1 Y n=4.
- Algo híbrido (Gated DeltaNet) en Vulkan: `MESA_VK_DEVICE_SELECT=1002:67df!` +
  `GGML_VK_VISIBLE_DEVICES=0` con `env -u VK_DRIVER_FILES -u VK_ICD_FILENAMES`; un
  `VK_DRIVER_FILES=` vacío hace caer a CPU (`no usable GPU found`). Confirmar con
  `mem_info_vram_used` (3,6 GB).
- OVMS/Arc no soporta MTP/DFlash (ver `openvino-genai`).

### Arrancar/parar el servicio

- `systemctl start/stop rx480-llama.service` puede colgarse esperando polkit; si pasa,
  `echo <pass> | sudo -S systemctl start rx480-llama.service` funciona. Parar el servicio
  antes de cualquier bench en :8081 (el modelo de prueba no cabe junto al actual en 8 GB).
  Tras el bench, reiniciar el servicio y verificar `/health` + VRAM.

Pitfalls concretos de este build/servidor:
- **Arranque manual vs unidad:** el camino canónico es `systemctl start/stop rx480-llama.service`. Si hay
  que lanzar `llama-server` a mano, faltan dos cosas que la unidad da por sentadas: `LD_LIBRARY_PATH` debe
  incluir `~/workspace/llama.cpp-rx480/build/bin` (ahí vive `libllama-server-impl.so`; sin él el binario
  muere con `cannot open shared object file`) y el entorno debe venir de `env -u VK_DRIVER_FILES
  -u VK_ICD_FILENAMES` + `MESA_VK_DEVICE_SELECT=1002:67df!`.
- **La `--api-key` del servidor debe coincidir con `HERMES_DELEGATION_API_KEY` del `.env`** cuando el
  servidor es el modelo de `delegate_task`: un descarte mata al subagente con `HTTP 401: Invalid API Key`
  antes de que ejecute ninguna herramienta (el child falla en su propia llamada al modelo, no en el trabajo).
  Tras reiniciar el servidor a mano, verificar con `curl -H "Authorization: Bearer <clave del .env>"
  http://127.0.0.1:8081/v1/models` y con la clave real en `/proc/<pid>/cmdline`.
- **Conflicto de puerto entre unidades de usuario:** `rx480-lfm.service` (LFM2.5-350M) y `rx480-qwen17.service` (Qwen3-1.7B) declaraban ambas `--port 8083`; al reiniciarlas a la vez la segunda muere en bucle con `srv server_run_i: exiting due to HTTP server error`. Reparto vigente: LFM 8083, Qwen3-1.7B 8084. Antes de reiniciar dos unidades llama-server del mismo host, compara sus `--port` con `grep -h port <units>`.
- El build que sirve estas unidades vive en `~/workspace/llama.cpp-rx480`; las rutas de las unidades apuntan ahí directamente (sin symlink). **La unidad en /etc tuvo la ruta vieja `/home/arkantu/llama.cpp-rx480` (203/EXEC) y le faltaba `Environment=LD_LIBRARY_PATH=~/workspace/llama.cpp-rx480/build/bin` (libllama-server-impl.so); ambas corregidas el 27-dic.** La `--api-key` viva es `rx480` (coincide con `RX480_API_KEY` del proxy `rx480-auth-proxy` en :18082, que inyecta el Bearer hacia :8081); si el proceso manual lleva otra clave, el proxy devuelve 401/502 hasta alinearlas.
- `--ngl 99` es inválido (`error: invalid argument: --ngl`): llama-server usa **`-ngl 99`**.
- `--device Vulkan0` es rechazado (`invalid device: Vulkan0`) aunque `--list-devices` lo imprima; con
  un único dispositivo visible por `MESA_VK_DEVICE_SELECT`/`GGML_VK_VISIBLE_DEVICES=0`, **omite `--device`**.
- **`Environment=VK_DRIVER_FILES=` (cadena vacía) rompe la inicialización** y el servidor arranca en
  CPU con `warning: no usable GPU found, --gpu-layers option will be ignored`; usa `UnsetEnvironment=`.
- **La prueba de que el modelo está en GPU no es `/v1/models`: lee
  `cat /sys/bus/pci/devices/0000:2e:00.0/mem_info_vram_used` (~5.3 GB) y una generación real con tool.**
- **`GGML_VK_VISIBLE_DEVICES=0` con `MESA_VK_DEVICE_SELECT=1002:67df!` puede enlazar la iGPU
  Intel (renderD128/card0) en vez de la RX480**: el servidor responde y genera, pero la VRAM de
  la RX480 se queda a ~12 MB y el ritmo cae a CPU. Comprueba el nodo abierto con
  `ls -l /proc/<pid>/fd | grep renderD` (debe ser el de la RX480, card4/renderD130 tras un rebind).
  Arreglo en el script de arranque manual: `MESA_VK_DEVICE_SELECT=1002:67df` (sin `!`) y
  `unset GGML_VK_VISIBLE_DEVICES`.
- `--api-key` es obligatorio y se aplica: `/v1/models` sin bearer da 401.

Auto-carga de `amdgpu` en arranque sin riesgo: unidad oneshot `rx480-amdgpu.service` antes del
servidor, que comprueba vendor/device `0x1002/0x67df` y que **BAR0 (`resource` línea 1) no sea 0**;
solo entonces hace `modprobe amdgpu`. Si BAR0 está a 0 (corte de corriente) no toca nada y el servidor
queda inhibido por `ConditionPathExists` hasta recuperar la tarjeta.

## Seguridad y recuperación (Polaris)

- Un ring timeout / device-lost deja la tarjeta en estado colgado: config space `0xff`, MMIO `0xffffffff`.
  Los resets software (remove, rescan, bind, secondary bus reset, link retrain) **no** la recuperan y
  pueden colgar el host. Hace falta corte de alimentación real o PERST# (OCuLink pin A1).
- **Cuelgue por `decode() failed: Compute error` en lotes largos**: deja la VRAM ANCLADA (p. ej.
  8,2 GB usados sin proceso que la sirva) aunque BAR0 y los nodos DRM sigan vivos. Un arranque manual
  posterior se queda en estado `D` (sleep ininterrumpible) esperando la GPU: no es carga lenta. Distingue
  carga vs cuelgue con `mem_info_vram_used` + estado del proceso (`ps -o stat`); si la VRAM sigue anclada
  tras matar al proceso, recupera con unbind/bind de amdgpu (`echo 0000:2e:00.0 >
  /sys/bus/pci/drivers/amdgpu/unbind` y luego `bind`, con root) o corte de alimentación.
- **`pkexec` falla en turnos sin terminal de control** (resultados de delegación, turnos en background):
  `Error creating textual authentication agent ... /dev/tty: No such device`. Usa `sudo -S` con la
  contraseña o deja la acción para un turno del usuario; no insistas con pkexec en ese contexto.
- No hacer `echo 1 > rescan` con `amdgpu` cargado sobre VRAM `0xffffffff`.
- **No guardar** en el stack modelos 7B+ en la vía Vulkan/LM Studio salvo prueba controlada: provocó
  `ring comp_1.1.0 timeout` → unbind → card/renderD desaparecen → bucle `last message was failed`.
- Todo el detalle de recuperación (cold boot USB4, reprogramación de BARs, PERST#, pinout) en
  `references/hardware-and-recovery.md`; la estabilidad en Pi 5/OCuLink está en el fichero
  `rx480-egpu-stability` de `lm-studio-ops`.

## ROCm sobre USB4 (atomics de KFD)

El túnel USB4 no enruta PCIe atomics (root port TB y puentes ASMedia marcan `AtomicOpsCap: Routing-`),
y KFD descarta la tarjeta: `dmesg` muestra `kfd: skipped device 1002:67df, PCI rejects atomics` y
`/dev/kfd` no abre (`Unable to open /dev/kfd read-write: Invalid argument`). La tarjeta es atómica-capable
(DevCap2 32bit+ 64bit+); lo que falta es el enrutado. Arreglo: parche en `amdgpu_device.c` (rama `else`
de atomics de `amdgpu_device_ip_block_init`) que fuerza `have_atomics_support=true` cuando la raíz no
enruta pero el dispositivo lo soporta:

```c
if (!adev->have_atomics_support && adev->pdev->pcie_cap) {
    u16 devcap2;
    pci_read_config_word(adev->pdev, adev->pdev->pcie_cap + PCI_EXP_DEVCAP2, &devcap2);
    if ((devcap2 & (PCI_EXP_DEVCAP2_ATOMIC_COMP32 | PCI_EXP_DEVCAP2_ATOMIC_COMP64)) ==
        (PCI_EXP_DEVCAP2_ATOMIC_COMP32 | PCI_EXP_DEVCAP2_ATOMIC_COMP64))
        adev->have_atomics_support = true;
}
```

(ojo: `pci_read_config_word` devuelve int y exige puntero a u16; compararlo como valor no compila.)
El árbol parcheado persiste en `/home/arkantu/kernel/linux-7.0.0-61` (tag `Ubuntu-7.0.0-61.61`); en
7.0.0-61 KFD va dentro de amdgpu.ko, así que basta recompilar ese módulo y recargarlo
(`rmmod amdgpu && modprobe amdgpu`) SIN reboot — procedimiento completo en `kernel-build-khazad-dum`.
Verificar: `rocminfo` lista la Ellesmere y `/dev/kfd` abre. Paquetes `rocminfo rocm-smi clinfo` de
Ubuntu (ROCm 10 no lista gfx803 en su matriz — si un runtime lo rechaza, probar
`HSA_OVERRIDE_GFX_VERSION`). Sin parche, la vía ROCm solo funciona con root port PCIe real (OCuLink).

## Pitfalls

- **Desconexión en vivo → procesos en D y reboot.** Si la RX 480 cae con el servicio cargado, los `llama-server` (y cualquier `unbind`/`bind` de `amdgpu` lanzado después) quedan en estado `D` en `dma_fence_wait_any_timeout`; `amdgpu` sigue con refcount >0 y sin device ligado, así que ni matando procesos ni rebindeando se desatasca: solo reinicio del host. Y como la tarjeta no se re-enumera al reiniciar en caliente (bug warm-boot de Polaris; `lspci` sin `1002:67df`, ni puentes ASMedia), tras el reboot hace falta igualmente **corte de corriente real a la caja** antes de que vuelva a aparecer.
- **Las unidades de usuario no comprueban la GPU.** `rx480-lfm` y `rx480-qwen4b` (systemd --user) arrancan aunque la RX 480 no esté enumerada y Vulkan se va a la **iGPU Intel Xe** (log Mesa: `Support for this platform is experimental with Xe KMD`); responden :8083/:8081 pero en el hardware equivocado. Antes de fiarse del servicio, comprobar `lspci -Dnn | grep 1002:67df` y `mem_info_vram_used`; si la GPU no está, parar esas unidades.
- `amdgpu` está en blacklist en Khazad-dum: cargarlo a mano (`modprobe amdgpu`) tras verificar que no está. Para que sea automático y seguro en arranques limpios, usa la unidad `rx480-amdgpu.service` descrita arriba (solo hace modprobe si BAR0 es válida).
- `lspci -vv` sobre la tarjeta miente sobre el enlace; el root port/bridge es la fuente fiable.
- La fuente de corriente de la caja: la V100 (250 W) y la RX 480 (150 W) por USB4 no se alimentan igual;
  un dock que no da potencia suficiente provoca justo el fallo de init.
- `radv_device_coherent_memory=true` no añade `VK_AMD_device_coherent_memory` en Polaris: no pierdas tiempo.
- RS Vulkan sin `radv_enable_float16_gfx8`: `missing shaderFloat16` al init.
