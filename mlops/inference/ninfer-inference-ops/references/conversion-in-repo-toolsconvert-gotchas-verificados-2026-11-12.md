# Conversion in-repo (tools/convert) — gotchas verificados 2026-11-12

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


El converter vive en el runtime vivo `~/produccion/ninfer-v100/tools/convert` (paquete: corre como
`python -m tools.convert` desde el root del repo; `src/tools/convert` NO existe). Se ejecuta con el
venv de conversion **`~/venvs/v100/bin/python`** (torch 2.14.1+cu126, CUDA ok en la V100) — NO con
el `python3` del sistema (3.14.8) que carece de gguf, ni con `~/.local/bin/python3.11` (pelado, sin
torch). Alternativa verificada si ese venv no está: crear `~/produccion/ninfer-v100/.venv-convert`
con `python3 -m venv` + `pip install gguf safetensors numpy tqdm sentencepiece` + `torch --index-url
https://download.pytorch.org/whl/cpu` (CPU basta para listar recipes y convertir; las recipes se
enumeran con `python -c "from tools.convert.official_recipes import RECIPES; print(list(RECIPES))"`
desde la raíz del repo — la lista NO incluye `inkling2_gguf` en main, esa receta vive en la rama
`inkling2` ya mergeada en el historial).

- Dependencias del convert en ese venv: `gguf`, `safetensors`, `transformers` (instalar via
  `$V -m pip install`; hay que añadir `torch`/`numpy` si corren en otro venv).
- Un `--components text,vision,mtp` necesita DOS ficheros de preprocessador junto a los pesos REALES
  de la repo HF: `preprocessor_config.json` y `video_preprocessor_config.json`. No vienen en la lista
de descarga de shards: si `resources.py load_resources` da `FileNotFoundError: .../preprocessor_config.json`
o `.../video_preprocessor_config.json`, bajarlos de `.../resolve/main/` (existen: HEAD da 307).
- Sintoma **`invalid source range`** en la conversion = un shard `.safetensors` TRUNCADO de una
descarga aria2 interrumpida, casi siempre el que arrastra un `.safetensors.aria2` colgado junto a su
fichero final. Verificar tallas por shard contra las sanas (impares ~3.43 GB / pares ~3.30 GB en el
35B-A3B; un shard corto ~3.0-3.1 GB delata el truncado): `python3 -c "import os;print(os.path.getsize(f)/1e9)"`
y/o la presencia del `.aria2`. Borrarlo (`rm f f.aria2`) y re-bajar ESE shard limpio (lista de una
entrada, `-x8 -s8 --async-dns=false`), no reanudar incremental sobre el truncado.
- La receta `qwen3_6_35b_a3b` acepta la config qwen3_5_moe de los distills 35B-A3B (hidden 2048,
vocab 248320, 40 capas, 256 expertos) — sirve para el `empero-ai/Qwen3.8-35B-A3B-Distill`.
- **Sin `--proposal` el artefacto NO sirve `--lm-head-draft`**: arranca ok, pero `--spec mtp`
  + `--lm-head-draft` muere en ~1 s con `selected proposal head is absent from artifact`. Un
  `--components text,vision,mtp` convierte la torre MTP pero NO la proposal head (shortlist
  indexada, ~2 objetos extra: 887/bloopers = with proposal 889). Para que el motor draftee con la
  proposal head optimizada (mas rapido) hay que pasar `--proposal` AL convert. Sin ese flag el
  fallback correcto en el serve es QUITAR `--lm-head-draft` (el engine draftea entonces por el
  output head completo): funciona, medida ~13 % menos decode (distill 118.7 vs 135.0 tok/s).
- **Re-convertir sobre el mismo artefacto exige borrar DOS ficheros**: el `.ninfer` Y su
  `models/<nombre>.ninfer.conversion.json`. El convert aborta con
  `FileExistsError: conversion output already exists: ...ninfer or ...ninfer.conversion.json`
  solo con que el reporte JSON siga ahi, aunque ya hayas movido el `.ninfer`. `rm` de ambos antes
  de relanzar.
- Comando tipo (incluye `--proposal` para soportar `--lm-head-draft`):
  `cd ~/produccion/ninfer-v100 && ~/venvs/v100/bin/python -m tools.convert --model models/<dir> \
  --recipe qwen3_6_35b_a3b --proposal --components text,vision,mtp \
  --source mtp=models/<dir>/model-mtp.safetensors \
  --resource chat_template.jinja=tools/chat_templates/qwen3_6.jinja \
  --name <nombre> --out models/<nombre>.ninfer`

