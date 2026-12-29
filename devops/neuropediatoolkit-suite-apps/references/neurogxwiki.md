# NeuroGenWiki — arquitectura y operación

Generador: `~/workspace/neurogxwiki/build_wiki.py` → `site/` estático, servido por nginx:alpine del servicio swarm `neurogxwiki_neurogxwiki` en `.105` (bind mount `~/neurogxwiki-site/`, puerto 8110, constraint al manager). Fuente única: `apps/knowledgebase/data/api_data.json` + caches `data/cache/genes_to_disease.txt` (gen→enfermedad) y `phenotype_to_genes.txt` (fenotipo→genes).

## Páginas

- `/gene/<SYM>.html` — 4.413 genes. Secciones: Resumen (LLM si existe, si no plantilla `describe()`), Enfermedades asociadas, Fenotipos, Síntomas, Dominios, ClinGen, Diagnóstico, Tratamiento, Notas, ACMG, Reactome, Diagrama, Fuentes (badges enlazados).
- `/group/<id>.html` — 65 grupos.
- `/disease/<ID>.html` — ~11.200 enfermedades OMIM/ORPHA con tabla de genes asociados (asociación, herencia, ClinGen), fenotipos agregados y tratamiento. Título = primer fenotipo de los genes asociados.
- `/phenotype/<HP_ID>.html` — ~12.000 términos HPO con genes anotados y enfermedades.
- `/diseases.html`, `/phenotypes.html` — índices A-Z con anclas por letra.
- Búsqueda client-side sobre `assets/search.json`.

## Resumen LLM

`gen_summaries.py` (mismo directorio): lote reanudable sobre `llm_summaries.json` (escribe cada 25 genes; salta los ya hechos). Modelo: ninfer local `http://127.0.0.1:8090/v1/chat/completions`, id `qwen4-35b-a3b`, sin api-key — corre en Khazad-dum, NO en `.105`. 4 workers → ~0,8 gen/s (~90 min para el panel completo). Prompt: neurólogo pediatra, 2-4 frases en español, sin markdown, sobre una hoja de hechos estructurada (grupos, herencia, mecanismo, fenotipos, síntomas, ClinGen, WU, tratable, Reactome, notas). `build_wiki.py` usa el resumen LLM si el símbolo está en el JSON; si no, plantilla.

## Wikilinks

`linkify()` sobre textos planos: símbolos de gen (regex con word-boundary sobre los 4.413 símbolos), `OMIM nnnnnn`, `ORPHA nnnn`, `HP:xxxxxxx`. Nombres de fichero con `:` sustituidos por `_` (`safe()`); los hrefs usan la forma con `_`.

## Automatización

`rebuild.sh` (en `~/workspace/neurogxwiki/` y copia en `~/.hermes/scripts/neurogxwiki-rebuild.sh`): sha256 de `api_data.json` vs `.last_hash`; solo regenera + rsync si cambió; imprime una línea solo cuando hay cambio → sirve como monitor de cron (`no_agent=true`, script relativo a `~/.hermes/scripts/`). Log en `rebuild.log`.

Despliegue manual: `python3 build_wiki.py && rsync -a --delete site/ arkantu@192.168.0.105:~/neurogxwiki-site/`. Los SVG de `diagrams/` se copian excluyendo `vendor/`, `pdb/` y `*.py`.

## Verificación

`curl` a `/index.html`, `/diseases.html`, `/phenotypes.html` (200) y una página de gen concreta comprobando Resumen, Enfermedades asociadas y badges de Fuentes; una enfermedad concreta (`/disease/OMIM_312750.html`) y un fenotipo (`/phenotype/HP_0010721.html`).
