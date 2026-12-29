---
name: filesystem-cleanup-and-reorg
description: Clean up and reorganize a messy directory safely.
category: devops
---

# Filesystem cleanup and reorganization

Class of task: "this folder is a mess — delete obsolete files and organize the rest into a sensible structure." Applies to a user's workspace, home dir, project tree, or any directory that hosts BOTH source projects AND live service data.

The user's real intent is usually: **remove junk + stop the clutter**, not "restructure my entire working tree." Optimize for a clean root and a reversible, documented result — never for a clever directory taxonomy.

## Golden rules

1. **Dependency scan BEFORE moving or deleting anything.** A working directory is often referenced by absolute path from systemd units, docker-compose files, cron, mounts, and launchers. Moving a referenced dir silently breaks services.
2. **Reversible quarantine, not `rm`.** Move junk/obsolete to `.trash-<dir>/<YYYY-MM-DD>/` with subfolders (`junk/`, `logs/`, `duplicates/`, `grandes/`, `dirs-vacios/`). Everything is a rename within the same FS = instant, even for GBs. Tell the user the exact path and the one-liner to purge.
3. **When the user is unavailable / no reply, choose the reversible path** (quarantine + organize), never hard delete. State that choice and why in the final report.
4. **Don't move service/runtime dirs.** Leave anything mounted into a running container, root-owned runtime data, git repos with build contexts, and referenced scripts where they are. Document *why* they stay.
5. **Leave a report file** (`ESTRUCTURA.md` / `CLEANUP-<date>.md`) in the cleaned root: what moved where, quarantine manifest, what stayed and why, pending candidates needing user approval, and any pre-existing drift detected. This is the deliverable the user reads.
6. **Quarantine is the default; direct `rm -rf` is earned, not assumed.** A user saying "this folder is deprecated / redundant, delete it" licenses deletion only after the redundancy is *proven* (see Deprecation audit). Once proven, delete directly and do not re-litigate — moving to trash a folder the user explicitly called deprecated is the over-cautious failure. When git history is the only thing at risk, say so once and delete on the user's word.

## Workflow

### 1. Inventory (batch, don't go one-by-one)
```
cd <dir> && du -sh */ | sort -hr | head -60     # what's big
ls -la                                          # top-level
find . -maxdepth 1 -type f -printf '%f\n' | sort  # loose files
for d in */; do [ -e "$d/.git" ] && echo "GIT: $d $(git -C "$d" remote get-url origin 2>/dev/null)"; done
```

### 2. Dependency scan — the step people skip
```
grep -rl "<abs-dir>" /etc/systemd/system/ 2>/dev/null
crontab -l 2>/dev/null | grep -i <dir>
mount | grep -i <dir>                                     # is anything mounted on it?
docker ps --format '{{.Names}}: {{.Mounts}}'               # container bind mounts
grep -rhoE "<abs-dir>/[A-Za-z0-9._-]+" /etc/systemd/system/ <dir> \
  --include=*.yml --include=*.yaml --include=*.service --include=*.sh --include=*.conf 2>/dev/null \
  | sort | uniq -c | sort -rn | head -60                   # who references what
grep -rhnE "context:|dockerfile:" --include=*.yml --include=*.yaml <dir>  # relative build contexts
```
Any dir named in the results is **anchored** — do not move it, or update the reference. Relative build contexts (`./nanobot`) break if you move the dir while the compose file stays put.

**Add Hermes provider configs to the dependency scan** — a runtime dir stays anchored
even when its container is `Exited` and nothing serves it, because its provider /
alias is still declared in `~/.hermes/config.yaml` and per-profile
`~/.hermes/profiles/<name>/config.yaml`. `docker ps` alone (or `docker ps -a` seeing
an `Exited` container) does not prove a folder is dead: someone can be one `hermes
chat -m <alias>` away from bringing the provider back and breaking because you
moved its model store. Grep those configs for the provider/alias name before
calling a runtime tree obsolete, and treat "still referenced in config even though
not running" as a keep-until-user-confirms, not a delete.

**El config raíz de Hermes (~/.hermes/config.yaml) rechaza la escritura del agente
(security-sensitive) — solo el usuario o `hermes config` lo editan; los perfiles
(~/.hermes/profiles/<name>/config.yaml) sí se editan con patch.** Al borrar modelos
de un store, retira sus IDs de las listas `providers.<name>.models` de ambos o
quedan selecciones fantasma en el menú (un id que apunta a un GGUF borrado es una
referencia muerta igual que un path en un unit de systemd); el trabajo del agente
queda a medias si solo puede limpiar la mitad de las referencias.

**Don't purge a resumable download's `.cache` while it is the live resume point.**
A `<model>/<quant>/.cache/huggingface/download/*.incomplete` exists because the
user is mid-download (or plans to resume it); deleting it forces a re-download of
everything. Keep it unless the download is given up — treat a `QUANT/.cache` on a
store the user asked to complete as part of the model, not junk.

### 3. Classify
Safe-to-quarantine (clear junk):
- **Zero-byte files with junk names** — signatures of a mangled shell command: `,` `0,` `--format` `-print` `dbuser` `dbname` `cachedir` `wwwroot` `prefix` `utf8mb4_unicode_ci,`. `find . -maxdepth 1 -type f -size 0 -exec mv -t trash/junk/ -- {} +` catches them all, including names with leading dashes/commas.
- **Sync-conflict duplicates** — Seafile `*SFConflict <user> <date>.*`, Dropbox `*conflicted copy*`, Nextcloud `* (case conflict)*`. Find nested ones too and flatten the path when moving.
- **Old logs / coredumps**: `nohup.out`, `*.log`, `*.out`, `*coredump*.bin`, `wget-log`.
- **Empty dirs**, `__pycache__/` at non-package roots, orphan `node_modules/` (no `package.json` at that level), extracted AppImages (`squashfs-root/`), redundant `.zip` of an existing dir.
- Stale editor locks: `~/.~lock.*#` (OnlyOffice/LibreOffice).

Organize (move loose files, don't delete):
- `*.md` → `docs/`; loose `*.sh/*.py/*.js` → `scripts/`; `*.json/*.txt/*.sqlite` → `datos/`; topical diag kits → `diag/<topic>-<date>/`; code repos → `proyectos/`; compose stacks → `infra/`.
- Merge redundant doc dirs (`documentation/`, `homelab-docs/`) into `docs/`.

### 4. Execute in reversible steps
Use guarded `mv` with `--` (handles dash/space/paren filenames), guard every move with `[ -e ]`, and print a count per bucket so you can confirm. Prefer `find ... -exec mv -t target/ -- {} +` for bulk buckets.

### 5. Verify nothing broke
```
grep -n "<referenced file>" /etc/systemd/system/*.service   # re-check each referenced path exists
docker ps --format '{{.Names}}: {{.Status}}' | grep -Ei '<critical names>'
du -sh <dir> .trash-<dir>
```
Delta between "referenced file missing" now vs. inventory = pre-existing drift, NOT caused by you — say so explicitly.

## Sourced dotfiles and secret env files
Loose `~/.env`, `~/*.env`, `~/*_env.sh` files often are not junk — an rc file sources them. Before treating any of them as clutter:
1. **Grep the rc files first**: `grep -nE '<name>|\.env' ~/.bashrc ~/.profile ~/.bash_aliases` — `source ~/.<name>` / `[ -f ~/.<name> ] && source` makes the file shell-anchored. Moving it without a backlink silently strips GPU flags, SDK paths, model names from every future shell.
2. **If the file's proper home is elsewhere (e.g. a config/env dir in the workspace), move the real file and leave a symlink at the original path** (`mv file dir/ && ln -s dir/file ~` — relative target). Symlinks satisfy both plain `source` and the `[ -f ... ] &&` guard, so the rc line needs no edit.
3. **Verify the symlink by actually sourcing it in a clean bash** and echoing one variable from each file, not by `ls -la` alone.
4. **Check the destination tree's repo status before moving secrets**: `git -C <dest> rev-parse --is-inside-work-tree`. A `.env` containing passwords must not land inside (or under) a git worktree with a remote; if it must, add the path to `.gitignore` and say so.
5. **A loose script with an installed twin is safe to move.** `systemctl cat <unit>`: if `ExecStart` points at an installed copy (`/usr/local/sbin/...`) rather than the loose file, the loose one is an outdated duplicate — moving it to `scripts/` breaks nothing, but check them for divergence before discarding either.
6. **Sort move targets by the destination's existing house style**, not by inventing buckets: loose scripts join the existing `scripts/`, VM domain XML joins `vm/` next to its `*.xml` siblings, proxy-host conf backups join `infra/`, benchmark/diagnostic JSON joins `diag/`. Data artifacts that are neither scripts nor docs (printer/controller profile JSONs, tool logs) stay put and are only reported.

## Reviewing loose documents (obsolete docs, not junk)
Docs need a different test than junk files: a doc can have dead paths and still be the only copy of knowledge that is still true. Never delete a doc on its filename/mtime alone.
1. **Read it, don't date-stamp it.** Ask what is still true and *not recorded anywhere else* — DB/service versions, data-tree layouts, hardware notes, `.env` keys, rsync/download recipes.
2. **Salvage before the `rm`, in the same turn.** Copy the still-true content into a topical doc at its proper home (`docs/<topic>/<name>.md`), rewriting dead paths to the current ones and noting what it was rescued from. Writing the salvage and the deletion in one batch prevents the classic loss of "I'll save it after".
3. **Delete only when the doc is fully superseded** (its mechanism was removed, every path it cites is dead) **or fully salvaged**. Partially-stale docs are edited, not deleted.
4. **Reclassify transient diagnostics; don't delete them.** Move `diag/<x>.sh` + `<x>.txt` evidence kits into `diag/<topic>-<date>/` next to prior kits — they are historical evidence, not reference docs.
5. **Update the root map in the same pass.** Drop deleted names from the map's "stays in root" list and add a line recording what was removed/salvaged, so the map never advertises files that no longer exist.

## Deprecation audit — proof before `rm`
A separate mode from junk-sweeping: deciding whether a whole *project/service* folder is dead. Run all three proofs; a folder is deletable only when it is redundant AND unreferenced.

1. **Twin / successor exists.** `diff <candidate>/<config> <prod-twin>/<config>` — exit 0 (byte-identical) or "superseded" (fewer services than the production copy) proves the live copy is elsewhere. Check `produccion/`, sibling stacks, and mounted volumes.
2. **History is disposable.** `git -C <dir> remote get-url origin` then `gh repo view <owner/repo>` — a deleted remote means no push target; a NO-GIT dir means nothing to lose. Don't fight a dead remote with `git push` (exit 128): the repo is gone, delete the local copy.
3. **Nothing live references it.** Grep systemd `ExecStart`, cron, `~/.config/autostart`, and container bind mounts for the folder name, AND `docker ps -a` for containers built from it. Container compose files are the reference that matters most and the easiest to miss.

Also sweep for the *service's own* leftover artifacts, not just the folder: loose compose files at the repo root and in archives (`grep -rIl -E '<image>|<service-token>' --include=*.yml --include=*.yaml --include=*.env .`), orphan volumes (`docker volume ls`), dead images (`docker images`), and the systemd/autostart unit that started it. A host-wide "no <tool> on this host" claim requires `which <tool>`, `dpkg -l | grep <tool>`, the config dir (e.g. `/etc/nginx`), and listening ports (`ss -ltnp`) all empty — plus the startup path (unit + script + any `/usr/local/sbin` copy) removed, not merely the package.

## Duplicate audit across two trees (workspace vs produccion)
Class of task: "workspace and produccion have diverged and are full of copies of each other — dedupe them." Non-destructive scan first; deletion only per-item, with containment proven.

1. **Scan by size then hash, with explicit exclusions.** Never hash-compare VCS, caches, venvs, VM images, models or container volumes — they are byte-identical by design and produce thousands of useless groups. `scripts/dedup_scan.py <rootA> <rootB>` writes `dedup_groups.json` (groups of ≥2 paths, same size+sha1, MIN_SIZE 1 KiB). Re-run it after cleanup and filter groups whose paths still exist instead of trusting old counts.
2. **A stale copy is only redundant when containment is proven per hash.** Same relative path proves nothing — layouts diverge (a 1.5 GB EDF library lived at a different shape in the successor tree, so path diff showed "only in A: 245"). Hash both trees, then require `set(hashes_candidate) ⊆ set(hashes_keeper)` and report `unique MB` of the candidate. `unique MB == 0` + every hash present in the keeper = safe to delete.
3. **Prove the tree is unreferenced before removing a whole checkout.** `docker inspect $(docker ps -q) --format '{{.Name}} {{range .Mounts}}{{.Source}} {{end}}' | grep -c '<name>'` must be 0, plus the systemd/cron/compose greps from the dependency scan. Then re-check `docker ps` after the delete: containers coming back `Up` with no bind mount into the removed path is the verification that closes the loop.
4. **Rescue the git-only value before `rm -rf` a stale clone.** Per nested repo: `git -C <repo> log -p --branches --not --remotes > <quarantine>/unpushed-<repo>.patch`, and record `remote get-url origin` + last commit into a manifest file. Tar looseness at the root (`*.yml`, deploy scripts) into the quarantine — those are the bits not recoverable from the remote. Nested repos inside a stale "parent" clone routinely hold unpushed commits; that is the only real loss risk.
5. **A rename into quarantine on the same filesystem reclaims nothing.** `mv` to `.trash/` is instant and `df` stays flat — correct for reversibility of small config/patches, wrong for GB-scale duplicates. Decide per item: config/docs → quarantine; hash-proven or user-approved bulk → actual `rm`.
6. **Ask once, with sizes, for the irreversible items.** One multi-select question listing each candidate with its size and one-clause reason is enough; don't drip one confirmation per folder.

## Relocating a live service's data dirs (when the move IS the request)
"Consolidate everything under `<prod-dir>`" is a migration of running data, not a cleanup. A dir
that looks like an orphaned data tree (`<old>/<service>/{volumes,secrets,config}`) can be the only
live copy: nothing in it says so, the references live in `docker inspect`.

1. **Find every reference before touching it.** `docker ps -a --format '{{.Names}}'` then per
   container `docker inspect <c> --format '{{.Name}} {{range .Mounts}}{{.Source}} {{end}}' | grep <dir>`,
   plus `grep -n '<dir>' <compose>` for binds/secrets, **and `grep -n 'context:'`** — a build context
   is a reference that no mount scan shows and no runtime error will announce.
2. **Backup the small stuff, then stop the stack.** `tar czf <prod>/backup-pre-consolidacion-<date>.tar.gz config secrets monitor volumes/<small>`;
   `docker compose stop` (stop, not down — keeps networks and container definitions).
3. **Move with ownership intact:** `sudo rsync -aHAX --numeric-ids <old>/<sub>/ <new>/<sub>/`
   (DB data is uid-owned by the container user; `cp`/`mv` as your user breaks it silently).
   Rename a pre-existing conflicting dir aside (`pgadmin` → `pgadmin.old-<date>`) instead of merging into it.
4. **Rewrite the compose with `sed -i 's#<old>#<new>#g'`** and count the replacements; expect the
   secrets `file:` lines too, not just the bind sources.
5. **`up -d`, then force-recreate the stragglers.** Containers whose only diff was a *secret*
   mount keep the old path — `docker compose up -d --force-recreate <c1> <c2>` for each one the
   verification loop still flags. Verification: loop every container and fail if any `Mounts.Source`
   still contains the old prefix; then probe the real endpoints (HTTP codes, `/api/status`), not just `Up`.
6. **When the old dir was also a build context, check the target copy first.** If `<new>/monitor/app.py`
   is newer than `<old>/monitor/app.py`, the *running* image was built from the stale one and
   rebuilding changes behaviour: `docker tag <img>:latest <img>:pre-<date>` before the build, and say
   in the report that the deployed code changed (a silent "consolidation" that swaps the app is a
   defect, not a cleanup).
7. **Diverging copies of the same file: the running container wins.** Compare with `md5sum` and keep
   the version the live container mounts — `secrets/pgadmin-password` in the target was a stray
   duplicate of another secret while the live one was a different (correct) value.
8. Only then delete the old tree, and re-check `docker ps` afterwards: everything `Up` with no bind
   into the removed path is the closing proof.

## Consolidating scattered model/cache stores into one root (symlink-shim move)
"Unify all models in one folder" is a move of many stores at once, each owned by a different consumer
(LM Studio, an OVMS container, the HF cache, a download staging dir). Rename + symlink, never rsync:
same FS is instant even at 100 GB, and every hardcoded path keeps resolving afterwards.

1. **Inventory with identity, not just size.** `readlink -f` every candidate (`for d in ...; do
   readlink -f "$d"; done | sort -u`) — one that already resolves inside the target root is the SAME
   bytes, so the sizes double-count the plan (a `du -sh` through a shim reported 5,2 G for a 29 G store).
2. **`findmnt -n -T <path>` before each move.** A real mountpoint cannot be shimmed with a symlink
   afterwards (`mount` over a symlink fails), so it stays put or its mount is relocated first.
   Anything answering `/ /dev/sdaN` is a plain rename.
3. **Move then shim, one store per command, printing the resulting `ls -ld` link:**
   `mv <old> <root>/<sub> && ln -s <root>/<sub> <old>`. Running consumers survive it: an mmap'd GGUF
   (a loaded LM Studio model) and a container bind mount both hold the inode, so `mv` does not
   disturb them — do NOT stop the stack for this kind of move.
4. **Still repoint the authoritative references** (compose bind source, systemd `--model`, download
   scripts) and run `systemctl --user daemon-reload`. The shims are the safety net for what you miss;
   they are not the destination state.
5. **Sweep the stack dir for stragglers, not just the compose.** Benchmark/helper `.py` files hardcode
   the same `-v <old>:/models:ro` and keep working only by luck once the shim is gone. `search_files`
   the stack directory; never recursive-grep the multi-GB workspace root.
6. **Verify against reality, not against the config file.** `docker port <c>` for the real published
   port before curling (compose said 8000, host mapped 8006 — testing 8000 returns `000` and reads
   like breakage), the app's own lister (`lms ls` model count + GB), `docker exec <c> ls /models`, and
   one throwaway `docker run --rm -v <new>:/mnt:ro alpine ls /mnt`. `docker compose config` validates
   YAML only — it does not prove the bind source resolves.
7. **Close by looping every shim with `[ -e "$l" ]`** (follows the link, unlike `-L`), and record in the
   root map that the old paths are symlinks that must not be deleted.

**Shimming a container's bind-mounted model store does not take effect until the
container is recreated, and the recreate alone is not enough for a one-shot.
** A `docker run -v /host/models:/models` hold the *inode* of the pre-shim `mv`, so
swapping the dir for a symlink leaves the running container reading the old (now
`.orig`) location — verify with `docker exec <c> readlink -f /models` or an `ls` of
a file known only in the new store. `docker restart` re-resolves the bind through
the shim, BUT if the service is a `Type=oneshot ... RemainAfterExit` unit whose
`ExecStart` is a router/launcher script, restarting the container kills the in-daemon
process and nothing relaunches it (the systemd unit has no `ExecStopPost`/child
watch). The full sequence is: swap → shim → `docker restart` → re-run the router
script → curl the real endpoint (HTTP 200, model id present), never just `docker
ps`/`systemctl is-active`. Prove the shim with inode equality (`stat -c %i` of the
file through the shim == the NVMe path, != the `.orig`), not by `ls` of filenames
that exist in both.

Store map for this host, what consumes each, and the verification set: `references/model-store-consolidation.md`.

## Home-dir consolidation into a workspace root

Class of task: "revisa el home, hay cosas que deberían estar en workspace". Move loose files and stray project dirs into the existing workspace buckets (documentos/, backups/, logs/, data/, proyectos/, benchmarks/, scripts/) following the destination's house style. Two home-specific rules on top of the generic workflow:

1. **Referenced dirs move with a symlink shim, not in place.** A dir anchored by a systemd unit, a `.desktop` file or cron can be `mv`'d into the workspace and left a relative symlink at the old path (`mv llama.cpp-rx480 workspace/ && ln -s workspace/llama.cpp-rx480 llama.cpp-rx480`) — units and launchers keep resolving with zero edits. Cron is the exception: rewrite it in the same pass (`crontab -l | sed 's#<old>#<new>#g' | crontab -`) and re-print the crontab to confirm.
2. **Dependency-scanning a big home is the timeout trap.** A bare `grep -rl <pattern>` over the whole workspace root (multi-GB, mixed trees) blows the 180s command budget. Scope every scan: `--include='*.sh' --include='*.py' --include='*.yml' --include='*.service' --include='*.md'`, an explicit list of reference-holding dirs (workspace/scripts, workspace/docs, ~/.config/systemd, ~/.config/conky, ~/.local/bin, scripts/), and `timeout 100` per command. One broad unscoped grep that times out teaches nothing; three scoped ones answer the question.
3. **Destination already holds an identical copy → prove it and skip the transfer.** `rsync -ain --delete <src>/ <dst>/` with zero output lines proves byte-identity; then `rm -rf <src> && ln -s <dst> <src>` in one command. No rsync of hundreds of GB needed. Before deleting, scan for references into the old path (systemd units, scripts) — a unit pointing at a path that never existed even before the move is pre-existing drift, note it and leave it. When the symlink target sits on an autofs/USB disk, say so: the link hangs until the disk remounts.
4. **House layout for this home (user-stated, apply without asking).** Bulk data the services read goes on the big NVMe (`/mnt/data`, e.g. `modelos/`) with a symlink at `~/modelos`; the home disk keeps only what services need locally (`~/modelos-local` holds copies of the models *in use*, nothing else). Code/build dirs anchored by systemd units live under `~/produccion/` (e.g. `produccion/ia/llama.cpp-rx480`), not `workspace/` — move them there and leave the symlink shim at the old path. When consolidating, sort each store into these three buckets instead of inventing new ones.

## Pitfalls
- **`set -e` plus `find` over a mixed-ownership tree aborts the whole batch.** The first root-owned dir returns permission denied, `find` exits non-zero, and every later delete in the script never runs — while the output looks like a plain failure. Run cleanup finds with `2>/dev/null` and no `set -e`, or wrap each bucket so one denied path cannot kill the rest.
- **Never `rm -rf` the directory the shell is standing in.** The session cwd becomes invalid and every later call dies with `getcwd: cannot access parent directories` / `cd: No such file or directory` before its own command runs. Pass `workdir=<other dir>` explicitly on the next call, and re-point the cwd immediately after deleting a tree you were inside.
- **After deleting a doc or artifact, grep for its name and retire what referenced it.** Obsolete things cluster: a live helper script still probed the removed autostart unit and long-dead service ports, and a sibling doc still linked the deleted page. A dangling reference is itself a stale artifact — clean it in the same pass rather than leaving a broken pointer. Exception: diagnostic evidence kits keep their references to now-removed units on purpose; that is the historical record, leave them.
- **An `enabled` autostart unit can be failing on a loop and nobody notices.** `systemctl status <unit>` shows `activating (auto-restart)` when its `ExecStart` script points at a deleted tree. Before deleting a startup script, check whether the containers it starts already carry `restart: unless-stopped` — if so the script is redundant and unit+script can go, killed cleanly with `systemctl disable --now`, `rm` the unit, `daemon-reload`, `rm` the script. Check for a duplicate under `/usr/local/sbin/` before declaring the startup config gone.
- **"Remove all X from this host" is host-scope, not app-scope.** The same binary/container can be a legit internal component of a live app stack (an app's own nginx frontend, a sidecar). Delete the host's package, config, and startup path; if a remaining instance belongs to a production compose stack, flag it with its compose path and ask — do not unilaterally break the app. Likewise, configs belonging to a *different* host or cluster (swarm deployment archives, docs targeting another node) stay put; they are not this host's startup config.
- **Never decide a deletion on a truncated listing.** When a recon command returns suspiciously little (a single line for an inventory you know is long), re-run it writing to a file and read that file back — a listing that scrolled past is not a listing that is empty. Verify every item in a batch delete individually (`search_files` each path after `rm`) and count what was removed.
- Don't move `scripts/` when a systemd unit `ExecStart`s a script inside it — or move it AND update the unit (and the crontab, which carries the same paths: rewrite with `crontab -l | sed | crontab -` and re-print).
- **A cron entry whose target script does not exist is pre-existing drift, not your breakage.** When a move reveals a dead cron line, say so explicitly and leave the line pointing at the new location rather than silently deleting the user's schedule.
- Don't move runtime data dirs (`seafile-data/`, `presenton_data/`, `docker/`) mounted into containers.
- **A blanket delete of a category the user names ("modelos", "imágenes de VM") is a per-entry audit, not an `rm -rf <dir>`.** Inside a generically-named tree live things the name does not describe: a live inference backend's model store (`~/modelos/openvino/ir`, pointed at by the shims `~/modelos/.openvino-ir` and `produccion/<stack>/.openvino-ir`), and a qcow2 that is a *running* VM. Per entry, before deleting: (1) reverse-symlink scan for pointers INTO the tree — `find /home /opt /srv -maxdepth 5 -type l -exec readlink -f {} + | grep -F <candidate>`; (2) `docker inspect` mounts plus `grep -n <candidate> <compose>`; (3) an in-use check (`pgrep -af`, `lsof`, mtime within the hour). Delete the regenerable remainder, keep the anchored/live entries, and close with the one-line split — "borré 188 G, dejé `.openvino-ir` porque es el store de OVMS" is the whole report. Deleting the live one is the failure this bullet exists to prevent: it looks exactly like a model cache.
- `mv` of a multi-GB dir is an instant rename **only within the same filesystem**; across mounts it copies.
- Count what you moved (SFConflict: 58 not the ~20 visible at top level — nested ones exist).
- **Delegating the read-audit of a large remote filesystem to a subagent spins in place.** A "wait for the non-destructive inventory" subagent with a multi-TB remote scope and no per-command timeout loops on `find`/`sha1sum` over the whole tree, re-times-out every 180s, and ignores a steer because it's already deep in a stale tool call — doing nothing you could not do in two bounded SSH calls. Run the scan yourself when it's trivially parallelizable: `ssh host 'df -hT; du -sh <mount>/* 2>/dev/null | sort -hr | head'` then one bounded `find -maxdepth` with explicit `-not -path` exclusions and `timeout 100` per command. Reserve subagents for analysis tasks that genuinely need their own context, not for mechanical file listing. Disable a straggler subagent (`delegate_task stop`) once you have the numbers yourself rather than waiting for it.
- **Ownership of the child dir does not let you mutate it if the mount root is root-owned.** `/mnt/<array>` drilled out as `root:root 755` while its subdirs are `user:user`: `mv`/`rm` of those user-owned subdirs still fails `Permission denied` because the *parent* is not writable. Check `ls -ld <parent>` (not just `stat -c %U` the target) before judging the failure, and on hosts where `sudo -n true` succeeds just re-run the same `mv`/`rm` under `sudo` rather than backing off.
- **When judging whether a stale backup tar is deletable, list its top-level structure first, not just size+date.** `tar -tf <x>.tar | cut -d/ -f2 | sort | uniq -c | sort -rn` shows what's really inside: a raw pre-change snapshot of a *live* disk (containerd blobs = an active docker data-root, plus the very dirs you are about to delete) is obsolete the moment current state is verified, but the same listing would expose that a 'backup' is actually the only copy of live data. Drop the described subdir name from the judgment; read the manifest, then decide. `du --exclude`/`cut` over the huge tar via awk with quote-heavy one-liners trips the parser guard — use `cut`/`sort`/`uniq` (clean plumbing) instead of nested `awk` in the platform when it blocks.
- The generative work is the scan + report, not the `mv`. If you moved nothing because everything is referenced, that is still a valid, valuable result.

## Disk-full audit and offload to hosts with space

Class of task: "this host's disk is filling — what can move to another host with room?" Audit is read-only; nothing moves until the user approves the plan.

1. **Map the FS top-down before proposing anything.** `df -hT` + `lsblk` for the true device and free space, then level-by-level `sudo du -x -h -d1 <dir> 2>/dev/null | sort -rh | head -N` from `/` into each large home subdir. `-x` keeps the scan inside one filesystem (skips mounts). Docker volume sizes need root inside the dir: `sudo bash -c 'cd /var/lib/docker/volumes && du -sh */_data 2>/dev/null | sort -rh'` — a plain `cd` as the user fails on permissions.
2. **Verify a data path is really where it claims before sizing around it.** `findmnt <path>` / `mountpoint <path>` — a failed automount leaves an empty local placeholder directory behind, so the app writes to the local disk while everyone believes the data is on the NAS. Check `systemctl list-units --type=automount` for `failed` and read the fstab source host, then confirm that path still exists ON the remote (`ssh host ls /mnt/<mount>`). Rename/removal of a remote array (e.g. md0 remounted under a new name) breaks the fstab source silently. Fix = recreate the dir on the remote, repoint fstab, migrate the placeholder contents, remount — before any re-download/re-generation runs and fills the local disk.
3. **Verify remote capacity before recommending moves.** `ssh user@host 'df -hT | grep -vE "tmpfs|udev|overlay"; lsblk'` for each candidate destination. Propose per-source targets in a table (origin, size, destination, note) totalling the headroom gained.
4. **Rank what is transferable by temperature, not just size.** Cold archive first (VM disks and ISOs, document/video libraries, backups, firmware zips, stale `*.bak` config dirs) — these move freely. Runtime-sensitive stays: model dirs and caches bind-mounted into running containers, containerd (can duplicate docker image content — audit before pruning), flatpak app data (relocation is manual). Regenerable-but-expensive (compiled inference caches, `uv`/`pip` caches, journal) is a local-delete option, not a transfer — offer it separately and flag the rebuild cost.
5. **Report, then execute on approval.** Deliver: broken mounts found, deletable locally (sizes), transferable (sizes + destinations), and a 3-step plan. Moving tens of GB of personal/clinical data needs the user's explicit go-ahead; the safe local cleanup can be offered as step 1.

**Never quote a cluster/network filesystem's free space without three numbers.**
On GlusterFS `df` passes through the `statfs` of the tightest brick, so a volume
can read "95% full" when its payload is only 714 GiB and the *other* consumer on
that same disk (e.g. a VM image store) is what really decides the figure — and
the inverse also happens. Get (a) `df -h` per brick on every peer, (b) a real
`du -sb` of the volume payload, (c) the per-dataset breakdown inside the volume.
Same rule for sshfs/NFS targets: `df` there is the server's, not the share's.
Free space *on the swarm* is reclaimed by deleting inside the mounted volume
(all replicas update); deleting on a brick only desynchronises it. Recipe:
`references/gluster-volume-space-audit.md`.

**Prove the source host has no other consumer before relocating a dataset.**
Run the dependency scan on the *remote* side too, not just locally: enumerate the
remote container bind-mount sources with `docker inspect` (each container's
`.Mounts[].Source`) and grep for the candidate path, plus grep the remote
`/etc/cron*`, `/etc/systemd/system`, `/etc/fstab`. Zero hits means the tree is free
to move; keep the source in place as rollback until the moved copy is verified
in place.

**Re-measure disk free space after any long write, it does not climb monotonically.**
A Seafile/SeaDrive flight can start at 88% full and end at 100%/2 GiB free an
hour later: `.seadrive/data/file-cache` is a local on-demand download cache that
a big `rsync` into `~/SeaDrive` fills to the tune of tens of GB. It is regenerable
(sources are in the Seafile server; files re-download on access) — clearing it is
the fastest zero-risk release when the root is `<~5%` free. `df` before and after
inside the same op, and check the cache dir when the delta is unexpectedly bad.

**Copying INTO SeaDrive: rsync `-a` is wrong and `set -e` makes it worse.**
SeaDrive is a FUSE mount that refuses to set mtimes/dir times, so `rsync -a` floods
the log with `failed to set times` and exits 23; wrapped in `set -e` the whole batch
aborts on the FIRST group and later groups silently never run (A2 sent 2 G, A3/A4
never started). Use `rsync -r` (recursive, skip timestamp/owner preservation) for
FUSE targets and do NOT `set -e` around rsync — treat a nonzero exit as "inspect,
continue", not "die". And verify a FUSE copy with **file counts, not `du -sh`**
(SeaArrive reports 0 via `du`); `find <src> -type f | wc -l` vs `find <dst> -type f
| wc -l` is what actually proves it.

**The shell's cwd keeps a mount busy.** `umount /mnt/<data>` returning "target is
busy" when no process is using the mount is usually the (root) shell itself sitting
with cwd inside it. Run the batch from `/` so `umount` and any subsequent
reformat/relabel of the data partition succeed in sequence. Reformat only after
every source is verified copied to its destination (file-count check).

## References
- `scripts/dedup_scan.py` — size+hash duplicate scanner for two trees with sane exclusions; prints JSON groups.
- Skill `linux-app-removal` — when the thing being removed is an installed application (package, autostart, repo, icons, caches), not a directory tree.
- `references/model-store-consolidation.md` — this host's model/cache stores, their consumers, and the post-move verification set.
- `references/2026-10-04-workspace-cleanup.md` — worked example: 39 GB mess, Seafile conflicts, service-anchored dirs.
