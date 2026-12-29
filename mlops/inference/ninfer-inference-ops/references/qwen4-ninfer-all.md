# Qwen4-35B-A3B en NInfer: artefactos v3 + NInfer-all (obligatorio)

Los artefactos NInfer **v3** de Qwen4 (p.ej. `WaveCut/Qwen4-35B-A3B-UD-Q4_K_M-NInfer-v3`,
23,1 GiB un solo fichero, o los de `neroued`/`WaveCut`/`ZombieYU`/`OnileIT` para otras quants)
los **rechaza el ninfer de ashalliants/ninfer-3090**: "Stock NInfer builds refuse this file".
La familia `qwen4` y los formatos `gguf_*` del artefacto existen SOLO en
[NInfer-all](https://github.com/iamwavecut/ninfer-all) (rama master de iamwavecut). No pierdas
tiempo probando el artefacto Qwen4 con el motor v100 de ashalliants que ya tengas descargado.

## MOTORES que cargan Qwen4 — ashalliants v0.23.0 YA LO HACE (03-dic, cambia lo de abajo)

- **Los builds ashalliants/ninfer-3090 anteriores a `v0.23.0` (03-dic) rechazan Qwen4** con
  "Stock NInfer builds refuse this file": la familia `qwen4`/`gguf_*` solo existía en
  [NInfer-all](https://github.com/iamwavecut/ninfer-all) (rama master de iamwavecut, commit
  `e626020593`). PERO **v0.23.0 ya carga Qwen4-27B y Qwen4-35B-A3B** (`qwen4exp`) leyendo la
  geometría de la metadata GGUF (PR #707), validado en la V100 con checkpoints sintéticos
  (top-1 12/12 y 11/12 vs FP64, MTP bit-exact). O sea: con el motor correcto ya NO hace falta
  NInfer-all para Qwen4.
- Para la V100 (Volta sm_70): asset `ninfer-v100-linux-x64-<ver>.tar.gz` es el build sm_70
  (los `rtx3090`/sm_86 no arrancan en V100). El v100-0.23.0 va extraído en
  `/mnt/data/modelos/ninfer/ashalliants/ninfer-v100-linux-x64-0.23.0-rtx3090/` (`ninfer-serve`,
  `ninfer_bench`, `run-v100.sh`). NInfer-all sm70 sigue siendo la vía alternativa desde el
  commit `e626020593` (asset `.001`/`.002`: `cat a.001 a.002 > a.tar.gz` antes de `tar -xzf`;
  CUDA 12.9 incluye Volta, el cuda13.4 es sm75+ y no arranca en V100).

## RELEASE 0.23.0 ≠ master: el release CARGA Qwen4, master lo AFINA (05-dic)

El tar.gz de release `v0.23.0` solo lee y ejecuta Qwen4 correctamente (validado con checkpoints
sintéticos). **Las optimizaciones de VELOCIDAD Qwen4 para la V100 no están en el release: viven en
`master`, merged tras publicar (ej. PR #727 feat/qwen4-lanes, 05-dic):** lanes de etiquetado por
lotes (hasta 8), `--prefill-batch-tokens`, `--prefill-chunk`, GEMMs de expertos en tensor cores
sm_70. En la V100, Qwen4-35B Q4_K_XL MTP2 con esos flags pasa de 3.33 a **6.83-6.96 req/s** en un
job de etiquetado (160 requests, 190-tok instrucción + ítem 150-palabra, greedy) — a la par del
Qwen3.6-35B (6.67). Para servir Qwen4 RÁPIDO en la V100: **compilar `master`, no usar el release**
— con el tar.gz te quedas en "carga sin afinar". Comprobar `git log origin/master` por PRs Qwen4
posteriores al tag del release antes de decidir qué binario desplegar.

## Artefactos Qwen4 (WaveCut, formato v3)

- `Qwen4-35B-A3B-UD-Q4_K_M-ninfer-v3.ninfer` (24,81 GB en disco / 23,11 GiB): incluye torre de
  visión (mmproj BF16), bloque MTP y proposal head (131072 filas Q8_0 del output head).
- La tabla n-gram de 20B va en artefacto SEPARADO:
  `WaveCut/Qwen4-35B-A3B-ngram-table-NInfer-v3` (IQ4_NL 11,52 GB, o Q8_0 21,76 GB). El `.ninfer`
  nombra su tabla por hash constants; el engine lee la tabla del mismo repo o cualquiera con los
  mismos hash constants y geometría — colocar modelo y tabla en el mismo dir de modelos y dejar
  que el serve la localice.
- El artefacto conserva los bloques ggml del GGUF byte a byte (salvo las matrices de
  hiper-conexión del bloque MTP, re-cuantizadas a Q8_0) — el engine los multiplica in-place.

## Runtime y lanzamiento

- Dependencias: runtime CUDA 12.8 + cuBLAS, FFmpeg 6 (`libavformat60 libavcodec60 libavutil58
  libswscale7`), `libcurl`, `libzstd`. El Dockerfile del stage de ashalliants es la receta:
  `FROM nvidia/cuda:12.8.1-devel-ubuntu24.04` + apt de esos paquetes + `COPY bin/ /opt/ninfer/`.
- Entrada: `run-v100.sh <model>` (V100, escucha en 0.0.0.0:8080) o `run.sh` con
  `NINFER_MODEL=<ruta artefacto>`; perfiles fijos en `profiles/*.json` vía `--config`; knobs por
  env (`NINFER_KV_DTYPE`, `NINFER_SPEC`, `NINFER_MAX_CONTEXT`...). `ninfer-serve --help` documenta
  cada flag. `NINFER_NGRAM_VOLUME` es solo para qwen4exp/Flash-Next (refused para otros modelos).
- `ninfer-serve` sin las libs FFmpeg falla al arrancar con
  `error while loading shared libraries: libavformat.so.60` — es setup del entorno, no del motor.

- **Los flags de Flash-Next matan el arranque de Qwen4 con FATAL, no con error limpio de rechazo.**
  `--ngram-volume`, `--mtp-joint-acceptance`, `--cpu-verify-misses`, `--mtp-staged-drafts`,
  `--gdn-async-commit`, `--reasoning-loop` responden *"this model does not use ... those options are
  for Qwen3.8-Flash-Next only. Remove them"* y el server hace FATAL en el arranque. Qwen4 los
  rechaza igual que otros modelos rechazan `NINFER_NGRAM_VOLUME` — **no reutilices un CMD/env de
  Flash-Next para Qwen4**: mira los flags del artefacto (Qwen4 usa `--kv-dtype`, sin spec/loop
  obligatorio). Un arranque que muere con ese mensaje ES causa de flags, no del archivo.

## Compilar master para V100: el build-v100/ hereda rutas de contenedor (05-dic)

El `build-v100/` previo de `/mnt/data/modelos/ninfer-3090-src/` se generó DENTRO de un contenedor
con el source montado en `/src`, así que su `CMakeCache.txt` apunta a `/src/...`. Intentar
`v100_build.sh` en el host falla: *"current CMakeCache.txt directory ... is different than /src/..."*.
Compilar en el host tampoco pasa: no hay toolkit CUDA para Volta ni ccache fuera del contenedor.
Receta correcta (reutiliza el build y además corre como root): montar el source en `/src`

```bash
docker run --name ninfer-build -v /mnt/data/modelos/ninfer-3090-src:/src \
  nvidia/cuda:12.8.1-devel-ubuntu24.04 bash -c \
  'apt-get update -qq && apt-get install -y -qq cmake ninja-build g++ ccache pkg-config \
     libzstd-dev libcurl4-openssl-dev libavformat-dev libavcodec-dev libavutil-dev libswscale-dev \
   && cd /src && ./scripts/v100_build.sh ninfer ninfer-serve'
```

(Sin ccache el build incremental del PR #727 tardó aún varios minutos sobre el tree #723.) El
host no debe correr `v100_build.sh` directo: fallará en el CMakeCache heredado o por falta de CUDA.

## RESUELTO (05-dic tard.): Qwen4 coherente en ashalliants master#727 (no NInfer-all)

Con el binario `master` (PR #727) + artefacto WarlaxZ Q8_0 + tabla n-gram RESIDENTE, el
Qwen4-35B-A3B genera texto COHERENTE en la V100 (verificado: «La capital de Francia es París...»,
con razonamiento). NO hace falta NInfer-all: ashalliants master basta. Confirmado que el eslabón
era (a) flags de Flash-Next reutilizados → FATAL, y (b) tabla n-gram sin cargar en RAM → gibberish
(el 04-dic la tabla estaba al 0% residente).

- **Artefacto rápido para velocidad: `WarlaxZ/Qwen4-35B-A3B-UD-Q4_K_XL-NInfer-3090`**
  (24,1 GiB `.ninfer` + 11,2 GiB `.ngram`, ambos con MTP drafter; compatible con ashalliants
  0.23/master). Es el que el PR #727 usó para sus 6.83-6.96 req/s. **Eliminado del sistema
  (05-dic)**: con sha256 limpio resultó COHERENTE y rápido en consulta corta (decode 86.4
  tok/s, mejor que el Q8), pero su prefill es ~3.5× peor que RS (~457 vs ~1580 tok/s en el
  caso de 19.2k) → RS gana el contexto largo, que es el trabajo del usuario. Si vuelve a
  necesitarse, re-descargar con `hf download` al USB, nunca aria2. PERO ver `INTEGRIDAD`
  abajo: cualquier veredicto de un Qwen4/ninfer exige antes el sha256 limpio.

**INTEGRIDAD ANTES DE DIAGNOSTICAR DEGENERACIÓN (05-dic, regla crítica):** un "el artefacto
Qwen4 degenera" se atribuyó primero a UD/empaquetado y era FALSO — el `.ninfer` probado estaba
CORRUPTO: una descarga `aria2c -c` matada a mitad deja el archivo con el TAMAÑO EXACTO final
pero el contenido con huecos de ceros (`.aria2` marca rangos viejos como hechos; `du`/`ls -l`
coinciden, el sha256 no). Antes de concluir que un Qwen4/ninfer "degenera" (salida gibberish,
`mtp accepted 0/34`, tabla n-gram no residente): verifica `sha256sum -c SHA256SUMS` contra el
manifest VIVO del repo (no solo tamaño ni `du`). Si falla, borra junto al `.aria2` y re-descarga
FRESCO — preferiblemente con `hf download` (verifica sha256 al final y maneja el CDN xet bien)
nunca con aria2 reanudado sobre el archivo corrupto. La descarga HF tarda; NO la mates a mitad
ni la des por lista por el tamaño.
- El Q8_0 (`WarlaxZ/Qwen4-35B-A3B-NInfer-V100`, 61 GB en 3 ficheros) es coherente pero lento:
  prefill ~20.8, decode ~24.8 tok/s, muy por debajo del Q4 en RS. **Eliminado del sistema
  (05-dic)** por lento y pesado — no recargarlo salvo que se necesite la máxima fidelidad.
- **La tabla n-gram debe emparejar la cuantización del modelo**: un Q8_0 de pesos exige su
  ngram Q8_0 (WaveCut tabula Q8_0 solo para el Q8_0; el IQ4_NL va con los pesos Q4). No mezcles
  un ngram Q4 con un modelo Q8_0 ni al revés — el motor los nombra por cuantización y geometría.
- **`--ngram-ram-mib auto` carga la tabla LAZY en background: los primeros requests tras el
  arranque pagan bloques desde disco aunque el modelo sea coherente.** El log de arranque puede
  decir "10.90 of 10.90 GiB held in RAM (100%)" pero cada request muestra `% of the blocks
  held` subiendo 2→4→27→46→62 según la demanda, y mientras no llega a ~100% el decode cae a
  5-11 tok/s con `N block reads`. No es config mala: es cold-start. Para un bench válido,
  calienta la tabla primero con ~6 requests largos de fragmentos distintos (que atraviesen
  bloques ngram variados), confirma `0 block reads` y `100% of the blocks held` en el log, y
  recién mides.
- **Coherencia ≠ tabla residente**: el Q4_K_XL con sha256 OK generó texto correcto aunque la
  tabla estaba al 2-46% residente — la degeneración (gibberish) exige fichero corrupto o ngram
  a 0%, no "tabla algo fría".
- Serve: `ninfer-serve <ninfer> --host 0.0.0.0 --port 8090 --ngram-volume <ngram> --ngram-ram-mib
  auto --kv-dtype int8 --max-context 65536`, memlock=-1, montando el source build en `/opt/ninfer`
  con imagen devel + libs (`libavformat60 libavcodec60 libavutil58 libswscale7 libcurl4 libzstd1
  libgomp1`). Verificar el id del modelo en `/v1/models` (es `Qwen4-35B-A3B`, no libre); ninfer
  devuelve 404 `model_not_found` si el prompt va con "model":"x" o un id equivocado.
- PERF (Q8_0, warn): en requests cortos el ninfer con Q8_0 va lento — `prefill ~20.8 tok/s`,
  `decode ~24.8 tok/s` (log 05-dic), muy por debajo del Qwen4-Q4 en RS (prefill 1513, decode 84).
  El Q8_0 de 61 GB es pesadísimo para el flujo de trabajo; para velocidad justa conviene
  reevaluar con el Q4_K_XL/Q4 que el propio PR #727 usó en sus 6.83-6.96 req/s. Bench de flujo
  (3 casos) reproducible en `~/workspace/ai/ia-local/qwen4-workflow-bench/bench_workflow.py`
  (pasá segundo arg el id del modelo).

## Publicar benchs del flujo clínico (preferencia del usuario)

Al subir benchmarks a GitHub, **anonimizar el material de la biblioteca y los repos**: sustituir
nombres reales de ficheros de PDFs clínicos y rutas `~/home/...` por placeholders (`manual_de_referencia`,
`otro_manual`), y no exponer nombres de archivo de la biblioteca personal. El script de bench debe
leer el material por ruta relativa (`WF_BASE` o `os.path.dirname(__file__)`), nunca rutas absolutas
personales, para que el repo quede reproducible y portable.

## Loop adapter de Qwen4 («Looped-Qwen4 v2.2», Controlled Zero-LoRA Pure-Recurrence) — solo NInfer-all

- Qué es: adapter de 24,4 MB / 12,8M parámetros (`lora_rank = 0`, pesos base congelados) que se
  superpone a las capas core 12-27 del Qwen4-35B-A3B y las ejecuta `--loop-passes` veces por token.
  Autor: `sliderforthewin/Looped-Qwen4-35B-A3B` (su README es la spec v2.2 y el scorecard).
- Overlay listo para ninfer: `WaveCut/Looped-Qwen4-35B-A3B-Adapter-NInfer-all` —
  `Looped-Qwen4-35B-A3B-adapter-ninfer-v3.ninfer` (51.261.440 B) y `...-v4.ninfer`, con
  `SHA256SUMS` en el repo: `curl -sL .../raw/main/SHA256SUMS` y `sha256sum -c` (el sha del v3 es el
  de la entrada v3; el v4 tiene el suyo).
- Motor: NInfer-all ≥ 2026-12-17.1 o `mizuno1982/ninfer-volta`, flags `--loop-adapter <adapter.ninfer>
  --loop-passes N`. Comprobar antes de descargar artefactos: `ninfer-serve --help | grep -E
  'loop-adapter|loop-passes'` o `strings <bin> | grep -c loop-adapter`. El fork de producción
  `drcain1/ninfer-volta` NO lo soporta (sigue a Neroued/ninfer upstream, sin loop en ninguna rama) y
  tampoco puede probarse con su artefacto: NInfer-all rechaza el `qwen4_35b_a3b_unbound.ninfer`
  VoltaQpn con `Qwen3.5 config: text config: unknown member attention_bias`. Para testear hay que
  bajar un artefacto WaveCut NInfer-all (`WaveCut/Qwen4-35B-A3B-UD-Q4_K_M-NInfer-all`, 24,81 GB, el
  mismo del catálogo) y usar el binario NInfer-all (el build 2026-12-25.13 reporta perfil
  `nvidia-tesla-v100-pcie-32gb-sm70`).
- **Vía Volta con loop sin tocar producción: `mizuno1982/ninfer-volta`** — fork Volta-only de
  NInfer-all (sm_70, Qwen4-35B-A3B primero, imagen `ghcr.io/mizuno1982/ninfer-volta:<tag>`, releases
  `vX.Y.Z` en el repo). Trae el loop completo (`docs/looped-qwen4.md`, `configs/looped-*.ini`,
  `include/ninfer/ops/loop.h`, `src/ops/kernel/loop.cuh`) y recetas por modelo con `loop-adapter`,
  `loop-passes`, `kv-dtype`, `spec`/`draft-tokens` en INI. Es la opción a probar ANTES de portar el
  loop a drcain1: mismo motor que producción en espíritu (Volta), con la feature ya hecha.
- **Portar el loop a `drcain1/ninfer-volta` es un port, no un cherry-pick**: su Qwen4 vive en
  `src/models/qwen4` (124 ficheros, VoltaQpn y execution path propios) mientras el loop de NInfer-all
  está en `src/models/qwen4_exp` (41 ficheros), y faltan en el fork `apps/cli/options.h`,
  `src/product/loop_depth_options.h` y `src/serve/serve_options.h` (conflictos DU al cherry-pick de
  `d0eeb0f19`). Las piezas portables tal cual son los Ops del loop (`loop.h`, `loop.cuh`, `loop.cu`,
  `loop.cpp`, ~1.000 líneas) y la carga del adapter en `src/artifact/reader.cpp` (~200 líneas); lo
caro es engancharlo al execution path de drcain1 (en NInfer-all son ~1.000 líneas de executor en
  `6396069eb`). Commits del loop a mirar: `d0eeb0f19` (overlay `--loop-adapter`), `4f1b20989`,
  `d9d8f2449`, `eb7ebfdac`, `98e963a04`, `4a3a7d7e0`, `17687f3ab`, `6396069eb`, `4315ead76`,
  `82fcb5adf`, `b1501daee`, `4e618ebe0`, `18c79a881`, `36bd08d54`.
- **Estado del port (rama `feat/loop-adapter` de `xukrutdonut/ninfer-volta`, clone en
  `~/modelos-local/ninfer/nv-fork`)**: portados los Ops, la carga del adapter en el reader (overlays como
  `std::span<const std::filesystem::path>`) y los flags `--loop-adapter`/`--loop-passes` por todo el
  pipeline de config de drcain1. **Engranche al execution path HECHO**: `advance_layers` en
  `src/models/qwen4/program/execution.cpp` drive las capas; el loop va ahí con prefix (capas 0..core_begin
  una vez), core (capas core_begin..core_end `passes` veces con loop_enter/loop_mixer/loop_exit alrededor)
  y suffix (capas core_end..end una vez). `TextRun` tiene hooks `loop_enter(pass)`, `loop_mixer(layer, pass)`,
  `loop_exit(pass)` y `loop_active()`. Los hooks convierten el residual BF16 [h, S, m] a stack FP32 [W, m]
  con `copy_bytes` (core/transfer.h, NO existe ops::copy), aplican `loop_stack_entry` / `loop_stack_mix_project`
  / `loop_stack_mix_apply` y devuelven el stack a BF16. Las filas de gate son [7, W]; se slicea por pass con
  `t.slice(0, pass, W)` para obtener [W].**
- **Pitfalls del engranche**:
  - `WorkspaceArena` no existe en el fork; los ops portados lo esperan. Añadir
    `using WorkspaceArena = ::ninfer::MemoryArena;` en `include/ninfer/ops/loop.h` tras `namespace ninfer::ops {`.
  - `Tensor::slice(dim, start, len)` y `Tensor::view({shape})` son la API; no hay `ops::copy`. Para copiar
    entre tensors usar `copy_bytes({dst.data, dst.bytes(), dst.device}, {src.data, src.bytes(), src.device}, cuda)`.
  - Los hooks de loop allocan buffers FP32 [W, T] en `roots_.loop_anchor` / `roots_.loop_state` la primera vez;
    después reutilizan. El workspace se toma con `execution_.workspace.scope()`.
  - `loop_stack_entry` firma: `(anchor, previous, streams, state_norm, anchor_norm, down, up, state_gate,
    mix_gate, entry_scale, delta_scale, out, workspace, stream)`. `loop_stack_mix_project`: `(previous,
    streams, mixers, u, stats, stream)`. `loop_stack_mix_apply`: `(x, streams, u, rank_offset, up, kappa,
    gamma, delta, workspace, stream)`.
- **Build del fork**: `cmake -DNINFER_TARGET=v100 ...` en un dir de build separado por target (el check
  `NINFER_CONFIGURED_TARGET` rechaza reusar un dir de otro target). El host tiene CUDA 12.4; `NinferPlatform.cmake`
  exige ≥12.8 para v100 → parchar la comparación a `VERSION_LESS 12.4` (sm_70 sí está en 12.4). En turnos
  de fondo `rm -rf build/` queda bloqueado; usar un dir nuevo (`build-v100/`, `build-rtx/`) en vez de borrar.
- **Checklist para añadir un flag nuevo al pipeline de config de drcain1** (siete sitios, en este
  orden; omitir uno da un flag que se parsea y se ignora): `Field` enum en
  `src/product/config/schema.h` → fila en la tabla de campos y DOS casos switch en
  `src/product/config/schema.cpp` (validación y render) → apply en `src/product/config/options.cpp`
  (ojo: el lambda se llama `u32()`, no `uint32()`) → render en `src/product/config/configuration.cpp`
  → validación de nodo en `src/product/config/file.cpp` (lista de claves aceptadas + comprobaciones)
  → cable distribuido en `src/distributed/launch.h`/`launch.cpp` (write y read del bootstrap) →
  construcción del Reader en `src/runtime/engine/worker.cpp` y `src/runtime/engine/startup.cpp`.
- **Estructura del adapter WaveCut v2.2** (`Looped-Qwen4-35B-A3B-adapter-ninfer-v3.ninfer`, 46
  bindings): `loop/entry/*` (10: state_norm, anchor_norm, down, up, state_gate, state_gate_pass,
  state_gate_remaining, mix_gate, mix_gate_pass, mix_gate_remaining) + `loop/layers/<N>/mixer/*`
  (9 por capa, N ∈ {15,19,23,27}: norm, down, up, kappa, kappa_pass, kappa_remaining, gamma,
  gamma_pass, gamma_remaining). Config del componente `loop`: core_layers [12,28], passes 3,
  trained_passes 3, max_passes 8, mixer_rank 128, entry_rank 128, gate_slots 7, mixer_source
  core_exit, entry_scale rms_match, delta_scale rms_match, loop_cd {omega 0, reference first,
  rms_match true, scope stream} — con omega 0 no hay CD-Hidden y el loop queda en entry + mixers.
- **Cabecera de un `.ninfer` v3**: 16 bytes (magic `NINFER\x00\x03` de 8 + u64 con la longitud del
  directorio JSON en el offset 8) y luego el JSON. Leer el JSON desde el offset 16 con la longitud
  del offset 8; cualquier otro desplazamiento da `UnicodeDecodeError` al parsear.
- **Saber si un fork soporta una feature sin clonarlo**: `gh api
  repos/<org>/<repo>/git/trees/HEAD?recursive=1 --jq '.tree[].path' | grep -i <feature>` y
  `gh search repos <nombre> --sort updated` para descubrir forks nuevos; `gh api
  repos/<org>/<repo>/forks?sort=newest` lista los forks con fecha de push. Ojo: `gh search prs`
  rechaza `--state all` (solo open|closed).
- El artefacto va POSICIONAL: `ninfer-serve <model.ninfer> --model-id ... --loop-adapter <file>
  --loop-passes 3 --host 0.0.0.0 --port <libre> --no-thinking`. No existe `--model`: con `--model`
  el binario imprime el help y sale sin cargar nada.
- Comportamiento (README controlado, 4.305 rollouts): exactitud empatada con Qwen4 stock xhigh
  (82,57 % vs 81,98 %), razonamiento 49 % más corto en planning y 46 % en bug fixing; en matemática
  abierta y código competitivo no ahorra tokens y tarda ~1,8× → ahí `--loop-passes 1`. Default 3
  pasadas (el re-test de netprojects dicen que 3 pasadas empatan con el Qwen4 plano).
- Receta de prueba en la V100 sin tumbar producción más que el hueco: `docker stop ninfer-volta`
  (con KV fp8 800k la producción deja ~31,2 GiB de 32 ocupados, no cabe un segundo motor), lanzar
  el test con `systemd-run --user --unit=ninfer-looped-test --collect --working-directory=<dir>
  <bin-ninfer-all>/ninfer-serve <artefacto NInfer-all> --model-id qwen4-35b-a3b-looped
  --loop-adapter <adapter.ninfer> --loop-passes 3 --max-context 131072 --kv-dtype fp8 --host 0.0.0.0
  --port 8093 --no-thinking`, sondear `/v1/models` (la carga del 35B son ~1 min), comparar con
  `scripts/bench_openai_probe.py` y al final `docker start ninfer-volta`.
