# Fork build & deploy (NeuropediaLAB)

## Repo roles
- `NeuropediaLAB/reev` — source fork of `bihealth/reev`. Branch `neuropedia` = NeuropediaLAB changes, based on tag `v0.6.0`; `main` = upstream mirror; remote `upstream` → `bihealth/reev`.
- `NeuropediaLAB/reev-frontend-lib` — fork of `bihealth/reev-frontend-lib`, branch `neuropedia`; tracked as submodule `frontend/src/ext/reev-frontend-lib` via `.gitmodules`.
- `NeuropediaLAB/reev-deploy` — config/ops only (`docker-compose.yml`, `config/`, `monitor/`, download/import scripts). Branch `master`.

## Build
```bash
cd ~/workspace/reev-src   # source checkout, branch neuropedia, submodules init'd
TAG=0.6.0-neuropediaN bash utils/docker/build-fork.sh   # writes VERSION, passes --build-arg version_file
```
Build needs no TTY; `bash: no se puede establecer el grupo de proceso de terminal` / `no hay control de trabajos` are harmless warnings, not failures. Confirm success via the log and by inspecting the new image, not by the exit code of a piped command.
- PITFALL tag: passing `TAG=0.6.0-neuropediaN` (as the recipe reads) makes `--tag "0.6.0-neuropediaN"` and the image lands as `docker.io/library/0.6.0-neuropediaN:latest`, NOT `neuropedialab/reev:...`. After the build, `docker tag 0.6.0-neuropediaN neuropedialab/reev:0.6.0-neuropediaN` (or build with the full `TAG=neuropedialab/reev:0.6.0-neuropediaN`). Verify accidentally-wrong naming with `docker images` before touching the live compose.
- PITFALL submodulo a la deriva: el lib `ext/reev-frontend-lib` es un repo git anidado (gitlink en el padre). Un fetch/update puede mover su HEAD un commit NO registrado en el gitlink del padre; entonces `git diff --stat` del repo raíz muestra `frontend/src/ext/reev-frontend-lib | 2 +-` sin que tú lo tocaras. Comprueba `git ls-files -s src/ext/reev-frontend-lib` (gitlink registrado) vs `git -C <sub> rev-parse HEAD`; si divergen, resetea el submodulo al gitlink del padre (`git -C <sub> checkout <gitlink>`) y NO commitees el bump accidental.

## Build fixes already carried in the tree (do not revert)
- `backend/Pipfile` + `Pipfile.lock`: dependency `install = "*"` removed — PyPI `install` 1.3.5 has no py3.10-compatible release and breaks `pipenv install` (`Package installation failed`).
- `utils/docker/Dockerfile`: `RUN /.venv/bin/pip install --no-cache-dir "setuptools<80"` after deps — `passlib` imports `pkg_resources`, which setuptools>=80 dropped.

## Deploy / rollback
1. Retag so a rebuild never overwrites a deployed tag: `docker tag <new> neuropedialab/reev:<tag>N`.
2. Point the live compose `~/workspace/reev/docker-compose.yml` at that tag, remove any `volumes/reev-*-patches` bind mounts (the image carries them), `docker compose config -q`, then `docker compose up -d reev-backend reev-celery-worker reev-celery-beat`.
3. Mirror the compose into `~/workspace/reev-deploy` and commit/push to `master`; the user wants auto-push after work, no confirmation.
4. Verify live: `https://reev.neuropedialab.org/api/v1/utils/health-check/`, `/`, `/seqvars` → 200; celery worker `ready`; `docker inspect` Mounts show no patch binds.
5. Rollback image is `ghcr.io/bihealth/reev:0.6.0` (kept intentionally).

## Verifying a build carries the change
- Grep the built bundle inside the image for the new literal (e.g. `Auto-ACMG (SV)`, `monitor.neuropedialab.org`) and compare `md5sum` of the backend sources in the image against the tree. Do not trust the build log alone.

## Push image to the local registry
- Tag + push in one step: `docker tag neuropedialab/reev:0.6.0-neuropediaN 192.168.0.101:5555/reev:0.6.0-neuropediaN && docker push 192.168.0.101:5555/reev:0.6.0-neuropediaN`. The daemon already has `.101:5555` in `insecure-registries`, so no login/TLS needed.
- Verify against the registry itself (the local `docker push` success is not proof): `curl http://192.168.0.101:5555/v2/reev/tags/list` (HTTP, returns `{"name":"reev","tags":[...]}`). The `manifests/<tag>` endpoint may 404 depending on the Accept header — `tags/list` is the authoritative check.

## Verifying a theme (Vuetify color) change
- Vuetify md3 applies theme colors at RUNTIME as CSS variables on the app element (`--v-theme-primary: 0, 115, 170` — rgb triplet, spaces), NOT in a static CSS file. To confirm a color made it into the build, grep the built JS for the triplet (e.g. `grep -rl "115, 170" assets/*.js`); the definitive proof is browser `getComputedStyle(document.querySelector('.v-application')).getPropertyValue('--v-theme-primary')`.

## Comparing/deleting stale patch copies
- `diff -rq` does NOT work on minified `index-*.js`: it only says "differ". Tokenise instead: `tr ',' '\n' < a.js > /tmp/a && tr ',' '\n' < b.js > /tmp/b && diff /tmp/a /tmp/b`. Avoid `difflib` on these files (guaranteed timeout).
- Determine direction before porting anything: a copy may look "newer" by mtime and actually lack later fixes (missing `-refseq` JBrowse tracks, hardcoded Sentry DSN). Port only deltas that are improvements.
- Patch dirs copied into containers are often root-owned: `echo <sudo-pass> | sudo -S rm -rf ...` for `~/workspace/docker/genomic-stack/reev/volumes/*`.
- Keep `secrets/`, `config/nginx`, `monitor/`, `volumes/{postgres,redis,rabbitmq,pgadmin}` and `~/workspace/reev/volumes/reev-jbrowse2` (live data/contexts). Safe to purge: baked-in patch dirs, `docker-compose.yml.bak.*`, download `.log`s, superseded image tags, and scratch clones.
