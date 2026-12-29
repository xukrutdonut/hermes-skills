# Mistral 5 (NemoChonk) en NInfer-all (WaveCut) — datos verificados 2026-12-21

NemoChonk = familia Mistral 5 (co-entrenada Mistral + NVIDIA, Nemotron Coalition):
**Nano** = 95.2B-A7B (6.7B activos, multimodal texto+imagen, 1M ctx, Tekken v15, encoder Pixtral, drafter MTP);
**Flash** = 422B-A24B.

Artefactos `.ninfer` (formato NInfer v4, `ninferall-v4`), requieren **NInfer-all ≥ 2026-12-18.7**
(no el fork jimmymax 1.7.x ni ashalliants):

| Repo HF | Fichero | Tamaño | sha256 |
|---|---|---|---|
| `WaveCut/NemoChonk-Nano-95B-A7B-Preview-MXFP4-NInfer-all` | `...-Preview-MXFP4-ninferall-v4.ninfer` | 61.11 GB (57.79 GiB) | `338618b4d8ea0ba27971d6a056d34973370f1146a64d50aefc6ea2430c1f4792` |
| `WaveCut/NemoChonk-Nano-95B-A7B-Uncensored-MXFP4-NInfer-all` | `...-Uncensored-MXFP4-ninferall-v4.ninfer` | 62.05 GB | `422921fb92b3b5a503e3c1cfc324b2b9fa37e14d23fab6655e386fec25562e25` |
| `WaveCut/NemoChonk-Flash-422B-A24B-Preview-Uncensored-MXFP4-NInfer-all` (única versión Flash en NInfer) | `...-ninferall-v4.ninfer` | 253.4 GB | `3cd4ed1ba4a45001e0b83faccfa7aace67e5697f291549bab315767541c8ed43` |

- **Nano cabe en Khazad-dum (91 GB RAM)**: `--expert-residency host` → ~6.3 GiB fijos en la V100 +
  44.6 GiB de expertos en RAM pinnada; con menos RAM, `--expert-residency disk`. Hay que parar
  `ninfer-v100` antes de la prueba (VRAM y RAM).
- **Flash NO cabe** en 91 GB: el README pide ~210 GiB de host para `host`; solo quedaría `disk`
  (no probado, y el modelo es abliterado).
- Descarga por aria2c (`-c -x8 -s8 --async-dns=false ...`) desde `resolve/main/`; el CDN es xet-bridge.
  Verificar sha256 contra el LFS sha del API (`?blobs=true`) al terminar.
- **RustingStrata ≥ 1.8.7 sí sirve Nano (arch `nemochonk`)**, 1.8.4 no: chat, tools, `[THINK]`→
  `reasoning_content`, texto solo y sin MTP. En CUDA **el GGUF MXFP4 no carga** (sin kernels MXFP4:
  solo Vulkan/HIP/CPU); usar el GGUF de unsloth (`UD-IQ2_XXS` 26,8 GB, `UD-Q2_K_XL` 38,3 GB,
  `UD-IQ3_XXS` 41,4 GB, Q3/Q4_K_XL ~50+ GB), con expertos que no quepan a CPU. Detalle en
  `rustingstrata-v100-ops`.
- **Por qué `--expert-residency host` tira de CPU**: Nano MXFP4 pesa 53,8 GiB de pesos (100,9 B
  params) y la V100 tiene 32 GiB → solo 6,07 GiB (densos) caben en GPU; los expertos van a RAM
  fijada (~57 GB RSS) y el CPU hace gather/copia y parte del cálculo. No hay opción "todo GPU" ni
  descargando qwen4; alternativas `--expert-residency disk` (mmap, libera RAM, más lento) y
  `--expert-dma-share 0` (CPU todo: 47,7 vs 45,2 auto, y 21,3 con 1 = GPU todo). Con agente largo
  en Hermes esto pinta ~16 hilos de CPU y puede dar tirones en el escritorio mientras genera.
- Docs del autor: `https://iamwavecut.github.io/ninfer-all/docs/mistral5.html`.
- **Tool calls y `--structured-output` (clave para Hermes)**: el template v15 emite
  `[TOOL_CALLS]NAME[ARGS]{json}` sin ids. Sin `--structured-output`, el servidor acepta tools
  `strict` como no estrictas y **rechaza `response_format` con HTTP 400
  `response_format_not_supported`** (rompe el generador de títulos de Hermes); además, un JSON de
  argumentos mal formado (p. ej. Nano cerrando el objeto de tarea antes de `output_schema` en
  `delegate_task`) queda en `content` como texto con `WARN req#N tool markup returned as text |
  malformed structure` — para Hermes es un turno sin tool_calls. Con `--structured-output` los
  args estrictos y el response format se fuerzan con gramática XGrammar. Coste: reserva un plano
  de máscaras por posición de draft/lane y añade una etapa de gramática en host por ronda (la
  especulación se desactiva sola si la máscara tarda >4 ms). Activarlo en el proceso servidor
  (no se puede cambiar sin reiniciar `ninfer-v100`).
- **Auxiliares de Hermes en Mistral Nano**: con `auxiliary.compression.provider: auto` y sin
  `auxiliary.title_generation` explícito, ambos van al modelo principal → título falla con 400 y
  la compresión arranca con `thinking template default`, sin tope de salida (vistos 7.859 tokens
  de salida / 148 s de generación) mientras ocupa el único slot y 14 hilos de CPU. Enrutar
  título/compresión a otro modelo (RX480 `:8081` `qwen3-4b-rx480` respeta `json_schema`; Bearer
  = `HERMES_DELEGATION_API_KEY`) o fijar `auxiliary.<task>.reasoning_effort: none`; el 4B es
  dudoso para comprimir contextos largos.
- **Diagnóstico de CPU**: la línea de arranque del motor `Mistral 5: missing experts split between
  copies and N threads (by measured speeds)` y `top -H -p <pid>` muestran los hilos de CPU que
  calculan expertos (visto 14 hilos al 90-100 %). El reparto depende de la banda real del bus:
  comprobar `/sys/bus/pci/devices/<bdf>/current_link_width` vs `max_link_width` (en Khazad-dum
  la V100 negocia **Gen3 x4** con máx x16 —techo de la base OCuLink— y además `power.draw`/limite
  120 W vs default 250 W y ECC activo ~12 % de banda) → con x4 el CPU hace gran parte de los misses y el decode cae a
  45-60 tok/s a 49k frente a 64-80 tok/s de la V100 SXM2 300 W del autor. Palancas: `--expert-cpu-threads N`
  (menos CPU, más lento) o `--expert-dma-share 1` (GPU copia todo; bench 30,7/21,3 tok/s). En la
  misma V100 el qwen4-35b-a3b en device da ~90-130 tok/s sin quemar CPU: usar Nano solo si se
  acepta el coste.
- **Límite de potencia y thermal-guard**: el cap de 120-130 W no lo pone nvidia-smi a mano sino
  `/opt/v100-fan/thermal-guard.py` (`v100-thermal-guard.service`: arranque → `nvidia-smi -pm 1 -pl
  <PL_NORMAL>`; `PL_HOT` si temp ≥78 °C o throttle). El ventilador de la RPi `.101`
  (`/opt/v100-fan/fanctl.py`, `/run/v100-fan/state.json`) es lazo cerrado con objetivo ~75 °C y la
  curva ARCTIC invertida (duty alto = más lento); `DUTY_MIN` suele dejarlo a ~20-25 % en reposo.
  **No subir `-pl` al máximo (250 W) sin prever recuperación física**: en esta V100 por OCuLink,
  subir a 250 W coincidió con `Xid 79: GPU has fallen off the bus` en `expert_delivery.cu` al
  arrancar la primera petición de Nano; después `lspci` sigue viendo la tarjeta pero con `Unknown
  header type 7f`, `nvidia-smi --gpu-reset` no encuentra la GPU y el SBR+rescan de
  `v100-recover.py` (rama OCuLink) no la revive — hace falta corte real de corriente/reboot con
  apagado. Si se revierte, devolver `PL_NORMAL`/`PL_HOT` a 130/120 y reiniciar el guard.

## Bench V100 (ninfer-all 2026-12-19.9, 2026-12-21, greedy, cache 0, 1 petición)

- **Nano 95B-A7B host experts** (`--expert-residency host --max-context 32768`): carga 193-225 s,
  VRAM 31,97 GiB (de 32,8; al borde). Prompt corto 55 tok: TTFT 2,2-2,3 s (prefill 24-26 tok/s,
  dominado por transferencia de expertos), decode 46 tok/s. Prompt 12,55k tok: TTFT 8,9-9,3 s,
  prefill 1.350-1.410 tok/s, decode 40-41 tok/s. MTP 2 drafts: aceptación 44-52% pero sin ganancia
  medible (46,9 vs 45,9; 39,5 vs 41,4) → `--spec none` vale igual. `--no-thinking` = low effort y
  **sigue razonando** (214/320 tokens de reasoning en prompt corto).
- **Muse Glimmer 1.5 30B NVFP4** (`--vision --max-context 32768 --no-thinking`): carga 45-48 s,
  VRAM 19,4 GiB (nospec) / 21,4 (dflash2). Decode **14-15 tok/s** (Volta no tiene tensor cores FP4,
  ruta W4A16); prefill 350-600 tok/s (largo 13,2k: TTFT 22,2 s, 596 tok/s). DFlash2 (7 drafts +
  lookup 8) empeora: aceptación 6,4-13,1% y decode 13,5/17,9 vs 15,2/14,1 sin draft → no usarlo en
  V100. `--no-thinking` sí deja 0 reasoning.
- Referencia misma sonda, Qwen4-35B-A3B Q4_K_M device/mtp3 en producción: corto 233 tok/s prefill /
  97,6 tok/s decode; 13,5k tok: TTFT 7,5 s, 1.820 tok/s prefill, 99,9 tok/s decode.
- Resumen y JSONL en `~/modelos-local/ninfer/bench-mistral5-muse-2026-12-21.{md,jsonl}`.
- Pitfall: un artefacto con nombre hash (`7bfb001b...`) descargado con aria2c hay que renombrarlo a
  su nombre canonico antes de lanzar; si no: `open: No such file or directory` (el motor no busca por
  hash).

## Config optima y expectativas del autor (docs mistral5, verificado 2026-12-21)

- **Referencia del autor en V100 SXM2 32 GB (300 W), release 2026-12-19.10, ctx 65.536, Nano RAM**:
  prompt 4.096 tok → 1,69k tok/s prefill, 64,8 tok/s decode sin drafts y **78,7 con MTP 2**; 64.000
  tok → 2,61k prefill, 63,7 sin drafts / 80,4 con MTP 2. Con `--expert-residency disk` cae a ~52.
  Si un bench en esta V100 PCIe da 40-47, sospechar primero de **versión de motor** (19.9 no trae el
  cambio de caché E4M3 de 19.10 que sube prefill en V100: 1.920→2.610 tok/s a 64k con `--kv-dtype fp8`
  frente a bf16), luego tarjeta PCIe 250 W y ECC activo (~12% de banda). Actualizar a la última
  release (`ninfer-all-2026-12-21.1` o superior, paquete `ninfer-linux-x64-cuda12.9-sm60-61-70-75-80-86-89`)
  antes de optimizar flags.
- **KV de Nano en host es fp8 (E4M3) por defecto**: 656 B/posición/capa (bf16: 1.280). Formatos más
  pequeños para dejar más VRAM a la caché de expertos: `rk8v4` (mejor equilibrio), `rk4v4`/`nvfp4`
  (más contexto, ~13% menos decode a 32K) o sellados `sk4v4/sk4v2/sk2v2`.
- **`--vision` con expertos en RAM**: la residencia por defecto es `overlay` (encoder Pixtral de 3,05 GiB
  en RAM host en paso por 2 slots de 104 MiB en GPU). `--vision-residency resident` se come 3 GiB de
  VRAM; si solo se va a usar texto, **no pasar `--vision`** y esa VRAM va a la caché de expertos.
- **`--memory-plan`** (`ninfer-serve MODEL [flags] --memory-plan`): imprime pesos/estado/caché/RAM
  pinneada y sale con 0/1 sin cargar pesos completos ni abrir puerto — usar antes de barrer configs
  (requiere `ninfer-v100` parado igualmente, porque mide VRAM libre).
- Otras palancas: `--expert-cache-mib N` (auto por defecto), `--expert-host-mib`/`--expert-locked-mib`,
  `--expert-dma-share auto|0|1` (auto reparte misses entre CPU y GPU; 0 = CPU calcula elegibles),
  `--expert-cpu-threads` (default = núcleos), `--prefill-chunk`, `--spec mtp --draft-tokens 2` +
  `--lookup-ngram 8`.
- Muse Glimmer (para referencia): con expertos device en NVFP4 y V100 sin tensor cores FP4 no hay nada
  que tunear; su config del autor es `--config configs/muse-glimmer.ini` (max-context 131072, vision).

## Resultados del barrido con 2026-12-21.1 (2026-12-21, V100)

- Motor `ninfer-all-2026-12-21.1` (7de0de8, paquete sm60-89 818 MB, sha `f81d188f…605dce3`).
- **Mejor config Nano**: `--expert-residency host --max-context 32768 --no-thinking --spec mtp
  --draft-tokens 2 --max-concurrency 1` (sin `--vision`) → 53,3 tok/s short (320 tok), 50,0 arith,
  45,2 a 12,5k; prefill 1,36k. +13 % sobre 19.9 (46,9/39,5), MTP 2 → +17 % sobre nospec.
  Peores: `--spec none` 45,6/39,7; `--draft-tokens 3` 44,3 (aceptación 30 %); `--max-context 65536`
  50,2/43,3; `--expert-dma-share 0` long 47,7 pero short 48,5; `--expert-dma-share 1` desastroso
  (30,7/21,3); `--expert-cache-adaptive` **no arranca** con host+MTP. Carga 156-163 s, VRAM 31,98 GiB.
- **Qwen4 con 21.1** (flags de producción, MTP 3): short 203 ms/410 tok/s prefill/95,3 decode;
  13,5k 2,11k prefill/99,2; 90,6k 1,95k/84,6. `--spec none`: 2,23k y 2,10k prefill. vs build 12-13
  (1,82k a 13,5k, TTFT 340 ms): 21.1 +16 % prefill a 13k, TTFT menor, decode empata. Producción
  `ninfer-v100` NO se tocó (sigue en 12-13).
- **Nano en Hermes (router)**: `ninfer-v100.service` arranca `ninfer-serve` en modo router
  (`--models-preset ~/modelos-local/ninfer/ninfer-router.ini --models-max 1`) con `[qwen4-35b-a3b]`
  y `[mistral5-nano]` (ctx 65536, mínimo de Hermes; en bench ctx 65536 rinde ~6% menos). Pedir
  `mistral5-nano` sin router (motor con `--model-id qwen4-35b-a3b`) da `HTTP 404 model 'mistral5-nano'
  not found`: el picker lo lista (alias + `providers.ninfer-v100.models`) pero el motor solo sirve un
  id por proceso. El swap ocurre dentro de la petición: qwen4 ~57 s, Nano ~2m38s. La unidad
  `ninfer-mistral5-nano.service` (mismo :8090, `Conflicts=`) queda deshabilitada como alternativa
  manual. `no-thinking` en la sección de Nano lo ignora el template de Mistral (sigue emitiendo
  reasoning). Editar el alias con `hermes config set 'model.aliases.mistral5-nano' '<json>'`
  (write_file/patch sobre config.yaml los rechaza).
- **Muse Glimmer borrado** (19,3 GB) el 2026-12-21. Bench en GitHub `xukrutdonut/v100-benchmarks` →
  `mistral5-nano-muse/` (+ `optimizacion-2026-12-21.md`).
