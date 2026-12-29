# NeuralSplice dockerizado e integrado en el homelab

`joshuaswarren/neuralsplice` (Apache-2.0) es un compositor/plano de control de inferencia:
se pone delante de motores locales sin modificarlos (llama.cpp, Ollama, vLLM, OVMS…), sirve
un único puerto OpenAI-compatible **:18092**, enruta por id de modelo y acelera el decode
con Neural Reflex (borrador + verificación exacta del target) cuando los pesos los sirve él
mismo.

Antes de escribir un Dockerfile, comprobar si el repo ya trae uno (`docker/`, `Dockerfile`);
si no lo trae, recetario propio en `~/workspace/neuralsplice-docker/` (Dockerfile + compose
de prueba). La receta sale de `AGENTS.md`, `docs/standing-service.md` y
`composer/src/hccomposer/llamacpp_sdk.py`. La copia operativa en el stack vive en
`~/produccion/ia/ia-services-stack/neuralsplice/` (Dockerfile, `Dockerfile.cuda`,
`nginx-rx480.conf.template`, `nginx-front.conf.template`, `extra-engines.json`,
`ovms-modes.json`, `bench_gateway.py`, `BENCHMARK.md`). Imágenes construidas:
`neuralsplice:local` (CPU, llama.cpp) y `neuralsplice:cuda` (16,9 GB, CUDA sm_70 + worker
`ls-worker-strata-q4`; se construye con `--build-context strata=/home/arkantu/workspace/neuralsplice-strata`).

## Qué construye la imagen (orden)

1. Base `python:3.12-slim-bookworm` + `build-essential cmake git curl xz-utils ca-certificates libgomp1`.
   Python ≥3.11 obligatorio.
2. **Zig 0.17.1 exacto** (los nativos de abajo lo exigen): URL y sha256 por plataforma desde
   `https://ziglang.org/download/index.json`; se instala en `/opt/zig` con symlink en
   `/usr/local/bin/zig`. Verificar sha256 antes de descomprimir.
3. Venv y los 4 paquetes del repo **en editable**:
   `pip install -e ./composer -e ./layer-splice ./spec-fabric ./xkv-bridge`
   (xkv-bridge trae numpy). Editable es requisito real: el door resuelve binarios y fuentes
   relativos al checkout (`Path(__file__).resolve().parents[3]`).
4. Nativos Python/layer-splice + servidor Zig + door:
   ```sh
   make -C layer-splice/native                                  # lsp1 (liblsp1.so/a)
   (cd layer-splice/native/splice-core && zig build -Doptimize=ReleaseFast)
   python -c "from hccomposer.cli import _engine_door; print(_engine_door())"  # splice-engine-door
   ```
   `_engine_door()` compila `src/engine_door.zig` con `zig build-exe` + los `.c` de `oecp/c`.
5. llama.cpp parcheado (equivalente de `splice install llamacpp`): checkout del pin
   `fb8774a79f7138415cb6d48d5fc85c632bfcdc0f` de `ggml-org/llama.cpp` (fetch --depth 1 del SHA),
   `git apply layer-splice/native/llama-ls-partial.patch`, cmake `-DCMAKE_BUILD_TYPE=Release`
   `-DGGML_CUDA=OFF` (CPU; para GPU usar base con nvcc + `-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=<sm>`),
   targets `llama-common llama-server`, y después
   `make -C layer-splice/native ls-worker-llamacpp ls-tokenizer LLAMA_SRC=… LLAMA_BUILD=…`.
6. `PATH` con `/opt/venv/bin`, `layer-splice/native` (worker, tokenizer, liblsp1) y
   `layer-splice/native/splice-core/zig-out/bin` (splice-core);
   `LS_LLAMA_SERVER_BIN=<build>/bin/llama-server`. Estado en `SPLICE_STATE_DIR` (volumen).

## Arranque

`network_mode: host` en Linux: el door solo escucha en loopback y con bridge normal el
127.0.0.1:18092 del contenedor no se alcanza desde el host. Confirmar que 18092 está libre
(`ss -ltnp`).

- **Managed decode** (aceleración real): `splice up MODEL.gguf --port 18092`. Hace un trial
  nativo vs gestionado; si gana el nativo el log dice `[splice] direct:` (proxy plano) y
  `/v1/splice/stats` da 404. En CPU pura la ruta gestionada (door) fue ~4x más lenta que el
  llama-server nativo y se rechazó sola: `rejecting ngram-simple: no verified gain over plain`.
  El modelo pesa en la balanza solo con GPU.
- **Solo ruta / proxy HTTP** (front door sobre motores ya levantados):
  ```sh
  splice up --endpoints http://127.0.0.1:8090,http://127.0.0.1:18082 \
    --engines …/ovms-engines.json --modes …/ovms-modes.json \
    --out /var/lib/neuralsplice/route --state /var/lib/neuralsplice/topology.json \
    --lengths 512,2048 --port 18092 --bind 127.0.0.1
  ```
  Descubre, mide (bench prefill/decode) y renderiza `route.json` + `plan.json`; si los pesos
  no están en disco del contenedor, `_managed_model` se niega (`why_not: … is not a file on
  this host`) y arranca `engine-door` en modo `http-proxy` (`acceleration=false`). Ese es el
  modo correcto para agregar motores ajenos.

## Integrar motores que ya corren (tres GPUs, un puerto)

1. **API key del motor.** El sondeo (`probe_endpoint`) pide `GET /v1/models` **sin** cabecera
   `Authorization`; un llama-server con `--api-key` responde 401 y NeuralSplice lo deja en
   `family: unknown`, `model: ""`. Solución medida: sidecar `nginx:alpine` en red host que
   escucha en loopback `:18082` y reenvía a `:8081` con
   `proxy_set_header Authorization "Bearer ${RX480_API_KEY}"` (plantilla
   `nginx-rx480.conf.template` con envsubst del entrypoint oficial: solo sustituye variables
   definidas, `$host` y demás siguen intactos). `proxy_buffering off` + timeouts largos para
   SSE. La key del llama-server de la RX480 va en `.env` del stack (`RX480_API_KEY`), no es la
   `delegation.api_key` de Hermes.
2. **Modelo por endpoint = `models[0]`.** `discover`/`bench_engine` miden solo el primer modelo
   que devuelve `/v1/models`. En OVMS el primero es `ocr-db-detect` (no es LLM) y el bench falla:
   el motor queda "unmeasured" sin modo `single`. Si el primer id no es el modelo que quieres,
   sácalo del `--endpoints` y decláralo como motor extra:
   `--engines ovms-engines.json` → `{"ovms-qwen": {"url": "http://127.0.0.1:8006", "model":
   "Qwen3-4B-64k-int4-ov", "family": "ovms", "prefill_s": [...], "decode_s": [...],
   "basis": "measured"}}` y `--modes ovms-modes.json` → `[{"type": "single", "engine":
   "ovms-qwen"}]`. Los costes salen de `splice bench --name <n> <url> <model> --lengths
   512,2048` (recibo JSON: `engine.prefill_s/decode_s/basis`).
3. **State y re-arranque.** `topology.json` guarda el coste medido y lo reutiliza si
   `(url, models)` no cambia; si cambia el id del modelo, se re-mide. Montar el estado en un
   bind del repo (`./neuralsplice/state:/var/lib/neuralsplice`), no en volumen anónimo. Si un
   arranque anterior guardó el motor con `models: []` (por la carrera del proxy), el siguiente
   arranque lo ve como motor nuevo y lo vuelve a `measured` (esperar ~40 s antes del `OpenAI base URL`).
4. **Compose**: contexto de build = checkout del repo (`/home/arkantu/workspace/neuralsplice`),
   `dockerfile:` absoluto a la copia del stack (válido en compose v2). **No** pasar la api-key
   por `--api-key` en `--endpoints` (no existe); el proxy es el adaptador.

## Front unificado: nginx front + NPU + `default_body_fields`

Estado operativo del stack (`neuralsplice-front`, `neuralsplice`, `rx480-auth-proxy`):

- `neuralsplice-front` (nginx:alpine, host) escucha en `127.0.0.1:18092`; `POST /v1/embeddings`
  lo manda a la NPU `127.0.0.1:8012`, el resto a `neuralsplice-auto` (`127.0.0.1:18096`) y este
  a `splice-engine-door` en `127.0.0.1:18093` (`proxy_buffering off`, timeouts 3600 s). El modelo de embeddings aparece también en
  `:18092/v1/models` porque su URL se declara como motor extra (`npu-embed`).
- `extra-engines.json` del stack declara: `ovms-qwen` (coste medido + `default_body_fields`),
  `lfm-arc` (`LFM2.5-350M-int8-ov`, ~70-74 tok/s, el LLM más rápido del mesh) y `npu-embed`
  (`qwen3-embedding-0.6b-int4-ov`, url `:8012`). Los motores extra sin `prefill_s/decode_s`
  no tienen modo `single:` pero el door (que solo lee `route.json`) los enruta igual.
- **`default_body_fields`** de `engine-door` (por motor, en `route.json`) inyecta claves JSON
  que el cliente no mandó. Para OVMS: `{"chat_template_kwargs": {"enable_thinking": false}}` —
  sin eso OVMS gastaba todo `max_tokens` en `reasoning_content` y devolvía `content` vacío
  (12,6 s sin respuesta); con ello responde completo en 6,5 s. OVMS ignoró la clave en
  `/v1/completions` (no da error).
- **Carrera al arrancar**: si el proxy `rx480-auth-proxy` aún no atiende cuando `splice up`
  sondea `:18082`, el motor queda con `model: ""` y su id desaparece de `:18092/v1/models`.
  Añadir `healthcheck` al nginx (`wget -qO- http://127.0.0.1:18082/v1/models`) y
  `depends_on: { rx480-auth-proxy: { condition: service_healthy } }` en `neuralsplice`. Un
  `docker compose up -d` sin nombres recrea también servicios ajenos caídos (searxng,
  open-terminal, ninfer-serve-asha); usar `docker compose up -d <svc1> <svc2>` y
  `--force-recreate --no-deps` solo sobre el servicio a recrear.
- La NPU Intel de este host **solo compila embeddings/clasificadores**: los decodificadores de
  texto no pasan del compilador `vcl` de OpenVINO; no sirve como drafter ni LLM.

## Strata gestionado en la V100 (única vía de aceleración real)

NeuralSplice **no lee `.ninfer`** (grep en el repo: cero referencias): solo GGUF (llama.cpp)
`.strata` (Strata de Niko1221 con Q4Lite). `splice install strata` exige checkout limpio en el
commit fijado `5a08db6123e230a898198923ce5bdb55b9fc3b84` (`git fetch --depth 1 origin <sha>` en
`~/workspace/neuralsplice-strata`); el checkout de `~/strata-gfx803/strata-tools` (v0.2.35) es otro
commit y es HIP (gfx803), no vale para CUDA. El `q4lite` del commit fijado **sí soporta Volta**: su
CMake tiene kernels `m8n8k4` para sm_70 y `Q4LITE_BW_Q4` cubre sm_70..sm_120a.

- Pack del drafter/target: HF `strata-engine/Qwen4-35B-A3B-Strata` — `Balanced.strata` (22,6 GB,
  96,8 % fidelidad) + `PLE-Q4.gguf` (11,5 GB, en RAM de host) + `MTP.strata` (0,38 GB, drafter) +
  `tokenizer/`. Compact (11,5 GB, 89,3 %) para 12 GB; Ultra (28 GB) no cabe en 32 GiB. Descargar
  con `aria2c -x16 -s16` (HF direct URL), no `hf download` (más lento) y **un solo aria2 por
  fichero**; comprobar contra `SHA256SUMS.txt`.
- `Dockerfile.cuda` (base `nvidia/cuda:12.8.1-devel-ubuntu24.04`, python3.12-venv, zig 0.17.1,
  `splice install strata --strata-src /opt/strata --cuda-arch 70 --jobs 16`) construye
  `ls-worker-strata-q4`, `splice-core` y q4lite; en el host hay nvcc 12.4 pero falta zig, por eso
  el build va en contenedor. Compila `q4_attn.cu` ~4 min.
- **Liberar la V100 sin parar ninfer**: `python3 ~/produccion/ia/ia-services-stack/ninfer/ninfer-mgr.py unload`
  llama a `POST /models/unload` y deja la GPU a ~4 MiB (el proceso/router sigue vivo; la
  próxima petición recarga el modelo en ~85 s). Ojo con `ninfer/ninfer-mgr.sh`: su `exec` apunta a
  `~/produccion/ia-services-stack/…` (sin `ia/`), ruta que no existe; invocar el `.py` directamente.
  Parar las unidades requiere root (`pkexec` puede quedarse colgado esperando polkit).
  `v100-runaway-watchdog.service` reinicia `ninfer-serve.service` (el contenedor) si la GPU pasa
  2 min a ≥40 % sin conexiones establecidas a :8090 — no toca a `ninfer-v100.service` (el ninfer de
  host que realmente usa la V100).
- Lanzar la prueba en un puerto aparte para no tumbar `:18092`:
  ```sh
  docker run -d --name neuralsplice-strata --gpus all --network host \
    -e LS_STRATA_TOKENIZER=/models/tokenizer/tokenizer.json \
    --ulimit memlock=-1 \
    -v /mnt/data/modelos/strata/qwen4-balanced:/models:ro \
    -v …/strata-state:/var/lib/neuralsplice/state \
    neuralsplice:cuda up /models/Qwen4-35B-A3B-Balanced.strata \
      --n-ctx 8192 --port 18094
  ```
  - `LS_STRATA_TOKENIZER` es **obligatorio** si el tokenizer vive en `<pack>/tokenizer/`: sin él el log
    avisa `no tokenizer.json found beside .strata pack; prompt_token_ids only` y el worker sale con
    `stage0 exited rc=1 before ready`.
  - Ese mismo `stage0 exited rc=1` con tokenizer puesto = **VRAM ocupada** (ninfer aún cargado):
    comprobar `nvidia-smi --query-gpu=memory.used` (~4 MiB) tras el `unload` antes de arrancar.
  - **En sm_70 la especulación está bloqueada por un gate conservador, no por el hardware**:
    con `--draft-spec draft-mtp --draft-model MTP.strata` el worker muere con
    `q4_dflash2: requires NVIDIA sm_75 or newer ... device is sm_70` (log del worker en
    `/tmp/splice-splice1-*/stage0.log` dentro del contenedor; con el contenedor parado se saca con
    `docker cp <name>:/tmp/. <dir>`). Ese error sale de `Q4Dflash2::load`
    (`engine/src/q4lite/q4_dflash2_bw.cu`) y `bw::df2_on` (`q4_bw.hpp`), que comparan `dp.major/minor`
    contra 7.5. Los kernels de DFlash2 (`q4_dflash2_bw.cu`) sí compilan para sm_70 (`__dp4a` es sm_61+)
    y `cudaFuncGetAttributes` comprueba que hay imagen compilada. **Antes de concluir "no hay spec en
    Volta"**, mirar si el gate es lo único que falla y buscar el parche upstream de Volta (PR de Strata
    titulado *Fix q4lite S2_K Tensor Core MoE dispatch and Volta sm_70 WMMA/L2/DFlash2 paths*); ver
    sección "Desbloquear DFlash2 en sm_70". Sin draft, el door arranca `mode=managed-decode`,
    `acceleration=true` pero `spec.offered=0` y `managed.drafted=0`: decode plano.
  - **Medido en V100 (2026-12-25, mismo prompt en ambos motores)** — repo
    https://github.com/xukrutdonut/neuralsplice-strata-v100-bench:
    - decode prosa (256 tok, chat streaming, temp 0): Strata **84,4 tok/s** vs NInfer **57,3 tok/s**
      (TTFT 2 ms vs 25 ms; 25,3 GiB de VRAM; PLE 10,7 GiB en RAM).
    - prefill: Strata **646–688 tok/s** (692/2012 tok) vs NInfer **1942–1998 tok/s**: ~2,9× más
      lento el pack Q4Lite que el cublas de NInfer. El prefill es el punto débil del pack en Volta y
      es justo lo que arregla el backport de Volta (dispatch TC de MoE + `volta_group_step`).
    - PLE sin lock (`RLIMIT_MEMLOCK=0` avisa el worker; hasta ~6 % de decode) → arrancar con
      `--ulimit memlock=-1` o `LimitMEMLOCK=infinity`.
    - Veredicto con el build sin parchear: mantener NInfer como motor de producción de
      `qwen4-35b-a3b`; NeuralSplice queda como compositor/enrutador. El `n-ctx` por defecto de
      `.strata` es 262144: pasar `--n-ctx 8192` explícito en pruebas.

### Desbloquear DFlash2 en sm_70 (backport de Volta)

El checkout fijado por NeuralSplice (`5a08db6`) es anterior al parche de Volta de Strata. Para
un V100:

1. Traer el parche `.../pull/<N>.diff` del PR de Strata *q4lite S2_K MoE + Volta sm_70
   WMMA/L2/DFlash2* y aplicarlo en `~/workspace/neuralsplice-strata` con
   `git apply --reject --whitespace=nowarn`: entran limpios `ling32_dev.cuh` (`volta_group_step`),
   `q4_bw.hpp` (defaults L2 de V100 + `df2_on` a `cc_major >= 7`), `q4_moe*`, `q4_engine.cu`;
   **rechazan** (a) el hunk de `Q4Dflash2::load` (en el pin la línea está en el gate, no en la
   PR porque el archivo creció después: cambiar a mano `dp.major < 7` y el mensaje a sm_70) y
   (b) `q4_main.cpp` (cosmético del `--profile`, ignorable).
2. Resolver a mano el choque con `layer-splice/native/strata-q4-sm86-win-exact.patch` (también
   toca `q4_engine.cu` y `q4_bw.hpp`): añadir a `moe_routed` el parámetro `bool exact_win = false`,
   la condición `&& !exact_win` en la rama `grouped_tc`, el `eff_grp_min` nuevo y el último arg
   `(I.win_mode || I.spec_verify) && bw::exact_mode(opt.device)` en la llamada; en `wide_win_on`
   `(p.cc_major >= 12 || p.exact)`.
3. Aplicar el resto de parches de NeuralSplice a mano (`git apply` de
   `receipts/2026-12-19-rtx3090-strata-e2e-managed/strata-rtx3090-e2e-defaults.diff` y
   `layer-splice/native/strata-q4-{prefix,prefill,parity,prefix-int8,greedy-plain-step,qualia-gdn}.patch`).
   Con el árbol ya parcheado, `splice install strata --dry-run` marcará `sm86-win-exact` como
   `conflict` (su detector de estado solo entiende "aplica" o "ya aplicado" exacto) y abortará el
   build: construir a mano en `Dockerfile.cuda` (sin `splice install strata`):
   `cmake -S engine/src/q4lite -B build -DCMAKE_BUILD_TYPE=Release -DQ4LITE_BW_Q4=ON -DQ4LITE_CUDA_ARCH=70`,
   `cmake --build build --target q4lite_gpu q4lite_core strata_zstd_dec -j16`,
   `make -B -C layer-splice/native ls-worker-strata-q4 STRATA_SRC=/opt/strata/engine STRATA_Q4_BUILD=/opt/strata/build`,
   `zig build -Doptimize=ReleaseFast` en `splice-core`.
4. Relanzar el test con el drafter correcto: `--draft-spec draft-dflash2 --draft-model
   /models/qwen4-dflash2.q4_0-selq4.pack`. El `Qwen4-35B-A3B-MTP.strata` del repo HF **no** es un
   pack DFlash2: empieza por magic `STRATA` y el worker muere con
   `q4_dflash2: /models/…-MTP.strata is not a DF2P v1 pack`. El pack DF2P v1 (magic `DF2P`) se
   construye con `terminal/tools/dflash2_pack.py` del propio checkout de Strata a partir del
   checkpoint `RadixArk/Qwen4-35B-A3B-Dflash2` (`config.json` + `model.safetensors`, ya descargado en
   `~/modelos-local/qwen4-dflash2-radixark/`):
   `python3 terminal/tools/dflash2_pack.py model.safetensors config.json out/qwen4-dflash2.q4_0-selq4.pack --q4_0 --q4_0-selector`
   → 81 tensores, ~222,7 MB. Con eso y el backport el worker arranca en sm_70 y
   `curl :18094/v1/splice/stats` da `spec.offered > 0`.
   - **Medido con el backport (V100, 256 tok, temp 0, non-stream, tok/s = completion_tokens/wall)**:
     aceptación 32,5 % prosa / **84,6 % predecible** (números 1..80) / 14,3 % código; decode
     **80,4 / 165,8 / 78,9 tok/s**. NInfer con su MTP en los mismos prompts: **98,4 / 207,7 /
     156,6 tok/s** — sigue ganando en todos. En prosa el draft no compensa; en texto predecible
     sube de ~84 a 166 tok/s pero no alcanza a NInfer.
   - Opt-in de Volta del PR para el prefill (`STRATA_BW_Q4_CUBLASLT=1 STRATA_Q4_TC_MODE=4
     STRATA_Q4_MOE_TC_MODE=4` en el entorno del contenedor; `cublaslt_on` está apagado por
     defecto en `VoltaV100` para que FAST pase el Golden) **ya validados**: prefill 796 tok/s
     (692 tok) y 849 tok/s (2012 tok) frente a 646/688 sin ellos; NInfer sigue en 1998/1942
     tok/s. Nota: el id servido en `/v1/models` es el nombre del pack
   (`Qwen4-35B-A3B-Balanced`) y el chat responde con `reasoning_content` en streaming (pensamiento
   activado por defecto; 128 tokens pueden ser todo reasoning).
   Nótese que en v0.2.34+ Strata eliminó `engine/src/q4lite` (todo pasó al motor `strata` con
   `-DSTRATA_GEOMETRY=q4_lite`); el PR no se portó al árbol nuevo (issue cerrado sin acción), así
   que el backport al pin de NeuralSplice es la vía práctica.
  - `docker rm -f`/`docker stop` se rechazan en turnos automáticos (sin usuario para aprobar):
    usar otro `--name`/puerto si hay que relanzar, o pedir al usuario que escriba para poder parar.
  - Verificar con `docker logs` (`OpenAI base URL`), `curl :18094/v1/splice/stats`
    (`requests>0` y `spec.offered>0` = decodificación gestionada real) y `splice doctor`; comparar
    tok/s con el ninfer directo. Sin eso, sigue siendo proxy.

## Modo engine-door (http-proxy): límites reales

- `/v1/models` publica **solo** los ids de los motores; `/v1/completions` y
  `/v1/chat/completions` (con passthrough nativo de chat) son lo único que sirve el door. **No**
  hay `/v1/embeddings` (en el stack lo cubre el nginx front hacia la NPU) y el door **no**
  acepta `model: auto` (404 `unknown model auto; use a served model id`); el `auto` de `:18092`
  lo pone `neuralsplice-auto` delante (siguiente sección).
- OVMS `stream:true` trae líneas en blanco; a través del door aparecen además tamaños de chunk
  crudos intercalados (`95\r`, `a6\r`). Los clientes que filtran `data:` funcionan; un parser
  SSE estricto debe ignorar líneas que no empiecen por `data:`.
- Verificar siempre con generación real por id (`chat` o `completions` con `max_tokens` 8 y
  `temperature 0`), no solo `/v1/models`.

## Enrutador `model: auto` (`neuralsplice-auto`, :18096)

`neuralsplice/auto_router.py` (solo stdlib; servicio compose `neuralsplice-auto`, imagen
`neuralsplice:local` con `entrypoint: /opt/venv/bin/python3 /opt/auto_router.py`) se sienta
entre el nginx front y el door (el nginx front hace `proxy_pass` a `:18096`; el router pasa
lo que no es suyo a `:18093`). Añade `auto` a `/v1/models` (siempre al frente) y en
`/v1/chat/completions` y `/v1/completions` reescribe `model: "auto"`:

- estima `pt = (chars de messages + prompt + tools)//4 + 16`, `mt = max_tokens` (o 256).
- tarea corta sin tools (`pt <= 64` y `mt <= 32`): `LFM2.5-350M-int8-ov` (Arc).
- prompt grande (`pt > 16000`): primer motor con contexto y hueco (V100 -> RX480 -> Arc).
- general: `qwen4-35b-a3b` (V100) si hay <2 en vuelo; si no `qwen3-4b-rx480` (<3); luego
  `Qwen3-4B-64k-int4-ov` (Arc, <4); si no, cola en el primero que quepa.
- Los ids explícitos pasan sin tocar (solo se cuentan para la carga). Respuesta con cabecera
  `X-NeuralSplice-Route: <motor> (<modelo>) <motivo>` y línea `[auto]` en `docker logs
  neuralsplice-auto`; el streaming se relaya con chunked propio.
- Verificado: "Di OK" -> LFM; "Explica en tres frases..." -> V100; prompt con 4k de `tools` ->
  V100; agente Hermes (~7,2k tok con tools) -> V100.

## Cliente Hermes: proveedor neuronalsplice + alias `auto`

`hermes [ -p localai ] config set providers.neuralsplice.api http://127.0.0.1:18092/v1` (y
`api_key dummy`, que queda como `${HERMES_PROVIDER_NEURALSPLICE_<hash>_API_KEY}` en el `.env`
del perfil), `providers.neuralsplice.models '["auto"]'`, `discover_models false`, y el alias
`model.aliases.auto.{provider=neuralsplice, base_url=http://127.0.0.1:18092/v1, model=auto,
context_length=65536, api_key=dummy}`. Alta hecha en `default` y `localai`; prueba real:
`hermes -p localai -m auto -z "..."` (respuesta y tool-call `date +%Y` OK; el agente mete~7k
tokens de prompt+tools por turno, que el router manda a V100).

## Varias GPU a la vez: qué permite NeuralSplice y qué no

- Lo que sí: composición de peticiones en un puerto (4 motores LLM en 3 GPU + NPU embeddings).
  Medido lanzando 4 chats + 1 embedding a la vez a `:18092`: pared 5,71 s frente a ~19,4 s en
  serie (~3,4x), con la suma de tok/s por motor igual (~109 vs 113).
- Lo que no: acelerar una misma respuesta repartiéndola entre GPUs heterogéneas. `xkv-bridge`
  requiere OECP-1 L2 (export/import de KV) y el split por capas OECP-1 L3 (`layer_span` /
  `sublayer_parts`) con mismo modelo y layout; NInfer, OVMS y el llama-server Vulkan no hablan
  OECP-1. `spec-fabric` (protocolo SF1, draft en un motor y verify en otro) exige un
  verificador compatible SF1 y mismo vocabulario; los motores HTTP no lo exponen. La NPU Intel
  solo compila embeddings/clasificadores, no puede ser drafter/verifier. Los multi-GPU de
  NeuralSplice exigen motor homogéneo (Strata NVIDIA, llama.cpp CUDA, MLX+ANE).

## Benchmark directo vs gateway

Script: `~/produccion/ia/ia-services-stack/neuralsplice/bench_gateway.py` (vía
`/v1/chat/completions` en streaming, prompt fijo, `temperature 0`, `max_tokens 128`, 3
peticiones por ruta, mediana de 2 tras calentamiento; tok/s = frames SSE con `delta.content`
/ tiempo total; comprueba texto idéntico directo vs gateway y compara embeddings). Medido en
el homelab (v2, 2026-12-25; resultado en `neuralsplice/BENCHMARK.md` y `bench-result.json`):

| Motor (modelo) | tok/s directo | tok/s gateway | TTFT dir→gw | Texto igual |
|---|---:|---:|---|---|
| V100 ninfer `qwen4-35b-a3b` | 29,4 | 29,8 | 49→48 ms | sí |
| RX480 `qwen3-4b-rx480` | 38,3 | 37,6 | 27→26 ms | sí |
| Arc OVMS `Qwen3-4B-64k-int4-ov` | 0 (solo reasoning, content vacío) | 10,7 (69 tok) | —→350 ms | completo en gw |
| Arc OVMS `LFM2.5-350M-int8-ov` | 68,1 | 74,3 | 67→63 ms | sí |
| NPU embeddings (1024 d) | 0,775 s | 0,747 s | — | max_diff 0,0 |

Lectura: en `http-proxy` es routing puro; el salto cuesta ~0 ms de TTFT y <50 ms de total. La
ganancia real vino de la configuración (OVMS sin thinking, NPU unificada, LFM expuesto). En la
V100 el tok/s depende de la tarea: prosa ~29 tok/s, texto predecible (MTP de ninfer acepta
~92 % de borradores) ~112 tok/s con `/v1/completions`. No esperes «speedup» de NeuralSplice sin
managed decode.

## Verificación (managed decode)

```sh
curl -s http://127.0.0.1:18092/v1/models | jq -r '.data[].id'
curl -fsSN http://127.0.0.1:18092/v1/completions -H 'Content-Type: application/json' \
  -d '{"model":"<ID>","prompt":"List five primes:","temperature":0,"max_tokens":16,"stream":true}'
curl -s http://127.0.0.1:18092/v1/splice/stats   # requests > 0 y spec.offered > 0 => managed decode real
splice doctor
```

Un 404 en `/v1/splice/stats` significa que en el puerto solo hay proxy (bare `splice up` o
`[splice] direct:`), no decodificación gestionada: reportarlo como "no acelerado".

## Re-medir y re-renderizar la ruta (tras reinicio o cambio de motores)

Con la puerta en modo `http-proxy` sobre motores externos, la ruta se recalcula con
`discover --bench` → `render` → `status --refresh` → `doctor`, y cada paso tiene su trampa:

1. **Mide con los motores ociosos.** `discover --bench` lanza prompts largos contra cada
   endpoint; si la V100 está sirviendo a la vez, su coste sale contaminado (decode ~0.2 s/tok
   en vez de ~0.005) y el render enruta mal. Descarga el modelo (`ninfer-mgr.py unload`) o
   espera a que no haya tráfico antes de medir; con los motores ociosos el bench completo son
   ~30 s.
2. **La salida de `status` no es JSON puro.** Imprime el documento JSON y después una línea de
   resumen humana (`2/2 engines healthy, 0 links`); `json.loads(stdout)` falla con `Extra
   data`. Usa un decoder que tolere datos al final (`json.JSONDecoder().raw_decode`) o parsea
   solo hasta la llave de cierre.
3. **`render` no recarga la puerta en marcha.** `splice up` lee `route.json` al arrancar; si
   ninfer aún estaba cargando cuando arrancó el contenedor, ese motor quedó con `model: ""`,
   desaparece de `:18092/v1/models` y falla la sonda de salud aunque el endpoint responda.
   Reinicia el contenedor `neuralsplice` (relee la ruta renderizada) en vez de tocar el modelo o
   la topología; comprueba después `doctor` (`4/4 engines answering`) y una generación real por
   id.
4. **`mode=http-proxy, acceleration=false` en `/v1/splice/stats` es lo correcto** para la puerta
   de enrutado: no es un fallo y no debe presentarse como decodificación gestionada.
5. **Tras un reinicio del host:** `nvidia-smi -L`, `curl :8090/health`, `curl :18082/health` y
   `:18092/v1/splice/ready` antes de medir; si la GPU no aparece, la causa está en la
   refrigeración (skill `rpi-fan-control`), no en NeuralSplice.

## Pitfalls

- Modelo de smoke: cualquier GGUF; en CPU basta un 4B Q4_K_M (~2,5 GB) montado en `/models:ro`.
- `--n-ctx` por defecto es 8192 (o hasta 262k en IQ4_XS con GPU y VRAM libre); en contenedor
  CPU conviene fijarlo explícitamente.
- El build de llama.cpp es la fase larga (varios minutos): lanzar `docker compose build` en
  background con `notify=true`; el pipe a `tail` oculta el progreso, así que para seguirlo
  mirar procesos (`ps` por `zig`/`cmake`) o el disco de buildx.
- `splice install llamacpp` dentro del contenedor exige `LLAMA_SRC` y un checkout limpio del pin;
  hace exactamente los pasos 5 de arriba.
- La imagen CPU no toca la V100; si se quiere GPU, añadir CUDA al build y `--gpus`/CDI al run.
- El trial de `splice up` tarda ~1 min con GGUF en CPU (tres arranques de llama-server: plain,
  ngram, monolith) y ~2 s más de carga del worker; en logs ver `parity_ids=128` y la decisión
  final `keeping direct` / `direct: … --port 18092`.
- Con motores externos, `up` sin modelo espera ~30-60 s midiendo cada engine (prompts de 512 y
  2048 tokens): no es cuelgue; `docker logs neuralsplice` muestra `measured <url>` según avanza.
- El guard del terminal rechaza `docker compose up -d` en primer plano: lanzarlo en background.
- Tras cambiar id de modelo o endpoints, borrar/ajustar el mount de `state` y recrear el
  contenedor para que no reutilice un coste viejo.