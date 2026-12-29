# ACMG automation (auto-acmg) and the Semi-Automated criteria panel

## Topology
- Service `reev-auto-acmg`, code in `/auto-acmg/src`, API `:3017`, network `reev_reev`.
- Generic criteria: `/auto-acmg/src/seqvar/auto_<criterio>.py` (`auto_pm2_ba1_bs1_bs2.py`, `auto_pp3_bp4.py`, `auto_ps1_pm5.py`, ...).
- Panel/VCEP predictors: `/auto-acmg/src/vcep/<panel>.py` (p. ej. `rasopathy.py`). Se eligen por gen/panel y **sobrescriben** los genéricos.
- Interpreter: `/auto-acmg/.venv/bin/python` con `-e PYTHONPATH=/auto-acmg -w /auto-acmg`. El `python3` del sistema no tiene `httpx` y el contenedor no trae `curl`.

## Regla 1 — parchea la RUTA EFECTIVA, no el módulo genérico
Un gen de panel (LZTR1 → RASopathy) se evalúa con el predictor VCEP, que reimplementa PM2/BA1/BS1/BS2 con su propia copia de la lógica de AF. Un patch en `/auto-acmg/src/seqvar/` no cambia nada para ese gen.
- Diagnóstico: `GET :3017/api/v1/predict/seqvar?variant_name=<VCF-like>&genome_release=GRCh37` y mira los `summary` de los criterios; los textos "Not applicable for the gene" / "for HGNC:<id>" delatan que el predictor de panel está activo.
- Localiza la duplicación: `grep -rn "Not applicable for the gene" /auto-acmg/src` y `grep -rn "def _get_af\|def _get_control_af" /auto-acmg/src`.
- Aplica el mismo fix en el fichero de `vcep/` y móntalo `:ro` en el compose junto a los de `seqvar/`.

## Regla 2 — `af == 0.0` no es "sin datos"
En gnomAD GRCh37 v2.1.1 la cohorte `controls` trae `raw = {ac: None, an: 109406, af: None}`: `_get_af` devuelve **0.0** (ausente en la cohorte), no `None`.
- `if not af:` descarta 0.0 → "No allele frequency data found" y PM2 nunca se marca. Usa `if af is None:`.
- Cascada de extractores: `afGrpmax` → `afPopmax` → `raw.af`.
- PM2 se marca cuando `af <= thresholds.pm2_pathogenic`, NO cuando *falta* la cohorte de controles (`not self._get_control_af(...)` era el bug de la copia VCEP).

## Cómo triar la respuesta
`prediction.criteria` es un **dict** indexado por nombre en minúsculas (`pvs1, ..., pm2, ..., bp4`), no una lista. Estados: `applicable`, `not_applicable`, `not_automated`, `failed`, `deprecated`.
```python
import json, collections
c = json.load(open('/tmp/acmg.json'))['prediction']['criteria']
print(collections.Counter(v['prediction'] for v in c.values()))
for k, v in c.items():
    print(k, v['prediction'], (v.get('summary') or '')[:160])
```
`applicable == 0` es un bug hasta que se demuestre lo contrario: revisa la ruta efectiva (Regla 1) antes de aceptarlo como respuesta.

## Persistencia de los patches
- Copia editable en `volumes/auto-acmg-patches/`, montada `:ro` sobre `/auto-acmg/src/...` en el compose. Confirma la ruta real de esa carpeta con `docker inspect reev-auto-acmg --format '{{json .Mounts}}'` — el compose vivo no siempre es `~/workspace/reev` (hay stacks con `~/produccion/reev`).
- `docker compose up -d --force-recreate auto-acmg` tarda más que el timeout del terminal: lánzalo en background y verifica después con `docker ps --filter name=reev-auto-acmg` + `grep -c "if af is None" /auto-acmg/src/...`.
- No hay copia alternativa del código en site-packages ni en cache (`find / -xdev -name auto_pm2_ba1_bs1_bs2.py`): si el patch no tiene efecto, es la ruta efectiva, no un fichero fantasma.

## Frontend: de dónde salen los switches
- El panel Semi-Automated ACMG llama `GET /internal/remote/acmg/?release=hg19&chromosome=<c>&position=<p>&reference=<r>&alternative=<a>` (prefijo `API_INTERNAL_BASE_PREFIX = '/internal/'`), servido por el backend en `:8200`, **no** `:3017`. Respuesta plana `{pvs1: false, ..., pm2: true}`.
- Si esa URL devuelve `index.html`/HTML en vez de JSON, la ruta es incorrecta (el SPA contesta 200 a cualquier path) — es el síntoma de "la UI no marca nada".
- Ids de los switches (24, en orden): `#switch-53` PVS1, 60 PS1, 67 PS2, 74 PS3, 81 PS4, 88 PM1, **95 PM2**, 102 PM3, 109 PM4, 116 PM5, 123 PM6, 130 PP1, 137 PP2, 144 PP3, 151 PP4, 158 BA1, 165 BS1, 172 BS2, 179 BS3, 186 BS4, 193 BP1, 200 BP2, 207 BP3, 214 BP4. Lee `.checked` del checkbox, no busques el texto del criterio (aparece también en las líneas de compensación y en la grilla manual).
- Verifica en la página real (`http://192.168.0.100:8200/seqvar/<id>`) leyendo `document.getElementById('switch-95').checked` y una captura del panel; no des por bueno un HTTP 200 ni el texto de la card.

## "Marca menos criterios que VarSome" — cómo explicarlo sin inventar
Antes de tocar umbrales, cita el `summary` de cada criterio:
- **PP3/BP4**: el predictor VCEP usa umbrales estrictos (p. ej. REVEL 0.7 para PP3, 0.3 para BP4); VarSome apoya PP3 en metaRNN/BayesDel, que este predictor no consume.
- **PP2/PM1**: restringidos por gen en el VCEP → `not_applicable` legítimo.
- **PS1**: sólo se cumple si existe otro cambio nucleotídico en el mismo codón con cambio de aminoácido patogénico conocido.
- **PVS1**: no aplica a missense.
- dbNSFP sí está cargado en annonars (4.5a grch37, ~50 G) y sí anota la variante; lo que falta son los scores Ada/RF que usa la parte splice. Consulta siempre con la **base correcta** (`reference=` del alelo ref de la variante; una base equivocada devuelve `dbnsfp: None` y parece un dataset ausente).
