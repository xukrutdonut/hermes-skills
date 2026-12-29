# Reportar el progreso de un ciclo en marcha ("¿cómo va wp-editor?")

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


El usuario quiere cifras, no narrativa: **N/M procesadas**, propuestas ya guardadas, ritmo,
ETA, estado del modelo/GPU e incidencias que el ciclo ya absorbió. Nada de recaps del stack.

```sh
CID=$(ssh arkantu@192.168.0.105 "docker ps -q -f name=wp-editorial_reviewer | head -1")
# progreso: última línea «[159/207] 🚀 Procesando #ID»
ssh arkantu@192.168.0.105 "docker logs $CID 2>&1 | grep -aoE '\[[0-9]+/[0-9]+\] 🚀 Procesando' | tail -1"
# arranque del ciclo y tamaño de lote
ssh arkantu@192.168.0.105 "docker logs -t $CID 2>&1 | grep -a 'INICIANDO' | tail -1"
# propuestas guardadas (total) y entradas distintas reelaboradas
ssh arkantu@192.168.0.105 "docker logs $CID 2>&1 | grep -ac 'Propuesta de versión guardada'"
ssh arkantu@192.168.0.105 "docker logs $CID 2>&1 | grep -aoE '\[[0-9]+\] ✓ Artículo reelaborado' | grep -oE '[0-9]+' | sort -u | wc -l"
```

Calcula ritmo y ETA con `python3`, nunca a ojo (`(total-done)/rate`). Salud del backend:
`curl -s http://192.168.0.100:1234/api/v0/models` filtrando `state=="loaded"` (deben estar el 35B
y el VLM) + `nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader`.

Incidencias normales que NO son un ciclo roto: `Error SCP` (túnel gluetun) al principio del
ciclo, `HTTP Error 429` de LiteLLM resuelto en el reintento 2/2 y errores MCP de Zotero
puntuales. Clasifícalas antes de alarmar:

```sh
ssh arkantu@192.168.0.105 "docker logs $CID 2>&1 | grep -aE '\[WARN\]|descartado|Error' | sed 's/^ *//' | sort | uniq -c | sort -rn | head"
ssh arkantu@192.168.0.105 "docker logs -t $CID 2>&1 | grep -a 'Error SCP' | tail -3"   # ¿timestamps viejos?
```

- **`docker logs -t` imprime UTC**; el banner `INICIANDO CICLO ...` y tu reloj van en
  Europe/Madrid (UTC+1/+2). Un log que «parece de hace una hora» puede ser de hace un minuto:
  compara con `date` antes de declarar el ciclo muerto o parado.
- **`TEST_MODE` activo** obvia la franja nocturna 23:00-07:00 y el probe de GPU idle, así que el
  ciclo corre a mediodía. Míralo en el env (`docker service inspect ... | grep TEST_MODE`) y
  dilo en el reporte en vez de presentar como normal un ciclo fuera de horario.
- Ritmo con ninfer qwen3.8 (`NUM_WORKERS=2`): ~220/h con el pipeline de
  referencias barato (334 en ~1,3 h). **Con el filtrado pesado de referencias
  (`limit*3` candidatos, cada uno con metadata + API directa + DOI + probe de PDF)
  y los dos deseos blandos que fuerzan retry (acordeón y citas), ritmo medido
  ~1,5-1,9 entradas/min (≈90-110/h), o sea 334 en ~2-2,5 h.** La estimación
  inicial con ese pipeline (2 min/entrada, 10 h) fue pesimista por 5x: Zotero
  añade segundos por entrada, no minutos, y sigue mandando el LLM. Da el ETA
  midiendo los primeros minutos del código que está corriendo, nunca con el
  histórico ni con el de otra rama del pipeline. Con LM Studio en la V100 era ~33/h
  (=1 worker) / 75/h (=2 workers). El pase de medios (`run_media_cycle()`) va al
  final del ciclo, no en paralelo.

