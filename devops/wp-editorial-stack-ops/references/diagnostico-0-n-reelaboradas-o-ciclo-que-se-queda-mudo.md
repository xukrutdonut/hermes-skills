# Diagnóstico: "0/N reelaboradas" o ciclo que se queda mudo


- Síntoma en `docker logs wp-editorial_reviewer`: `Procesando #ID ...` y
  nada más durante 15-30 min, `Output descartado: N palabras vs M
  originales` repetido, y al final `0/x reelaboradas` con `timed out`.
- No es el pipeline: es OVMS. Comprueba en `.100`:
  `curl -m 10 http://192.168.0.100:8006/v1/models` (responde) y luego un
  chat mínimo; si el chat no contesta ni en 120 s, el scheduler está
  bloqueado.
- Causa habitual: una petición huérfana pidiendo un modelo que **no está
  en `config.json`** (p. ej. `Qwen3-1.7B-int4-ov`) → el modelmanager la
  reintenta cada segundo (`No version found for model in path:`) y ocupa
  el scheduler; los clientes nuevos se encolan y expiran. OVMS tampoco
  cancela generaciones al desconectarse el cliente, así que cada timeout
  del reviewer deja otra huérfana: el problema se autoalimenta.
- Arreglo: `docker restart ia-gpu-intel-openvino` (limpia la cola) y
  verificar `/v1/models` + un completion corto antes de tocar el
  reviewer. A los ~90 s de reiniciar, 4B responde en <1 s y el 30B con
  ~1500 tokens de prompt en ~10 s; si eso no se cumple, no es cuestión
  del editorial.
- **Quitar el tope diario**: `remaining_quota()` es
  `max(0, DAILY_LIMIT - contador)`, así que `DAILY_LIMIT=0` NO significa
  ilimitado (deja el ciclo en `Límite diario alcanzado` y lo omite). Pon un
  valor grande: `docker service update --env-add DAILY_LIMIT=1000000
  --env-add BATCH_SIZE=400 --force wp-editorial_reviewer` (y sincroniza
  `~/wp-editorial-stack.yml`, que no define `DAILY_LIMIT` y por defecto cae a
  10). El lote real por ciclo es `min(BATCH_SIZE, quota)` y el fetch del
  backlog es `min(BATCH_SIZE, quota)` también: con BATCH_SIZE=400 y ~180
  pendientes entra todo en un ciclo. Ritmo medido con NUM_WORKERS=1 y la V100:
  ~1,8 min/entrada (~33/h), o sea ~5,5 h para 180.
- Reinicia el reviewer (`docker service update --force --detach
  wp-editorial_reviewer`) para no esperar la hora del ciclo; el primer
  ciclo tarda ~7 min porque el gate de enriquecimiento descarta la
  primera salida corta y reintenta (comportamiento correcto, no error).
