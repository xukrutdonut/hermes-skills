# ashalliants (motor de la V100, 2026-11-28+; jimmymax ELIMINADO)

## Despliegue actual

Compose `ninfer-server` = motor ashalliants/ninfer-3090 **0.21.0**, imagen `ninfer-asha:0.21.0-full` (binario ninfer-serve embebido, publicada en registry .101:5555). `container_name ninfer-serve-asha`, network/ipc host, `--device nvidia.com/gpu=all`. NO hay `ninfer-router.ini` ni entrypoint jimmymax de este motor; el comando lleva los flags directos:

```
ninfer-serve --models-dir /models --models-max 1 --unload-idle-seconds 120 \
  --max-context 65536 --fit-context 16384 --auto-host-cache \
  --host 0.0.0.0 --port 8090 --api-key ninfer
```

- `--models-dir /models` (bind `/mnt/data/modelos/ninfer`): el router descubre los `.ninfer` del dir y los expone en `/v1/models`. BORRAR un artefacto del dir lo quita solo de la lista, sin tocar el servicio.
- `--force-recreate` (no `up -d` a secas) para aplicar cambios de comando/flags: `docker compose up -d --force-recreate ninfer-server`.
- Update por release: `ninfer/ninfer-asha-build.sh` — detecta release, extrae binario, construye imagen con binario embebido, la taggea/push y recrea el servicio.

## PITFALL crítico: "clave API denegada" / "ninfer caído" suele ser el KV por defecto, NO la api_key

El engine arranca con KV reservado de solo **~8.192 tokens** si no se pasan flags de contexto. El system prompt de Hermes (con herramientas/schemas de MCP) lo supera de sobra, y el engine devuelve `HTTP 400 prepared prompt exceeds Engine max_context 8192`. El cliente lo acaba presentando como "invalid api_key / deniega la clave" o "motor caído". No es un fallo de auth.

Regla: ante "clave denegada" contra ninfer, **comprobar PRIMERO si el router responde con `Bearer <clave>` a `/v1/models`** (si lista los modelos, la auth va bien y el problema es contexto/config), y SIEMPRE lanzar el router con `--max-context 65536 --fit-context 16384 --auto-host-cache`.

- `--auto-host-cache` PIN `KV en RAM del host` (reserva p.ej. 50 GiB en RAM) — es lo que permite 65.536 tokens de contexto en una V100 de 32 GB con ECC gastando ~6,25 % de VRAM. Coste: el prefill escribe el KV a través del PCIe/USB4 (ADT-Link, banda limitada), por eso los prompts largos van lentos en prefill — esperado, no es un error de config.
- Después de recrear, leer la línea de arranque `capacity | KV N tokens` y `host context X GiB` en `docker logs ninfer-serve-asha` para confirmar el contexto real (debe ser 65.536 con host cache, no 8.192).
- Los modelos Qwen3/Inkling son **thinking models**: con `max_tokens` corto el presupuesto se gasta en razonamiento y `choices[0].message.content` sale vacío con `finish_reason: length`. Con presupuesto suficiente responden normal. No es un fallo del engine.

## api_key: ponerla a nivel de PROVIDER en los perfiles Hermes

El motor exige una clave own (`--api-key ninfer` en el comando). En los perfiles Hermes (default y localai) la clave debe estar en `providers.<proveedor>.api_key` (p.ej. `ninfer-v100: api_key: ninfer`) y también en el bloque model/default que se resuelva por alias — el alias `ninfer` sin api_key propia hereda del provider, y si el provider no la declara, la petición sale con clave vacía → denegada. Editar los config de Hermes por python/yaml o `hermes config` (la herramienta patch se niega a tocar archivos de config de Hermes); guardar backup `*.bak-*` antes.

## Router multi-modelo, benchmark

7 modelos en `--models-dir` (qwen38-35b-a3b-distill[-noproposal], inkling2-mini-q8, Ternary-Bonsai-2-27B, swift-orcarouter-dflash2-nvfp4 + los que se añadan). Las flags de modelo que antes iban en `ninfer-router.ini` por seccion ahora son parte del contrato del artefacto/CLI.

Bench (V100, ashalliants 0.21.0) — tabla de referencia para elegir modelo:

| Modelo | Decode | Prefill | Nota |
|---|---|---|---|
| qwen38-35b-a3b-distill(-noproposal) | **~130 tok/s** | 312-426 | MoE de referencia, mejor tool calling, el ganador para Hermes |
| qwen3.6-35b-a3b | 127,8 | 69,3 | (si sigue) |
| inkling2-mini-q8 | 73 | ~20 | "smart", medio |
| qwen3.8-27b | ~36 | 113-180 | denso de referencia |
| qwen3.8-27b-nvfp4-qad | ~30 | 17,5 | cuantizado, ~ime más grande que el estándar |
| Ternary-Bonsai-2-27B | ~26 | 9,7 | ternario, el más lento |
| swift-orcarouter-dflash2-nvfp4 | 61 decode | 200-600 | optimiza DECODE (speculative), NO prefill; prefill lento en prompts largos es esperado |

Eleccion para Hermes: **qwen38-35b-a3b-distill** (decode alto + buen prefill + tool calling). El orcarouter solo merece la pena si la carga son muchas peticiones cortas donde el decode especulativo compensa el prefill (V100+USB4 limita la banda). El MoE 35B da ~4x el decode de un 27B denso.

Incompatibles con ashalliants 0.21.0: gemma-4-31B (`bos_token_id` config) y Flash-Next/Qwen4Exp (`output_gate_type` más nuevo que el binario).
