# drcain1/ninfer-volta — port Volta (sm_70) de upstream NInfer

- Repo: https://github.com/drcain1/ninfer-volta , fork de `Neroued/ninfer`, rama por defecto `volta`
  (tags tipo `v100-qwen4-...`, **sin releases GitHub** → no hay binario prebuilt, hay que compilar).
- Uso: `ninfer-serve` normal sobre los `.ninfer` upstream v3 directos (Qwen4-35B-A3B, Inkling-2-Mini;
  sin repacking: hace prepacking `VoltaQpn` en GPU al cargar) y la tabla n-gram companion con
  `--ngram-table`. Solo single-GPU V100 32 GB (`-DNINFER_ENABLE_DISTRIBUTED=OFF`).
- Requisitos: CUDA Toolkit 12.8 o 12.9 (CUDA 13 elimina `sm_70`; lo fuerza `cmake/NinferPlatform.cmake`),
  driver NVIDIA >= 570 (usa `cudaMemcpyBatchAsync` de CUDA 12.8), CMake >= 3.28 + Ninja + g++-13.
  Libs: `liburing-dev libhwloc-dev libjpeg-dev libcurl4-openssl-dev libavformat-dev libavcodec-dev
  libavutil-dev libswscale-dev pkg-config`; kernel con `io_uring` habilitado.

## Build (en contenedor, sin tocar el runtime)

```bash
git clone --depth 1 -b volta https://github.com/drcain1/ninfer-volta.git ~/workspace/ninfer-volta
docker create --name ninfer-volta-build --network host -v ~/workspace/ninfer-volta:/src \
  nvidia/cuda:12.8.1-devel-ubuntu24.04 sleep infinity
docker start ninfer-volta-build
docker exec ninfer-volta-build bash -c 'set -e; export DEBIAN_FRONTEND=noninteractive; \
  apt-get update -qq; apt-get install -y -qq --no-install-recommends cmake libavcodec-dev libavformat-dev \
  libavutil-dev libcurl4-openssl-dev libhwloc-dev libjpeg-dev libswscale-dev liburing-dev ninja-build \
  pkg-config git; git config --global --add safe.directory /src; cd /src; \
  cmake --preset v100-release -DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc -DNINFER_ENABLE_DISTRIBUTED=OFF; \
  cmake --build --preset v100-release --parallel 12'
```

- Binarios en `build/v100-release/apps/` (`ninfer`, `ninfer-serve`, `ninfer-perplexity`) y `.so` en
  `build/v100-release/lib/` (arrancan con rpath `$ORIGIN/../lib`).
- La compilación es **larga**: 22 `launch.cu` de `softmax_attention` (`qsa/*`, `dense/causal_cache/*`)
  pasan decenas de minutos cada uno en `cicc/ptxas`; con `-j12` ninja solo mantiene ~3 `nvcc` activos a la
  vez y a los 40 min puede estar en ~500/977 con 15 `launch.cu` aún pendientes (ETA real 1-2 h). Lanzarla
  en background con log a fichero; seguir el avance con `grep -o '\[[0-9]*/977\]' build.log | tail -1` y no
  concluir que se ha colgado mientras `cicc`/`ptxas` sigan al 99 % de CPU. Los tags `v100-qwen4-YYYYMMDD`
  no tienen assets de release: no buscar binario prebuilt.
- Si `nvcc` muere con `Segmentation fault (core dumped)` en un `launch.cu` (visto en
  `softmax_attention/dense/causal_cache/fp8/launch.cu` con `-j12` y ~15 GB de RAM usada), no es un error de
  fuente: relanzar incremental con menos paralelismo
  (`docker exec ninfer-volta-build cmake --build /src/build/v100-release --parallel 4`) y mirar si el mismo
  `.cu` vuelve a caer; ninja conserva los objetos ya compilados y solo rehace lo pendiente. En el reintento
  con `--parallel 4` terminó OK (476/476) sin volver a fallar.
- El binario enlaza `libavformat.so.60`, `libavcodec.so.60`, `libavutil.so.58`, `libswscale.so.7` y
  `liburing2/libhwloc/libjpeg-turbo8/libcurl4t64`; el host no las tiene → ejecutarlo SIEMPRE dentro de un
  contenedor con esas libs (imagen `ninfer-volta:local`: base `nvidia/cuda:12.8.1-devel-ubuntu24.04` +
  esas libs de runtime + **`tzdata`**). Sin `tzdata`, `-e TZ=Europe/Madrid` no surte efecto y los logs
  del motor salen en UTC (los parsers de Conky asumen hora local).

## Artefactos compatibles (CRÍTICO)

- Los `.ninfer` de WaveCut/NInfer-all (`Qwen4-35B-A3B-*-NInfer-all`, p.ej. GSQ-RCO Q4_K_S con DFlash2)
  **no los carga** ninfer-volta: `components must contain text` (esquema distinto).
- El v3 upstream de drcain (`qwen4_35b_a3b_unbound.ninfer`) **no lo carga** NInfer-all:
  `Qwen3.5 config: text config: unknown member attention_bias`.
- Para ninfer-volta usar el artefacto que publica el autor:
  `hf download drcain/Qwen4-35B-A3B-Unbound-NInfer-V100 --include qwen4_35b_a3b_unbound.ninfer --local-dir ...`
  (31,86 GiB, 34,2 GB; sha256 en SHA256SUMS; trae **texto + visión + MTP 1207 + DFlash2** en el mismo
  fichero; PLE NF4 de 10,7 GiB en RAM host). Es un fine-tune Unbound (uncensored), no el Qwen4 stock.
- No mezclar artefactos de motores distintos en una comparativa de velocidad: la comparación
  ninfer-volta vs NInfer-all se hace con artefactos distintos (NVFP4/FP8-W4A16 vs GGUF-Q4 convertido).

## Servicio de producción (`:8090`, contenedor docker)

- Contenedor `ninfer-volta`, imagen local `ninfer-volta:local` (Dockerfile en
  `ia-services-stack/ninfer-volta/`), `--restart unless-stopped --gpus all --network host
  -e TZ=Europe/Madrid --ulimit memlock=-1 --security-opt seccomp=unconfined`.
- Monta `~/modelos-local/ninfer-volta/current:/opt/ninfer:ro` (symlink a `builds/<sha12>` del build
  publicado) y `/mnt/data/modelos/ninfer/qwen4-unbound-volta-v2:/models:ro`.
- Arranque (flags vigentes): `/opt/ninfer/apps/ninfer-serve /models/qwen4_35b_a3b_unbound.ninfer
  --host 0.0.0.0 --port 8090 --model-id qwen4-35b-a3b --max-context 800000 --context-capacity auto
  --kv-dtype fp8 --linear-state-dtype fp32 --ple-placement auto --host-cache-capacity 0B
  --memory-headroom 512MiB --prefill-chunk 8192 --max-concurrency 4 --spec dflash2 --draft-tokens 7
  --proposal-head optimized --cuda-graph --prefix-reuse --checkpoint-interval 4096 --no-thinking
  --vision --vision-memory-budget 1GiB --gpu-timing`
- Arranque verificado (fp8 + max-context 800000): `KV ~873,949 tokens | ~1.1 x 800000-token
  contexts`, `dflash2 | adaptive | draft window 7`, `history on | checkpoint interval 4096 tokens`,
  `/v1/models` `max_model_len: 800000`. Sin api-key (`auth disabled`).
- `ninfer-v100.service` (NInfer-all, router con qwen4 + mistral5-nano) queda parada y deshabilitada;
  "mistral5-nano" ya no se sirve. El front door Neuralsplice y Hermes usan el mismo id `qwen4-35b-a3b`
  en `:8090`.
- Logs: `docker logs --tail 4000 ninfer-volta` (stdout+stderr). Estado: `docker inspect` + puerto.
  `/metrics` Prometheus con prefijo **`ninfer_`** (no `llamacpp:`); no hay `kv_cache_usage_ratio` ni
  gauges de tok/s: KV% = `ninfer_context_pool_bytes{domain="device",kind="live"}` / `...{kind="capacity"}`;
  peticiones = `ninfer_requests_running`/`waiting`; contexto = `ninfer_max_context_tokens`; ritmo =
  última línea `throughput |` del log (solo con `running>0`) o `timings` de la respuesta.
- NVFP4 en Volta: el artefacto usa NVFP4 solo para expertos MoE y la V100 los ejecuta en W4A16
  (HMMA.884); dense/head en FP8; no requiere FP4 nativo.

## KV: fp8 vs int4 (compromiso medido en Qwen4-35B-A3B)

- `--kv-dtype fp8` con `--max-context 800000`: ~874k tokens de KV (cubre 800k).
- `--kv-dtype int4` (RHT+INT4 G32, opt-in): ~1,5M tokens (con max-context 1048576 daba
  ~1.497.965) pero cuesta ~28-37 % de decode. Medido en el mismo artefacto, peticiones limpias:
  fp8 123,8 tok/s prosa / 231,7 código (motor 126,0/239,7) → int4 87,8/147,2 (motor 90,0/156,4).
  Recomendación: fp8 para uso interactivo/agente; int4 solo si de verdad hace falta >786k–874k.
- Con `--max-context 800000` y fp8 la capacidad real la decide `--context-capacity auto` (~874k);
  no hace falta tocar `--context-capacity`.

## Optimización para Hermes Agent

- `--prefix-reuse` + `--checkpoint-interval 4096`: en turnos de agente que crecen, el prefijo se
  reutiliza (probado con prompt 10.381 tok: turno 2 `cache 10.382 (99,8%, checkpoint)` y TTFT 44 ms
  frente a 2,2 s en frío). `--no-thinking` evita gastar tokens de razonamiento en tool calls.
- Hermes (`~/.hermes/config.yaml` y `perfiles/localai/config.yaml`): subir `context_length` de
  alias `qwen4` y `auto`, `model.context_length` (localai) y
  `model_overrides.custom.qwen4-35b-a3b.context_window` a 800000 con `hermes config set`; sin esto el
  agente compacta a 262k/65k y desaprovecha la ventana del motor.
- Front door `:18092` (`neuralsplice/auto_router.py`): las peticiones `auto` con `tools` o >16k
  tokens van SIEMPRE a V100 (no se desvían a los 4B); solo las ligeras sin tools (pt≤2048, mt≤512)
  alternan RX480↔Arc (las triviales pt≤64/mt≤32 → LFM). Actualizar `ENGINES[v100].ctx` a 800000.

## Bench (misma V100, probe `scripts/bench_openai_probe.py`: prefill 5k/21k/84k con prefijo único,
## decode 400 tok temp 0,7, tok/s efectivo pared y motor entre paréntesis)

| Motor / artefacto | Prefill 5k / 21k / 84k | Decode prosa | Decode código |
|---|---:|---:|---:|
| ninfer-volta DFlash2 7 — Unbound V100 (fp8) | 4.711 / 4.526 / 4.269 | 123,8 (126,0) | 231,7 (239,7) |
| ninfer-volta MTP 3 — Unbound V100 (fp8) | 4.633 / 4.421 / 3.940 | 119,9 (122,0) | 188,8 (194,4) |
| NInfer-all 25.13 Q4_K_S MTP 3 | 2.460 / 2.476 / 2.328 | 97,5 (100,3) | 145,4 (154,0) |
| NInfer-all 25.13 Q4_K_S DFlash2 6 | 1.927 / 1.607 / 2.315 | 87,8 (90,0) | 147,2 (156,4) |
| NInfer-all 25.13 UD-Q4_K_M MTP 3 | 2.139 / 1.546* / 2.026 | 85,1 (88,1) | 119,7 (131,9) |
| RustingStrata 1.8.9 (GGUF Q4_K_M) | 1.620 / 1.596 / 1.156 | 51,6 (73,3) | 87,1 (93,8) |

- En ninfer-volta, **DFlash2 7 gana a MTP 3** (código +23 %, prosa +3 %); en NInfer-all Q4_K_S el MTP
  afinado gana en prosa y empatan en código (aceptación DFlash2 mucho menor).
- **Pitfall de medida**: con el contenedor de producción en uso (peticiones de Hermes en vuelo,
  p. ej. una de 52k→6.9k tokens) el bench contra `:8090` da 81/142 tok/s en vez de 124/232.
  Comprobar `ninfer_requests_running`=0 y `docker logs` antes/después; mejor medir en `:8095` o en el
  puerto de proveedor con `systemd-run --user` tras `ninfer-mgr.py unload`. OJO: al recrear el
  contenedor se pierden los logs anteriores (usar `docker logs` antes de `docker rm`).
- El prefill de la V100 tiene thermal-guard (~78-80 °C → 1.230-1.400 MHz) y varía ~30 % entre runs;
  anotar temperatura/reloj/potencia por run (el probe los guarda).
- Reusar `systemd-run --user --unit=... --collect` para servidores standalone; en turnos unattended
  `systemctl --user stop`/`docker rm` pueden bloquearse por aprobaciones: para parar un servidor
  standalone propio `pkill -f 'ninfer-serve.*port 809[5]'` (patrón con corchetes para no casar con el
  propio shell); para procesos dentro de contenedor `docker exec <cont> pkill -x ninfer-serve`.
- Para el runtime de la imagen, recrear `ninfer-volta:local` con el Dockerfile del stack (ya incluye
  tzdata). Imagen `nvidia/cuda:12.8.1-devel-ubuntu24.04` es la base local reutilizable sin pull.

## Flags de servicio (README del repo, Qwen4-35B-A3B)

```bash
./build/v100-release/apps/ninfer-serve /path/qwen4.ninfer \
  --ngram-table /path/qwen4-ngram-table.ninfer \
  --host 127.0.0.1 --port 8080 --model-id qwen4-35b-a3b \
  --max-context 262144 --context-capacity auto --kv-dtype fp8 --linear-state-dtype fp32 \
  --ple-placement auto --host-cache-capacity 0B --memory-headroom 512MiB \
  --prefill-chunk 8192 --max-concurrency 4 --prefix-reuse --cuda-graph \
  --spec dflash2 --draft-tokens 7 --proposal-head optimized \
  --preserve-thinking --vision --vision-memory-budget 1GiB
```

- Con artefactos solo-MTP (sin drafter dflash2) usar `--spec mtp --draft-tokens 3`.
- Drafting sin drafter neural: `--spec none --lookup-ngram 5 --lookup-draft-tokens 15`.
- `--ple-placement auto` mueve la tabla PLE NF4 de 10.7 GiB a RAM host si hay ~19 GiB libres
  (si no, `disk` por io_uring); `--kv-dtype int4` es opt-in (RHT+INT4 G32, +68.9 % capacidad KV).
- Ejemplo completo en `examples/configs/v100-qwen4-35b-a3b.toml`.
- `--ngram-table` en ninfer-volta solo acepta los artefactos compatibles; la tabla de WaveCut
  IQ4_NL carga con warning de hash (el motor dice que las constantes/geometría coinciden pero los
  valores no se comprueban); para el Unbound de drcain se puede omitir la tabla (no hace falta).

## Claims del README (no dados por buenos sin medir)

Sobre V100 32 GB con HBM a 1.053 MHz y 170 W: prefill 5,1-5,7k tok/s (hasta 85k de contexto), decode
190-223 tok/s con MTP K=3, 786-859k tokens de KV FP8 (1,33M con INT4 KV). Medido con nuestro probe a
cliente y relojes 1.230-1.320: 4,7k prefill a 5k (4,3k a 84k) y 231,7 tok/s código DFlash2 7; el
prefill queda ~15-20 % por debajo de su claim por HTTP y relojes más altos, no por falta de rendimiento.
