# Reparar un seqrepo truncado (dotty / mehari)

Aplica cuando `to-spdi` o `mehari /seqvars/csq` devuelven `HGVSDataNotAvailableError:
Failed to fetch NC_xxxxxx from SeqRepo ... (error when opening file ...)` o
`500 prediction failed: sequence operation failed`, y solo para algunos
cromosomas.

## 1. Confirmar que es corrupción y no permisos

No te fíes de `ls -l` ni de regenerar índices: un `.fa.bgz` truncado se ve
perfecto. La prueba es descomprimir el fichero entero en streaming y esperar el
fallo a mitad:

```python
import gzip
with gzip.open(path, "rb") as f:
    while f.read(1 << 22):
        pass          # BadGzipFile: CRC check failed / invalid distance too far back
```

Un `zlib.decompressobj` alimentado por trozos sueltos da falsos positivos
(*incorrect header check* a los 2 MB incluso en ficheros sanos): usa `gzip.open`
sobre el fichero completo.

Auditoría de los cromosomas de ambos ensamblados, para reejecutar desde dentro
del contenedor (`docker cp` + `docker exec -d`, ~30 min sobre sshfs):
`scripts/seqrepo-integrity-check.py`. Los ficheros son *batches* compartidos:
un solo `.fa.bgz` roto tumba varios cromosomas y puede afectar a los dos
ensamblados a la vez.

## 2. Traer los ficheros buenos (solo los rotos)

```bash
rsync -a --partial --timeout=120 --contimeout=60 \
  rsync://dl.biocommons.org/seqrepo/<snapshot>/sequences/<relpath> \
  <staging>/sequences/<relpath>
```

- `<snapshot>` es el nombre del directorio de datos (p. ej. `2024-12-20`); el
  módulo se lista con `rsync --list-only rsync://dl.biocommons.org/seqrepo/`.
- Por HTTP (`https://dl.biocommons.org/...`) NO sirve: redirige a
  `human-verify.html` (bot wall). rsync es la única vía.
- El servidor limita ~0,2 MB/s por conexión y corta con
  `timeout waiting for daemon connection` si lo martilleas. Lanza un rsync por
  fichero con reintentos (6 intentos, `sleep 10` entre ellos) en vez de un solo
  rsync masivo: uno grande muere a la primera caída y pierdes el progreso de los
  demás. Cuatro streams en paralelo multiplican el ancho de banda (0,19 → 0,75
  MB/s); no abuses más o te bloquea.
- Verifica CRC de CADA fichero antes de instalarlo. Nunca instales a ciegas y
  luego "a ver si arranca".

## 3. Instalar y regenerar índices

```bash
cp -f staging/<relpath> <seqrepo>/sequences/<relpath>
rm -f <seqrepo>/sequences/<relpath>.fai <seqrepo>/sequences/<relpath>.gzi
samtools faidx <relpath>      # .fai
bgzip -r <relpath>            # .gzi
```

- Los `.fai`/`.gzi` viejos corresponden al contenido truncado: hay que borrarlos,
  no basta con sobrescribir el `.fa.bgz`.
- La imagen de dotty NO trae `samtools`/`bgzip`: instálalos en el host
  (`apt-get install -y --no-install-recommends samtools tabix`) y ejecuta el paso
  desde el host sobre el bind del seqrepo.
- Ruta útil: `<seqrepo>/sequences/db.sqlite3` (`seqinfo`: `seq_id`, `relpath`) y
  `<seqrepo>/aliases.sqlite3` (`seqalias`; el namespace de RefSeq es **`NCBI`**,
  no `RefSeq`) permiten saber qué accesiones viven en cada shard antes de
  decidir si un fallo importa. Shards con solo `XM_`/`XR_` predichos o parches
  `NC_0609xx` no bloquean la resolución de transcritos `NM_`.

## 4. Reiniciar y verificar

```bash
docker restart reev-dotty        # ~90 s cargando los cdot JSON antes de responder
docker exec reev-backend python -c "import httpx;print(httpx.get('http://dotty:8080/api/v1/to-spdi',params={'q':'NM_004992.4:c.397C>T','assembly':'GRCh38'},timeout=180).json())"
```

Criterio de éxito: varias HGVS de genes distintos resuelven en el ensamblaje
afectado y las coordenadas cuadran con las conocidas (MECP2 R133C →
GRCh38 X:154031431 G>A; APOE rs429358 → GRCh38 19:44908684 T>C). Comprueba
también que `alt` no es `.` en ninguna respuesta.

## Lo que NO hay que hacer

- No borres el paquete entero ni re-descargues el snapshot completo (~15 GB a
  0,3 MB/s) si solo fallan unos ficheros.
- No "arregles" con `--ignore-errors`, symlinks nuevos ni flags de pysam.
- No concluyas que es sshfs/permisos por el texto `No such file or directory` del
  error de pysam: es el mensaje de cierre de un BGZF corrupto.
