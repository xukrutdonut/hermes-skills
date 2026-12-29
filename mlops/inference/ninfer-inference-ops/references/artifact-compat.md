# Compatibilidad de artefactos .ninfer (v2 vs v3, 1.7.x)

El runtime no adivina: el artefacto declara un indice y el build tiene que conocer esa forma. Cuando
el motor muere a los 0,5 s en `planning runtime` con `missing Use <tensor>@<tensor>`, el problema esta
en el par (artefacto, build), no en los flags.

## Leer la cabecera y el indice

```
offset 0  : 8 bytes de magic   "NINFER\x00\x02" (v2) / "NINFER\x00\x03" (v3)
offset 8  : u32 LE = longitud del JSON del directorio
offset 12 : JSON del directorio (identity + objects[])
```

```python
import json, struct
f = open(path, 'rb'); head = f.read(12)
magic, length = head[:8], struct.unpack('<I', head[8:12])[0]
dir_json = json.loads(f.read(length))
print(magic, dir_json['identity'], len(dir_json['objects']))
```

`identity` = `{"model_id": ..., "weights_id": ...}` (p.ej. `qwen3.6-35b-a3b` + `groupwise-int`);
`objects[]` trae `name`, `kind` (`tensor` / `resource`), `encoding`, `offset`, `bytes`.
Mirar los nombres de `text/layers/0/` dice de golpe que layout es: un v2 con MoE fundido trae
`moe/routed_gate_up`, `moe/routed_down`, `moe/shared_gate_up`, `moe/router_shared_gate`; un v3 trae
`moe/experts/<N>/gate|up|down` ya separados.

## Whitelist v2 del repo (src/artifact/v2_directory.cpp)

El build solo traduce v2 a v3 si `(model_id, weights_id, numero de objetos)` esta en `kKnownInputs`:
`qwen3.6-27b/groupwise-int` 1124, `qwen3.6-27b/nvfp4` 1307, `qwen3.8-27b/groupwise-int` 1124|1190,
`qwen3.8-27b/nvfp4` 1124|1190, `qwen3.6-35b-a3b/groupwise-int` 940. Fuera de la lista el motor pide el
upgrade offline en vez de adivinar; dentro de la lista, el mapeo usa heuristicas fijas (256 expertos,
`17408` filas de MLP, `nv`/`h`/`vg` de GDN), asi que otra revision del mismo modelo puede seguir
fallando aunque el conteo cuadre.

## Upgrade v2 -> v3 sin re-descargar

```bash
python3 tools/upgrade_ninfer_v2_to_v3.py models/IN.ninfer models/OUT-v3.ninfer
```

- Solo stdlib, reescribe el directorio y copia los bytes de pesos tal cual (no recalcula cuantizacion).
- Instala la chat template mantenida y marca provenance `upgraded_from` (el camino en memoria del
  propio motor marca `read_as_v2`).
- Coste: ~5 min para 21 GB, casi todo I/O (CPU ~1 %, RSS ~80 MB). Reservar 2x el tamano del fichero.
- No crea el fichero de salida hasta bien avanzado: si a los pocos minutos no hay `OUT`, comprobar que
  el proceso sigue vivo antes de relanzar.

## Orden de diagnostico recomendado

1. `xxd -l 8 modelo.ninfer` y leer el indice con el snippet de arriba: modelo, layout, conteo.
2. Comparar con `kKnownInputs` y con lo que pide el plan en el error.
3. Reproducir con el CLI pelado (sin `--spec`, sin `--vision`, sin `--kv-dtype`): si falla igual, no es flags.
4. Convertir con el tool y volver a probar; si sigue fallando, es revision/quant/graft -> cambiar de artefacto.
5. Solo entonces valorar bajar otro `.ninfer` (21 GB, ~35 min con aria2 `-x8 --async-dns=false`).
