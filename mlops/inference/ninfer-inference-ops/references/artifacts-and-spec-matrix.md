# Artefactos .ninfer v3: emparejamiento, spec y medición

## La tabla n-gram es obligatoria y va aparte

Un artefacto v3 cuyo `conversion.json` declara el componente `ngram` **aborta al arrancar** si no se
le pasa la tabla:

```
ERROR the model's n-gram table (sha256 cd720cc0…) is stored separately;
      pass its table artifact with --ngram-table PATH
```

Reglas:

- Hay tres tablas por modelo (BF16 ~38 GiB, Q8_0 ~20 GiB, **IQ4_NL ~10,7 GiB**) y **no son
  intercambiables**: el sha que exige el error está dentro del `conversion.json` de la tabla, no en
  el `SHA256SUMS` (que lista el sha del fichero contenedor). Baja los `conversion.json` de las tres
  (2-3 KB cada uno), busca el sha que pide el error y baja solo esa.
- `--no-ngram-table` deja arrancar, pero el propio motor avisa de que degrada la salida: úsalo solo
  para medir prefill, nunca para servir.
- Con `--spec mtp` el lookup n-gram queda inactivo ("copy proposals are not available for it"):
  la tabla solo trabaja con `--spec none`.

## Matriz de especulación (build ninfer-all 2026-12-04.x)

| `--spec` | Cuándo |
|---|---|
| `dflash2` | **Solo Flash-Next e Inkling 2** "whose artifact has that drafter". No existe para Qwen4. |
| `mtp` | Cuando el artefacto trae el bloque `mtp` en `conversion.json`. Es el camino de Qwen4. |
| `none` | Baseline y para medir prefill limpio. |

Comprobar antes de prometer nada:

```bash
python3 -c "import json;print(list(json.load(open('X.ninfer.conversion.json'))['components']))"
```

Si no aparece `dflash`/`draft`, no hay drafter y `--spec dflash2` no aplica por mucho que el motor
lo liste en `--help`. Para Qwen4-35B-A3B con artefacto Q4_K_M: `--spec mtp --draft-tokens 3`
(mide 85 tok/s en prosa y 131 en código frente a 57-73 sin especulación).

## `--no-thinking` no es opcional

Sin él, todo el presupuesto de salida se va a `reasoning_content` y `content` vuelve **vacío** con
`finish: length`; un cliente que no lea `reasoning_content` cree que el motor no responde. Añadir
además `--reasoning-loop conclude` (cada 512 tokens de pensamiento comprueba si repite pasajes;
`stop` corta la respuesta, `conclude` cierra el razonamiento y deja contestar).

## Medir prefill y decode de forma comparable

- Prompts **sintéticos deterministas y únicos** por ejecución (generador con `i*31%977` etc.) para
  que la caché de prompt no falsee el resultado, `max_tokens=1`, `temperature=0`.
- No extrapoles de `wall`: lee el número que reporta el motor. `ninfer-serve` escribe en el log
  `req#N done | … | prefill X tok/s | decode Y tok/s | mtp accepted a/b (p%)`; en RustingStrata
  sale de `/api/stats.recent` (`prefill_ms`, `prompt_tokens`, `cached_tokens`).
- Atribuye la medición por **timestamp** (`at` en RS), no por heurística de tamaño: filtrar por
  "pocos tokens de salida" engancha peticiones ajenas y produce un número inventado.
- Un solo slot: si otro cliente genera, `wall` incluye la cola (vistos 182 s de espera para 3 s de
  cómputo). Espera a `busy=0` o mide por el log del motor.
- Anota **clock, temp y vatios** de cada ejecución
  (`nvidia-smi --query-gpu=temperature.gpu,power.draw,clocks.sm`). En esta V100 el guardián térmico
  recorta a 120 W a partir de 78 °C y el reloj cae de 1.380 a ~930 MHz: sin ese dato dos cifras del
  mismo motor no son comparables.

## Servicio permanente

El build `ninfer-all` (layout `shared-runtime-v1`) corre en el host con sus `backends/`; no hace
falta imagen CUDA. Copia binario + `backends/` (~1,8 GB) y los artefactos al **NVMe**, no al disco
USB de montaje bajo demanda (si no está montado, la unidad falla al arrancar).

```ini
[Unit]
Description=NInfer Qwen4-35B-A3B (V100, API OpenAI en :8090)
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/home/arkantu/modelos-local/ninfer/qwen4-q4km-v3
ExecStart=/home/arkantu/modelos-local/ninfer/bin/ninfer-all-2026-12-04/ninfer-serve \
  MODEL.ninfer --ngram-table NGRAM.ninfer \
  --host 0.0.0.0 --port 8090 --api-key ninfer \
  --max-context 262144 --prefill-chunk 4096 --prefill-cublas \
  --spec mtp --draft-tokens 3 --no-thinking --reasoning-loop conclude --stats-port 8091
Restart=always
RestartSec=5
Environment=CUDA_VISIBLE_DEVICES=0

[Install]
WantedBy=default.target
```

`systemctl --user enable --now` y `loginctl show-user $USER -p Linger` debe dar `yes` para que
arranque sin sesión abierta.

## Barrido de `--prefill-chunk`

En esta tarjeta 4096 / 8192 / 16384 quedan dentro del ruido (<2 %): no es la palanca. El techo de
prefill lo pone el kernel; `--prefill-cublas` sí es palanca.
