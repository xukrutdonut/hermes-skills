# Prefill de RustingStrata y su comparación con otros motores

## RS se despeña pasados ~20k tokens de prompt

Medido en la V100 con Qwen4-35B-A3B Q4_K_M, `max_tokens=1`, prompts sintéticos únicos:

| Prompt | RS 1.8.4 | NInfer (prefill-cublas) |
|---|---:|---:|
| 5.148 tok | 1.535 | 1.698-1.734 |
| 20.874 tok | 1.552 | 2.261-2.350 |
| 84.092 tok | **936** | **2.313-2.345** |

Consecuencia práctica: para documentos largos RS pierde 2,5×; para prompts cortos la diferencia es
del 10-15 %. Si el usuario se queja del prefill, lo primero es preguntar a qué longitud de contexto.

## Medir sin engañarse

- `/api/stats` da `live_prefill_tok_s` mientras prellena y `recent[]` con `prefill_ms`,
  `prompt_tokens`, `cached_tokens`, `system_tokens` por petición terminada. Calcula de ahí, no del
  `wall` del curl: con un solo slot, la cola de otro cliente entra en el tiempo.
- Atribuye por `at` (timestamp), no por "petición con pocos tokens": ese filtro engancha una petición
  ajena y produce un número falso.
- `system_tokens` de un agente con muchas herramientas ronda 26k: cada turno los paga. Recortar
  herramientas mueve el prefill percibido más que cualquier flag.
- Anota clock/temp/vatios por ejecución. El guardián térmico capa a 120 W desde 78 °C y el reloj pasa
  de 1.380 a ~930 MHz; sin ese dato, dos cifras no son comparables.

## Flags que sí y que no

- Sí: `--cache-ram` grande (evita repaginar el GGUF mapeado; los cuelgues con stack
  `filemap_fault → io_schedule → folio_wait_bit_common` desaparecen), `--kv f16` frente a `q4`
  (quita el dequant por token y arregla el loop de repetición en contexto largo), MTP sobre drafter
  externo (DFlash2 añade un forward GQA de 5 capas por token propuesto y es más lento).
- No: el tamaño de `--chunk`/`--prefill-chunk` (4096/8192/16384 dentro del ruido).
