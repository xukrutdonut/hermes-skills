---
name: reev-genomic-stack-ops
description: Use when diagnosing or restoring the REEV genomic stack.
---

# REEV genomic stack operations

## Layout (verify before assuming)
- Credenciales (rotadas 2026-11-03 tras filtrarse en el historial público de reev-deploy): Postgres y superusuario están en `~/produccion/reev/.env` (chmod 600) y `secrets/db-password`; el superusuario y el basic-auth de Flower también en `~/.reev_admin_password`. El compose las interpola, NUNCA van versionadas. El usuario de la app es `arkantu@gmail.com`.
- Periodic DB work has two independent layers, both easy to break silently:
  · `reev-celery-beat` → `app.casearchive.tasks.poll_data_versions` every 6 h (min :17) + weekly re-analysis (Sun 03:41). Celery `task_routes` must cover `app.casearchive.tasks.*`, otherwise tasks go to the default `celery` queue that no worker consumes and simply vanish.
  · host systemd `reev-update-databases.timer` (Sun 04:30) → `~/produccion/reev/update-databases.sh --apply`: ClinVar (annonars-data-clinvar releases), HPO (s3 viguno), annonars gap-fill via `download-smart.sh`. `--status` is a no-op report. Log: `~/produccion/reev/download-update.log`.
- `data_version` is keyed by (source, version, genome_build); annonars reports the same version for both builds, so a (source, version) key makes the poll fail with IntegrityError and no version is ever recorded.
- ClinVar rocksdb comes prebuilt from the `bihealth/annonars-data-clinvar` GitHub releases (repo redirects to `varfish-org/annonars-data-clinvar`): `annonars-clinvar-minimal-grch{37,38}-<clinvar>+<annonars>.tar.gz`. Do NOT rebuild it from variant_summary.txt unless the release is missing — it costs a 1 GB download plus a local import. Packages built by annonars 0.44 AND 0.45.2 are readable by the 0.39 image (0.45.2 verified 2026-11-15 en gv1; db-info muestra clinvar con `builder_version` 0.45.2 y `db_version:null` — cosmético, no es DB vacía). Install = extract into `download/annonars/` and point `annonars/grch3X/clinvar` at it; the container entrypoint picks it up on restart.
- `volumes/auto-acmg-patches/` are bind-mounted over the auto-acmg image sources. `auto_acmg.py` carries a local patch: when dbNSFP has no `HGVSp_VEP` (variant outside its tables) the protein change falls back to mehari's `hgvs_p`, otherwise PS1/PM5 abort with "No valid primary amino acid change". The auto-acmg seqrepo must point at the dotty seqrepo (`.../download/dotty/2024-12-20/seqrepo`); the old `volumes/seqrepo/...` path is an empty directory and never populated.
- Data root moved to gluster **gv1** (2026-11-15): the desktop mounts `192.168.0.105:/gv1` at `/mnt/gv1` (fuse.glusterfs; bricks `.105:/mnt/ssd-fast` + `.193:/mnt/raid-ssd-pi-nas`; fstab con `backupvolfile-server=192.168.0.193`). REEV data lives at `/mnt/gv1/reev/`. The 2026-11-08 NFS layer (`/mnt/datos-1tb/reev` == `.193:/mnt/raid-ssd-pi-nas/reev`) is DEAD. The path name is historical and misleading: `/mnt/datos-1tb` is now only a local mountpoint dir on `/` with nothing else in it, NOT a local 1TB disk. Data root: `/mnt/gv1/reev/volumes/reev-static/data`. sshfs is retired for good (`/mnt/reev-data`, `: /mnt/raid-ssd-pi-nas/reev`) — it froze the whole desktop; never reintroduce it.
- **Nunca trabajes con repos git dentro de `~/SeaDrive`** (montaje Seafile): convierte symlinks en ficheros (`.editorconfig` → `T` typechange) y da `EIO` al escribir refs/logs de git (el push funciona, pero el refspec local queda sin actualizar). Clona SIEMPRE en disco local (p. ej. `~/workspace/reev-src`) y borra al terminar si no quieres que vuelva a la librería Seafile.
- Compose + scripts: `~/produccion/reev/` is the live compose (image `neuropedialab/reev:0.6.0-neuropediaN`, built from the fork — see `references/fork-build-and-deploy.md`). `~/workspace/reev/` es desde 2026-11-15 la **carpeta del proyecto**: `README.md` (mapa completo de ubicaciones), `docs/`, `logs/`, `archive/` y `reference/` (incluye el borrador jamás desplegado de EDC LibreClinica para la BBDD de pacientes). `~/produccion/genomic-stack/` (old pre-consolidation tree) was deleted 2026-11-02 — its source lives in the GitHub branch `legacy-genomic-stack-20261102` of xukrutdonut/knowledgebase-hub and in `~/workspace/reev/archive/genomic-stack-legacy-20261102.tar.gz` (movido allí 2026-11-15 junto con `archive/reev-backup-pre-consolidacion-20261102.tar.gz`; no borrar ambos).
- Everything the stack needs now lives inside `~/produccion/reev/` (consolidated 2026-11-02): `volumes/postgres|redis|rabbitmq|pgadmin`, `secrets/`, `config/nginx`, `config/pgadmin`, `monitor/` (build context). (`docs/` se trasladó 2026-11-15 a `~/workspace/reev/docs/` — no mover nada más de `~/produccion/reev`: el timer systemd y los binds del compose viven en estas rutas.) The old data dir `~/workspace/docker/genomic-stack/reev/` was removed — if a compose still points there, every bind silently mounts nothing.
- `~/produccion/reev/volumes/reev-jbrowse2/` is LIVE (la ruta vieja `~/workspace/reev/volumes/...` ya no existe; verificado 2026-11-15: los 4 binds del compose apuntan a produccion): `reev-jbrowse2` bind-mounts `index.html`, `config.json`, `hg19.2bit`, `hg38.2bit` from it. Never purge that dir.
- Data root: gluster gv1 at `/mnt/gv1/reev/` (real data under `volumes/reev-static/data/`). `/mnt/reev-data`, `/mnt/swarm-storage/reev-data` and `/mnt/datos-1tb/reev` (old NFS) are all DEAD paths (sshfs / retired HDD): if a compose, script, cron or unit references one of them, it is outdated — fix that before debugging anything else. fstab line (desktop, glusterfs): `192.168.0.105:/gv1 /mnt/gv1 glusterfs defaults,_netdev,nofail,x-systemd.mount-timeout=20,backupvolfile-server=192.168.0.193 0 0`.
- Downloads go to `data/download/annonars/<pkg>`; `data/annonars/grch37/<name>` entries are SYMLINKS into download/. A missing DB is only real if its symlink is absent OR target lacks `rocksdb/` — check both before re-downloading.

## Diagnosing "annonars returns null db-info"
1. Query annonars directly (the backend /api/... route gives 404s that say nothing):
   `IP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' reev-annonars)`
   `curl http://$IP:8080/annos/db-info?genome_release=grch37`
2. All nulls = annonars cannot see data → check the bind, not the download:
   `docker inspect reev-annonars --format '{{json .Mounts}}'` and `docker exec reev-annonars ls /data/annonars/grch37`.
3. PITFALL: binds are hardcoded under the data root — correct ONLY while the mount is live. If `/mnt/gv1` is absent, Docker silently creates empty stub dirs/files and the stack runs "Up" with zero data. `findmnt /mnt/gv1` must say `fuse.glusterfs` + `192.168.0.105:/gv1`; if empty, clean stubs, mount, recreate. A completed download with null db-info is almost always this mount-path mismatch.
3b. PITFALL (real, 2026-11-15): el rsync/copia a gv1 conservó `data/download/annonars/*` pero PERDIÓ los árboles de symlinks por build `data/annonars/grch37/` y `grch38/` (sólo sobrevivieron los assembly-independientes `genes` y `clinvar-genes`). Síntoma: 33 paquetes presentes con `rocksdb/CURRENT` y db-info TODO null. Fix: recrear con los pares CATALOG de `download-smart.sh` (`awk '/^CATALOG=/,/^\)/' | grep -oE '"[^"]+"'`; `ln -sfn ../../download/annonars/<paquete>` → `data/annonars/<asm>/<nombre-con-GUION>`) y `clinvar` → el `annonars-clinvar-minimal-<asm>-*` más nuevo (espec 0.45.2 legible por la imagen 0.39 — verificado); luego `docker restart reev-annonars`. Validar con BRAF V600E grch37 7:140453136 A>T → VCV000013961.
4. Fix = restore the mount (`mount /mnt/gv1`, unit `mnt-gv1.mount`), then `docker compose up -d --force-recreate --no-deps <services>` for everything whose bind was stale (restart keeps the old mount).

## Downloading annonars packages (S3 CUBI BIH)
- `download-annonars-grch37-rest.sh` in `~/produccion/reev/` is the working pattern: lists S3 keys via the public endpoint (XML paging with `marker=`), generates an aria2c input file (URL/dir/out triplets), downloads with `--continue=true --auto-file-renaming=false --file-allocation=trunc --check-certificate=false`, then symlinks per package only if NO `.aria2` control files remain.
- Resume-safe: reruns skip files that exist without a `.aria2` sibling. Leftover `.aria2` files mean the package is incomplete — do not symlink it.
- After finishing, `docker compose restart annonars` and re-check db-info; nulls after a complete download → go to the mount check above.

## Mehari 500 on /seqvars/csq = missing tx DB

> Detalle completo en `references/mehari-500-on-seqvarscsq-missing-tx-db.md` (movido 2026-12-18, aligerado).
>
> Symptom: `/internal/proxy/mehari/seqvars/csq?...` → 500, UI "Failed to fetch sequence variant consequences" (also `retrieveSeqvarsCsq` in index-*.js), and mehari logs `Error loadin…

## 401 on /api/v1/users/me = Secure session cookie over plain HTTP

> Detalle completo en `references/401-on-apiv1usersme-secure-session-cookie-over-plain-http.md` (movido 2026-12-18, aligerado).
>
> REEV logs in with a cookie session (`POST /api/v1/auth/cookie/login`), and fastapi-users' `CookieTransport` sets `Secure` by default → browsers silently drop the cookie on `http://…

## Sentry console noise (`/api/0/envelope/ net::ERR_CONNECTION_REFUSED`)
- Harmless and cosmetic — it never causes the variant failures. In source, `frontend/src/plugins/sentry.ts` initialises only when `VITE_SENTRY_DSN` is set, so a build made without the env var emits no DSN.
- Never hardcode a DSN into a bundle (the old hand-patched asset carried `dsn:"https://***@localhost/0"`); if a stale bundled asset still shows it, it is a leftover, not a bug to chase.

## Dotty gene-symbol HGVS (`CAPRIN1:c.1213C>T`, `BRCA1:c.5A>T`)

> Detalle completo en `references/dotty-gene-symbol-hgvs-caprin1c1213c-t-brca1c5a-t.md` (movido 2026-12-18, aligerado).
>
> These return 500 for every gene symbol: `hgvs.exceptions.HGVSDataNotAvailableError: No alignments for <GENE> in GRCh37 using splign` — dotty's assembly mapper only accepts transcri…

## 500 on /annonars/genes/clinvar = missing clinvar-genes rocksdb

> Detalle completo en `references/500-on-annonarsgenesclinvar-missing-clinvar-genes-rocksdb.md` (movido 2026-12-18, aligerado).
>
> Symptom: `{"detail":"Internal Server Error"}` → UI `failed to fetch gene clinvar info`, and the whole variant page dies (that call is inside `Promise.all`); Gene Pathogenicity show…

## 401 on /api/v1/users/me with no login POST in the backend log
- Not a server fault: the SPA is browsable anonymously, `fetchCurrentUserProfile` uses `credentials:"include"`, and without a `fastapiusersauth` cookie the call 401s at every page load. Check `docker logs reev-backend | grep users/me`: if there is no `POST /auth/cookie/login` from the client IP, the browser simply has no session — re-login.
- Verify the cookie pipeline without real accounts: insert a row in `"user"` (a uuid `id` is REQUIRED) with a passlib bcrypt hash, `POST /api/v1/auth/cookie/login` → 302 + `fastapiusersauth`; `/users/me` → 500 only because the synthetic user has no profile row (401 would mean the cookie was rejected). `/auth/register` is 405 (disabled).

## Cert mismatch on https://reev.neuropedialab.org
- `/opt/npm_local/data/nginx/proxy_host/99_reev.conf` is hand-written (not in the NPM sqlite DB) and points to `/etc/letsencrypt/live/npm-51/`, cert valid for apex `neuropedialab.org` only → Chrome `ERR_CERT_COMMON_NAME_INVALID`. Fix: issue a cert with SAN `reev.neuropedialab.org` and update both ssl_certificate lines.

## "Predictor de patogenicidad" — qué backend responde de verdad

> Detalle completo en `references/predictor-de-patogenicidad-que-backend-responde.md` (movido 2026-12-18, aligerado).
>
> La card Semi-Automated ACMG (`SeqvarClinsigCard-*.js`) dice "InterVar provides prediction", pero…

## Frontend: change the SOURCE and rebuild (bind-mount patches are legacy)

> Detalle completo en `references/frontend-change-the-source-and-rebuild-bind-mount-patches-are-legacy.md` (movido 2026-12-18, aligerado).
>
> The fork exists: source `NeuropediaLAB/reev@neuropedia` + submodule `NeuropediaLAB/reev-frontend-lib@neuropedia`; el despliegue ya NO está en un repo aparte: vive en `deploy/` DENT…

## Frontend: i18n con español por defecto (vue-i18n, en curso)

> Detalle completo en `references/frontend-i18n-con-espa-ol-por-defecto-vue-i18n-en-curso.md` (movido 2026-12-18, aligerado).
>
> El fork NO tenía infraestructura i18n (todo en inglés hardcodeado en ~43 vues de la app + el submodulo `ext/reev-frontend-lib`, ~1680 segmentos). El español por defecto se monta co…

## Repos, despliegue y secretos
- Un solo repositorio: código + despliegue viven en `NeuropediaLAB/reev@neuropedia`, con el compose, `monitor/`, `download-smart.sh`, `update-databases.sh`, `systemd/` y `docs/` dentro de `deploy/`. El antiguo `NeuropediaLAB/reev-deploy` está ARCHIVADO y privado: es histórico, no se sincroniza nada hacia él. `~/produccion/reev/` es la copia en ejecución y NO está versionada (en `homelab-produccion` aparece como `reev/` untracked): se edita ahí, se prueba, y se versiona clonando el repo (ya NO hay checkout local permanente: `~/workspace/reev-src` y la copia Seafile `~/SeaDrive/My Libraries/workspace/reev-src` se borraron 2026-11-15 tras verificar que todo estaba pushado — incluido el gitlink `796f6da` de `NeuropediaLAB/reev-frontend-lib@neuropedia`).
- Credenciales fuera del compose, siempre: `POSTGRES_PASSWORD` y `FIRST_SUPERUSER_PASSWORD` se interpolan (`${...}`) desde `~/produccion/reev/.env` (chmod 600, en `.gitignore`), y la contraseña de BD real viaja además en `secrets/db-password` (640) porque backend/worker/beat/pgadmin la leen con `POSTGRES_PASSWORD_FILE`. Superusuario de la app (`arkantu@gmail.com`) y basic-auth de Flower: `~/.reev_admin_password` (600). Antes de commitear, `grep -rnE '<literal>|SECRET_KEY: "'` sobre lo que se va a subir.
- PITFALL al parametrizar: una variable ausente en `.env` resuelve a `""` sin error y rompe Postgres en la siguiente recreación. Verifica `docker compose config | grep POSTGRES_PASSWORD` y compáralo con `docker exec reev-backend printenv POSTGRES_PASSWORD`. Ojo: este `.env` define `POSTGRES_PASSWORD_FILE`, así que `POSTGRES_PASSWORD` hay que añadirla aparte.
- Procedimiento de rotación (el que funciona aquí): `ALTER USER reev WITH PASSWORD '<nueva>'` dentro de `reev-postgres`; escribir la misma en `secrets/db-password` y en `.env`; recrear `reev-backend reev-celery-worker reev-celery-beat pgadmin` (el fichero secreto es bind-mount y se ve en caliente, pero las variables de entorno no). Superusuario: `POST /api/v1/auth/bearer/login` con la vieja y `PATCH /api/v1/users/me {"password":"..."}`. Flower: `FLOWER_BASIC_AUTH` en `.env` y recrear `flower`. pgadmin no necesita nada: su `servers.json` usa `PasswordExecCommand: cat /run/secrets/db-password`.
- PITFALL al verificar la rotación: probar la contraseña dentro del contenedor de Postgres con `psql` por socket local NO vale — la autenticación local es `trust` y acepta cualquier contraseña. Prueba por TCP desde otro contenedor (`asyncpg.connect(host='postgres', user='reev', password=...)`) y confirma que la antigua da `InvalidPasswordError`.
- Si el historial ya filtró secretos: reescribir la historia NO los borra de GitHub (sigue sirviendo los SHAs viejos y renderiza su diff), y un fork público no se puede poner privado. La receta completa está en la skill `github-repo-management`, sección «Purging a leaked secret». Rota siempre la credencial: si es la del sistema y se sigue usando, hay que cambiarla aunque el repo quede limpio.

## JBrowse 2 deep links from REEV (`jbrowse.neuropedialab.org/?session=spec-...`)

> Detalle completo en `references/jbrowse-2-deep-links-from-reev-jbrowseneuropedialaborg-session-spec.md` (movido 2026-12-18, aligerado).
>
> The UI opens `?session=spec-<urlencoded JSON {name,views:[{type:"LinearGenomeView",loc,assembly,tracks}]}>`. A view WITHOUT `tracks` renders the region ruler but no sequence/featur…

## External service links in the REEV menu (monitor, exomecoverage)

> Detalle completo en `references/external-service-links-in-the-reev-menu-monitor-exomecoverage.md` (movido 2026-12-18, aligerado).
>
> Both are NPM proxy hosts on .101, NOT part of the REEV compose: hand-written `/data/nginx/proxy_host/29.conf` (exomecoverage) and `101_monitor.conf` (monitor) inside container `sec…

## auto-acmg enabled locally (2026-10-20) + casearchive feature

> Detalle completo en `references/auto-acmg-enabled-locally-2026-10-20-casearchive-feature.md` (movido 2026-12-18, aligerado).
>
> `auto-acmg` is now a real service in `~/produccion/reev/docker-compose.yml` (was commented out). Image `ghcr.io/bihealth/auto-acmg:main`, hostname `auto-acmg`, port 3017, network `…

## Monitorización de VUS (módulo casearchive)
- El fork ya trae el motor (`backend/app/casearchive/`, tablas `case_variant`/`acmg_assessment`/`reanalysis_run`/`reanalysis_alert`/`data_version`). Antes de proponer nada, comprueba el estado real: `docker exec reev-postgres psql -U reev -d reev -c "select 'caseinfo' t,count(*) from caseinfo union all select 'case_variant',count(*) from case_variant union all select 'acmg_assessment',count(*) from acmg_assessment union all select 'reanalysis_alert',count(*) from reanalysis_alert;"` — con la BD a cero el motor no vigila nada y el problema es de ingesta, no de algoritmo. (Contado en vivo 2026-11-15: 1 caso / 7 `case_variant` / 40 `acmg_assessment` / 13 `reanalysis_run` / 22 `data_version` / 0 alertas — el motor corre, la ingesta masiva de pacientes sigue siendo la tarea pendiente del proyecto «BBDD de pacientes + seguimiento VSI»; mapa y estado en `~/workspace/reev/README.md` y `~/workspace/reev/docs/vus-monitoring-plan.md`.)
- `/annos/db-info` NO reporta versión de ClinVar (`clinvar: null` en ambos ensamblados aunque el dataset exista y annonars lo sirva). Cualquier firma de datos construida solo con db-info es ciega a ClinVar: verifícalo antes de dar por bueno un sistema de reanálisis.
- Un criterio ACMG en `failed` NO es "no aplicable" y no debe degradar una clase: es una llamada upstream rota. Distingue los cinco estados por criterio y alerta de cobertura incompleta.
- La comparación honesta es contra el rating firmado por el clínico (`acmgseqvar`), no contra el assessment automático anterior.
- Inventario completo, fallos comprobados con sus sondas y reglas de extensión: `references/vus-reanalysis-monitoring.md`.

## Redeploying only the backend (casearchive etc.) without touching the frontend
- Build overlay image `utils/docker/Dockerfile.backend-overlay` (`FROM neuropedialab/reev:0.6.0-neuropedia2`, copies `backend/` → `/home/reev`), tag `neuropedialab/reev:0.6.0-neuropediaN`, point the compose at it.
- Run alembic BEFORE recreating containers: `docker run --rm --network reev_reev -e POSTGRES_HOST=postgres -e POSTGRES_USER=reev -e POSTGRES_DB=reev -e POSTGRES_PASSWORD=<secret content> --entrypoint sh <image> -c 'cd /home/reev && alembic upgrade head'`. `POSTGRES_PASSWORD_FILE` alone does not work here; pass the value from `~/produccion/reev/secrets/db-password`.
- Then `docker compose up -d --no-deps --force-recreate reev-backend reev-celery-worker reev-celery-beat` (background; the foreground guard blocks it).
- casearchive API notes: cases come from `caseinfo/list-all` which DOES return `id`; `POST caseinfo/create` returns the model WITHOUT `id`, so read it back from the list. Superuser delete is `DELETE /caseinfo/delete-by-id?id=<uuid>` (query param `id`, not `case_id`) — `?case_id=` yields 422. `GET /api/v1/<unknown path>` returns the SPA `index.html` with 200, so an HTML body means a wrong route, not a server error.
- Prod smoke test for the whole feature: login `POST /auth/bearer/login` → create case → `POST /casearchive/{case}/variants` → `reanalyze` (200 + class) → `POST /casearchive/{case}/reanalyze` (200 + `data_versions` per build) → delete variant (204) → delete case (200).

## download-smart.sh — paquetes parcialmente descargados (fix 2026-10-22)
- Síntoma: dbmonitor lista "pendiente: descargado pero sin enlazar (incompleto)" y no hay descargas en curso.
- Causa: si el paquete ya tenía rocksdb/CURRENT de una descarga interrumpida ANTES de bajar los .sst grandes, pkg_complete() (solo miraba CURRENT) lo daba por completo para siempre. Caso real: cons-grch38 sin 000022.sst/000023.sst (~633 MB).
- Fix aplicado en /mnt/reev-data/download-smart.sh (la copia vieja en ~/workspace/reev/ ya no existe; canónica `~/produccion/reev/download-smart.sh`): fetch_pkg verifica TAMBIÉN TAMAÑOS de cada fichero contra el listado s5cmd y toca $dest/.incomplete si falta algo; pkg_complete() exige que NO exista .incomplete. La verificación de tamaños es lo único robusto: contar ficheros no basta.
- Verificar integridad: `s5cmd --endpoint-url https://ceph-s3-public.cubi.bihealth.org --no-sign-request ls -s s3://varfish-public/{full|reduced-exomes}/annonars/<pkg>/*` vs tamaños locales.
- dotty y cada-prio usan marcador `.done` (el monitor los marca incomplete sin él); `touch .done` cuando el contenido está completo.
- Tras enlazar/reparar: docker restart reev-annonars y verificar GET /annos/db-info?genome_release=grch38 (ucsc_conservation debe aparecer) y /api/update/check del monitor (:8300).

## Known failure modes
- Containers Exited(127) or restart-looping with FileNotFoundError on `/mnt/reev-data/...` = mount absent/stale. `docker compose up -d` after the mount exists; restart-loopers exit the loop on their own once data is present.
- Symlink names MUST match the annonars entrypoint's `test -e /data/annonars/grch37/<name>/rocksdb` list: it uses HYPHENS (`gnomad-exomes`, `gnomad-genomes`). Underscore-named symlinks (`gnomad_exomes`) pass the human eye but the entrypoint sees nothing → db-info null with data fully present. Symptom signature in entrypoint log: `path_gnomad_exomes: []`.
- dotty crash-loops with `OSError: Unable to open SeqRepo directory /data/dotty/seqrepo` → seqrepo volume (`/mnt/reev-data/volumes/seqrepo`) is empty; needs varfish-seqrepo download (GRCh37+GRCh38). Nothing else fixes it.
- pgadmin: (1) secret files must be chmod 644 (container uid 5050 can't read 0600 owned by arkantu); (2) data dir `volumes/pgadmin/data` must be `chown 5050:5050` or it loops on `/var/lib/pgadmin/sessions` permission denied; (3) a dead pgadmin container is NOT recreated by `up -d` unless config changed — `docker rm -f reev-pgadmin` first.
- viguno correct probe: `GET :8080/hpo/terms?hpo_term_id=HP:0000098` (there is no /hpo/term-info route).
- annonars functional probe: `/annos/variant?genome_release=grch37&chromosome=1&pos=55505599&reference=C&alternative=G` must return cadd/dbnsfp/dbsnp/gnomad_exomes/gnomad_genomes all non-null (use that variant, not an arbitrary one — rare positions legitimately return nulls).
- clinvar/clinvar-sv: existe `clinvar-grch37-<fecha>+0.39.0` en `data/download/annonars` y annonars lo sirve en `/annos/variant`, pero `db-info` sigue dando `clinvar: null` (annonars no publica esa versión) y NO hay dataset grch38 — no asumas que "null en db-info" significa "no hay datos": comprueba una variante real antes de re-descargar.
- Borrar un directorio que es el cwd de la sesión de terminal rompe todos los comandos siguientes (`cd: ... No such file`, exit 126). Pasa `workdir=/home/arkantu` (o cualquier ruta existente) en las llamadas posteriores; no es un fallo del shell ni del stack.
- `pkill -f <patrón>` se mata a sí mismo cuando el patrón aparece en tu propia línea de comandos (el shell que lo ejecuta coincide): devuelve exit -9/-15 y parece que "falló el comando". Usa `pkill -x <nombre>` o `pgrep -f ... | xargs -r kill` con un patrón que no esté en tu invocación.
- 2026-10-10: compose bind paths fixed to /mnt/reev-data (backup: docker-compose.yml.bak.rutas-20261010). Pending: seqrepo download (dotty), optional clinvar download.

## Datos en .193 por NFS (migración 2026-11-08) — SUPERADA por gv1 (2026-11-15, ver Layout). Los detalles de abajo valen para scripts/monitor; sustituye `/mnt/datos-1tb/reev` → `/mnt/gv1/reev` y `nfs4`/automount → fuse.glusterfs con `nofail` (sin automount).

> Detalle completo en `references/datos-en-193-por-nfs-migraci-n-2026-11-08-superada-por-gv1-2026-11-15-.md` (movido 2026-12-18, aligerado).
>
> Contexto: los datos (1.7 TB) y el Postgres de REEV NO se movieron juntos. Lo que vive en .193 es el árbol de datos genómicos; el cluster Postgres sigue local en `~/produccion/reev/…

