# Worked example: 39 GB workspace cleanup (2026-10-04)

Target: `/home/arkantu/workspace` — ~39 GB, a mix of 17 git repos, live Docker service
data, and ~120 loose files at the root. User: "es un desastre, elimina obsoletos y
ordena en una estructura adecuada."

## What the dependency scan found (why moves are dangerous here)

- `docker-autostart.service` → `Documentation=file:///home/arkantu/workspace/SERVICES_DOCUMENTATION.md`
  and `ExecStart=` runs `scripts/autostart-services.sh` → both anchored.
- `nginx-proxy-manager-app-1` container bind-mounts `docker/nginx-proxy-manager/*` → anchored.
- `open-terminal` container bind-mounts the whole workspace RW at `/workspace` → root stays.
- Relative compose build contexts: `./nanobot`, `./openarc-official`, `./medicalgpt`,
  `./openapi-servers/*`, `./letta-proxy` → those dirs anchored.
- Other absolute refs: `ia-stack-web/`, `reev/`, `intel-npu/`, `ubuntu-install-scripts/`,
  `wii-linux/`, `sistemas/`, `security-stack/`.
- No mount was on top of the workspace itself (`mount | grep workspace` → none).

## Quarantine result → `.trash-workspace/2026-10-04/`

| bucket | n | examples |
|---|---|---|
| `junk/` | 31 | 0-byte command-mangled names: `,` `0,` `--format` `-print` `admin` `dbuser` `dbname` `dbhost` `dblibrary` `cachedir` `localcachedir` `wwwroot` `prefix` `sslproxy` `utf8mb4_unicode_ci,`; `.~lock.aristoteles.md#`; `result.json` |
| `sfconflict/` | 58 | Seafile `* (SFConflict arkantu 2026-xx-xx).*` — note **58**, incl. nested inside repos (only ~20 visible at top level) |
| `logs/` | 14 | `nohup.out` `soak.log` `soak.out` `wget-log` `registry-push-*.log` `oi_check_*.log` `env_bench.out` `chrome-dnie-debug.log` |
| `grandes/` | 4 | orphan root `node_modules/` (1.3 G, no root `package.json`), `squashfs-root/` (549 M AppImage), `gpu-coredump-2310.bin` (5.9 M), `token_extractor_docker.zip` |
| `dirs-vacios/` | 6 | `prueba` `_smoke_v3` `seafile-sync` `src` `localai-configs` `__pycache__` |

Net: ~1.9 GB removed from the root (rename only, same FS → instant).

## Organize result
- `proyectos/` ← 21 unreferenced code repos (conky, edfviewer, wii-neuro, wp-*, neuro-*, openarc-studio, server, web-shims, …)
- `infra/` ← swarm-stacks, swarm-audit, token_extractor_docker
- `docs/` ← merged old `documentation/` + `homelab-docs/`, loose `*.md`, `*.docx`, `temp/` notes → `docs/grub-192.168.0.236/`
- `datos/` ← loose `*.json/*.txt/*.sqlite`
- `diag/rx480-freeze-2026-10-01/` ← the GPU-freeze diagnostic kit (33 scripts + report)
- `scripts/` ← loose utilities + `scripts/systemd/` (unit copies)

## Pre-existing drift detected (NOT caused by the cleanup — report it as such)
- `efergy-e2-ha.service` points at `workspace/efergy/` which does not exist → service broken.
- `scripts/autostart-services.sh` references `docker/ia-stack/`, `docker/genomic-stack/`,
  `docker/exome-coverage-advisor/`, `docker/guacamole/` — none exist.

## Lessons
- The user's reference to "obsolete files" meant the loose top-level clutter, not the
  service dirs or the project tree. Cleaning ~120 loose entries → 44 was the win.
- Even nested SFConflict files inside git repos were safe to quarantine (untracked dupes).
- When no confirmation arrives, proceed with the reversible plan and say so plainly;
  never hard-delete unattended.
