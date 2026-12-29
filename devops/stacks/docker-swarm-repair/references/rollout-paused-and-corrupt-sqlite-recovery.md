# Frozen rollout + storage-cascade repair (worked example)

Real incident, 4-node RPi Swarm (`security-stack-rpi3b`). Two services stuck at
`0/1` for ~2 days. The root cause was a storage cascade, not the services.

## The cascade

1. Node `.105` (RPi5 + Penta SATA HAT) lost its SSD from the bus with a PHY-layer
   SCSI error:
   `SError { BadCRC Dispar Handshk PHYInt CommWake 10B8B LinkSeq }` then
   `ata1: softreset failed (1st FIS failed)` — the drive stops responding.
2. That SSD hosted the GlusterFS brick `gv0` (replica 2 + arbiter). The brick
   flipped to `Online: N` while the volume kept serving from the surviving data
   brick + arbiter — which is why `ls` / `dd` on the Gluster mount still "worked"
   intermittently and the outage looked like a Portainer-only problem.
3. Anything writing across that window got EIO, and every SQLite file touched by
   EIO came back **corrupted** (`database disk image is malformed`).
4. Each service hit `on-failure: pause` and/or exhausted `RestartPolicy.MaxAttempts`
   → frozen at 0/N. Swarm never recreated the task, even hours after the filesystem
   was verifiably healthy again.

## Diagnosis order that works

```bash
# which services are NOT converged (replicas field is running/desired)
docker service ls --format '{{.Name}}\t{{.Replicas}}' | awk -F'[ /]' '$2!=$3'
# frozen rollout?
docker service inspect <svc> --format '{{json .UpdateStatus}}'
# retries left?
docker service inspect <svc> --format '{{json .Spec.TaskTemplate.RestartPolicy}}'
docker service ps <svc> --format '{{.Name}} {{.Node}} {{.CurrentState}} {{.Error}}' | head -5
# THE REAL ERROR lives here, not in service ls:
docker service logs --tail 20 <svc>
```

`docker service logs` on the crash-looping task is what exposes the actual fault.
In this incident it showed the three-stage progression
`chmod ... crowdsec.db: input/output error` → `unable to open database file (14)`
→ `database disk image is malformed` — i.e. the storage fault had already turned
into data corruption.

## Fix 1 — unfreeze the rollout

```bash
docker service update --force --update-failure-action continue <svc>
```

Setting `--update-failure-action continue` matters: it neutralises the `pause`
policy so the next failure does not silently re-freeze the service.

Verify by task uptime GROWING, never by a single `docker service ls` — a crashing
service can blink `1/1` between restarts:

```bash
sleep 40; docker ps --filter name=<svc> --format '{{.Names}} {{.Status}}'
```

## Fix 2 — corrupt SQLite on a shared/network FS

Do NOT wipe it blind; `sqlite3 .recover` salvaged every table here.

```bash
# 0. stop writers first
docker service scale <svc>=0

# 1. salvage — run on a swarm node that has the mount; any image with the sqlite CLI
docker run --rm -v /mnt/swarm-gluster/swarm-storage/security-stack/crowdsec/data:/d alpine:3.20 sh -c "apk add -q sqlite >/dev/null 2>&1; sqlite3 /d/crowdsec.db .recover > /d/rec.sql; sqlite3 /d/crowdsec.recovered.db < /d/rec.sql; sqlite3 /d/crowdsec.recovered.db 'PRAGMA integrity_check;'"

# 2. swap in — DROP THE STALE WAL. A -wal left from the broken period will
#    re-corrupt the freshly recovered file.
#    mv db -> db.corrupt.<ts> ; rm -f db-wal db-shm ; mv recovered db ;
#    chown root:root db ; chmod 640 db

# 3. bring it back
docker service scale <svc>=1
```

Notes:

- `.recover` emits `INSERT INTO sqlite_sequence ...`, which fails with
  `Parse error` when the table does not exist yet. Harmless — SQLite recreates it
  on the next AUTOINCREMENT insert.
- Verify with the app's own client, not with `docker service ls`:
  `docker exec $(docker ps -q -f name=<svc>) cscli lapi status` and
  `cscli decisions list`. Check the LAPI is really serving, e.g. `curl :6060`.

## Shell-quoting pitfall over SSH

Nested `$(...)`, `(...)` and `< file` inside an
`ssh "… docker run … sh -c \"…\" …"` chain get evaluated by the LOCAL shell and
blow up with `bash: line 1: file: No such file or directory`. Keep the remote
command in single quotes, avoid command substitution, and keep redirections
inside the innermost double-quoted `sh -c`.
