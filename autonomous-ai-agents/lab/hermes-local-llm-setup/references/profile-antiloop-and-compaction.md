# Antiloop y perfil local (Hermes → motor local)

## El compactador es la causa raíz de un contexto que crece sin freno

Síntoma: el agente llega a 180-190k de `prompt_tokens`, genera decenas de miles de tokens y corta
con `finish=cut`. No es que falte umbral: es que la compactación **falla en silencio**.

Comprobar `auxiliary.compression` del perfil (`~/.hermes/profiles/<perfil>/config.yaml`):

- Si apunta a un modelo diminuto (350M-3B) no puede resumir 90k tokens: el resumen sale basura y
  el contexto no baja.
- Si apunta a un servicio que está caído (contenedor en `Restarting`), `max_attempts` se agota y
  el agente sigue creciendo como si no hubiera compactación.
- Poner `provider: auto` (usa el modelo principal del perfil, ya cargado y con prompt cache) y
  `model: ''`.

**Excepción: el modelo principal es un MoE con expertos en host (Mistral 5 Nano en la V100).**
Con `provider: auto`, `title_generation` y `compression` caen en el modelo principal: comparten su
único slot y sus ~14 hilos de CPU. En `agent.log` se ve `Auxiliary title_generation: using custom
(mistral5-nano)` y en el journal `req#N started ... thinking template default` con `max output` de
decenas de miles; una micro-compresión llegó a 7.859 tokens / 148 s. Además, sin `--structured-output`
en el motor, el título falla con `HTTP 400 response_format_not_supported` y la compresión no tiene
`max_tokens` razonable. Para este caso: enrutar `auxiliary.title_generation` a un servidor rápido
aparte que respete `json_schema` (p. ej. llama-server `:8081`, `qwen3-4b-rx480`, Bearer
`HERMES_DELEGATION_API_KEY`), fijar `auxiliary.<task>.reasoning_effort: none` y no usar un 4B para
comprimir contextos largos (resumen basura); antes de tocar, revisar los `Auxiliary ...` de
`agent.log` para ver a qué endpoint fue cada tarea.

Ajustes que sí mueven la aguja: `threshold: 0.30-0.40`, `target_ratio: 0.20`, `protect_last_n: 12`.
Pero el producto **ventana declarada x threshold** es lo que importa: si el motor anuncia 256k y el
perfil declara `context_length: 262144`, `0.3` no compacta hasta ~78k tokens — minutos de prefill
en un modelo local antes de la primera compactación. Baja la ventana declarada a 65536
(`model.context_length`, `model.aliases.<alias>.context_length` y
`model_overrides.custom.<served-model-id>.context_window`, que gana sobre lo que anuncia `/v1/models`)
y sube el umbral a `0.4`, porque con la ventana a la mitad el mismo umbral compactoría el doble de
a menudo. El `--ctx-size` real del motor no se toca: solo cambia el presupuesto de Hermes.

## Presupuesto de prompt: recortar tools y medirlo de verdad

`hermes -p <perfil> prompt-size --json` da el peso de system prompt + esquemas (`input_tokens` real se
confirma con `-z ... --usage-file`). Palancas, de mayor a menor efecto en el perfil localai:

1. `platform_toolsets.cli` a lo mínimo útil (file, terminal, web, skills, todo, clarify, delegation).
   Quitar `memory` es el mayor ahorro (fact_store 8.6 KB + tool memory 2.6 KB + sección Holographic
   del system prompt ~5.6 k chars); quitar `skills` NO quita el índice de skills del prompt.
2. `tools.tool_search.defer`: mover esquemas detrás de tool_search/tool_describe/tool_call
   (delegate_task, execute_code, skill_manage, skill_view/skills_list, process_manage, todo_list,
   web_extract). Mantiene la capability. Las tools de plugins (fact_store, fact_feedback) NO se
   deferran aunque las nombres: la única forma de quitar fact_store es desactivar el toolset memory.
3. MCP (zotero/wordpress) ya van diferidos solos; no cuestan esquemas.

Medir prefill en frío sin cache: el motor cachea por prefijo, así que dos variantes seguidas se
reutilizan. Truco: añadir un nonce al final de `~/.hermes/profiles/<perfil>/SOUL.md` (va al inicio
del tier stable) antes de cada prueba y restaurarlo después; leer `llamacpp:prompt_tokens_total` y
`llamacpp:prompt_seconds_total` en `http://127.0.0.1:8090/metrics` (Bearer del API key) antes y
después. En la V100 ~1.3-1.6 k tok/s de prefill. `hermes config set` de una clave no toca las
demás, pero si pruebas variantes de `defer` acuérdate de reescribir la lista completa al final.

## `hard_stop` del bucle de herramientas viene apagado

`tool_loop_guardrails.hard_stop_enabled: false` deja el bucle sin freno real: las advertencias
salen pero el agente repite la misma herramienta. Poner:

```yaml
tool_loop_guardrails:
  warnings_enabled: true
  hard_stop_enabled: true
  warn_after:      {exact_failure: 2, same_tool_failure: 2, idempotent_no_progress: 2}
  hard_stop_after: {exact_failure: 4, same_tool_failure: 4, idempotent_no_progress: 4}
```

## El antiloop de generación va en el motor, no en el perfil

Un bucle de párrafo (miles de tokens repitiendo la misma idea, `finish=cut` por contexto) no lo
para ningún guardrail de herramientas. Palancas en el motor local:

- RustingStrata: `--presence-penalty 1.5` (la recomendación de Qwen contra loops), `--repeat-penalty 1.1`,
  `--penalty-last-n -1` (mira toda la respuesta, no los últimos 64 tokens), `--dry-multiplier 0.8`
  (el único que corta loops de párrafo; presence penalty no los ve) y `--max-tokens 16384`.
  Necesitan `temp > 0`: si el cliente manda `temperature: 0` no actúan; `--force-sampling` ignora
  el sampling del cliente y los hace valer siempre.
- NInfer: `--reasoning-loop conclude` (+ `--no-thinking` si no quieres razonamiento).

## `config.yaml` del perfil: se lee al arrancar el agente

Editar el YAML no cambia la sesión en curso ni el gateway vivo: hay que reiniciar el gateway de ese
perfil. Varios perfiles pueden compartir el mismo PID (`hermes gateway list`), así que un reinicio
puede afectar a más de un perfil: avisar antes, y recordar que al recrear el contenedor del motor se
pierde la caché de prompt en RAM (el siguiente turno repaga el prefill).
