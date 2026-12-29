---
name: gluster-storage-cluster-ops
description: Use when Gluster needs heal, capacity or migration work.
version: 1.3.0
author: hermes-curator
license: MIT
metadata:
  hermes:
    tags: [glusterfs, storage, heal, split-brain, homelab, raid]
    related_skills: [homelab-system-troubleshooting, docker-swarm-repair]
---

# GlusterFS storage cluster ops

Health checks, heal monitoring, split-brain triage, and capacity/migration work (replicate → distributed, pulling big directory trees into the volume) on a cluster spread over several Pi/nodes. Commands run as root on any peer; the `gluster` CLI is node-agnostic, so pick the node with the most free CPU/RAM headroom.

## When to Use

- A brick/node went down or rebooted and you need to know whether the volume is healthy again.
- A heal is running (or seems stuck) and you must report progress and ETA.
- `glustershd.log` shows split-brain / gfid mismatch, or files are missing on one brick.
- A node changed IP and you must confirm the peer is still reachable.
- A volume is full while another brick has terabytes free, or you are converting replication to distribution.
- Large data trees outside the cluster must be moved inside it (§10, `references/distributed-migration.md`).
- A workstation freezes while mounting cluster storage over sshfs.

## 1. Health check, in this order

1. `gluster peer status` — every peer must say `Peer in Cluster (Connected)`. A missing peer is the root cause most of the time; nothing else is worth measuring until peers are back.
2. `gluster volume status <vol> detail` — per brick: `Online: Y`, `Disk Space Free`.
3. `gluster volume info <vol>` — confirm type and `Status: Started`. Record whether it is `Replicate 1 x (2 + 1) = 3` (2 data + arbiter) or pure replicate: it decides whether split-brain can ever self-resolve (see §4).
4. `gluster volume get <vol> all | grep -E 'heal-timeout|quorum|ping-timeout|shd-max-threads'` — quorum settings and heal cadence explain most odd behaviour.
5. Real write/read test through the mount: 16 MB `dd` from `/dev/urandom`, `sync`, `md5sum`, re-read, compare, delete. A volume can be `Started` with all bricks `Online` and still fail writes; only the test proves quorum.
6. `df -h` inside the mount is NOT the volume's capacity — it reports the filesystem of whichever brick the client stats. Read capacity per brick (§2) and say so explicitly, or you will report "96 % full"   on a volume with 1.4 TB free.
7. On every client that mounts it, `ls <mount>` must not answer `Transport endpoint is not
   connected`. After a brick-node reboot or a SATA/PCI drop the client's fuse mount is dead even
   when every brick reads `Online: Y`; recover per client with `umount -l <mount>; sleep 2;
   mount -a` and confirm with `ls <mount>/<known dir>`. Then restart the consumers (§11): a
   container resolved the bind mount at start and keeps the dead namespace, so the app reports
   the volume as broken while the cluster is healthy.


## 2. Heal progress: measure bytes, not commands

- `gluster volume heal <vol> info summary` blocks for minutes and can come back empty even with every brick online. Never make it the gate. Run the plain `gluster volume heal <vol> info` under `nohup timeout 600 ... > /tmp/heal.txt &` and treat its entry list as a snapshot that keeps growing while clients write.
- The dependable progress signal is the destination brick growing: `du -sm <brick>` twice, N seconds apart → MB/s → ETA from `(source_size - dest_size) / rate`. Use `scripts/heal-progress.sh`.
- Track file count too (`find <brick> -type f | wc -l` on both sides). Bytes closing while file count lags means data heals are ahead of entry heals; entry heals catch up late and then jump in bursts, so never declare success on size alone.
- On Pi-class hardware the whole shd sustains ~60-75 MB/s and entry heals crawl (single-digit files/min) while a large data heal runs. Budget hours. Confirm the source brick size is static before trusting an ETA.
- `gluster volume heal <vol>` with no arguments launches an index self-heal cycle: cheap, no full crawl, the right way to re-test right after a repair. Never use `gluster volume heal <vol> full` to chase one file — it re-walks every inode and hammers the bricks that are already the bottleneck.

## 3. Never count `trusted.afr.*` xattrs as pending work

`trusted.afr.<vol>-client-N` exists (often all-zero) on nearly every file of a healthy brick, so `getfattr ... | grep -c trusted.afr` returns a large number that even grows during a heal. It measures nothing. Pending work = the `heal info` entry list plus the brick byte/file delta.

## 4. gfid split-brain: verify before you resolve

`glustershd.log` may repeat, every heal cycle:

    afr_gfid_split_brain_source: Gfid mismatch detected for <gfid:...>/name
    afr_gfid_split_brain_source: No majority to resolve gfid split-brain

With two data bricks there is no majority, so it never self-resolves and the same paths repeat for hours. Do NOT jump to `gluster volume heal <vol> split-brain source-brick`; first prove the conflict still exists.

1. Timestamps of the last occurrence: `strings glustershd.log | grep -E 'Gfid mismatch|No majority' | tail -3`. Errors that stop when the missing peer/arbiter comes back usually mean the entry was recreated with a common gfid and the conflict is gone.
2. Compare the real gfid on both bricks: `getfattr -n trusted.gfid --absolute-names <path>` on each node. Identical value ⇒ no split-brain, nothing to choose between.
3. Absence on one brick proves nothing: a dangling dentry keeps the name invisible (`ls` on that brick says "No such file") while the peer still holds real content. Test it through the client instead — if reading or deleting the file via the mount returns `Input/output error`, the entry is broken and will never heal on its own; repair it with `references/gfid-split-brain-repair.md`.
4. Only with two different gfids do you pick a source (newest mtime, or largest), back up the loser, delete it on the discarded side and let heal copy the kept one.

Force-resolving a phantom conflict deletes good data from a live brick. The check costs two commands.

## 5. Resolve a gfid to a path on a brick

`<brick>/.glusterfs/<gfid[0:2]>/<gfid[2:4]>/<gfid>` — a hardlink for files, a **relative symlink** for directories. `find <brick> -samefile <that path>` therefore finds nothing for a directory; use `readlink -f` on the symlink instead:

    p=$brick/.glusterfs/${g:0:2}/${g:2:2}/$g; readlink -f "$p"

## 6. Comparing two bricks without false positives

Files the heal already created but has not yet filled appear as **0-byte placeholders**, so comparing `path + size` marks every in-flight file as a difference. Compare path lists only:

    find . -type f -printf '%p %s\n' | sort > /tmp/a.lst   # per node
    cut -d' ' -f1 a.lst | sort > a.txt
    comm -13 a.txt b.txt   # only on b → pending entries
    comm -23 a.txt b.txt   # orphans on a → inspect before deleting

Once writers are stopped, a path+size diff is the verification gate — `rsync` exit status is
not: a final pass can exit `rc=0` and still leave a few small files behind. Split every absence
into excluded-by-design (same `--exclude` patterns you copied with), rsync temp (`.<name>.<random>`),
and real misses, and `ls -la` each real miss on both sides before calling it loss or noise.
`scripts/manifest-diff.sh <src> <dst> '<exclude-regex>'` does the whole classification and
aborts on an empty manifest — the tell-tale of a broken inline filter that otherwise prints a
convincing `0/0`.

## 6b. Cross-swarm client loses /etc/hosts → fuse dies with authelia 0/1
A client of another swarm that mounts `<cluster>:/gv0` can lose its `/etc/hosts` entries for the brick hostnames (reboot/firstboot) while the server cluster is perfectly healthy. Symptom chain: client `ls /mnt/swarm-gluster` → `Transport endpoint is not connected`; `mount -a` / direct mount → `Mount failed`; `/var/log/glusterfs/*.log` tail → `0-gv0-replicate-0: no subvolumes up`; and crucially `getent hosts <brickhost>` returns EMPTY. The dead fuse then blocks fibers: a Swarm service whose bind mount lives under the mount gets `Rejected: invalid mount config... transport endpoint is not connected`, drops to 0/1, and every NPM host behind that service as `auth_request` answers **500** on the public domain while local-IP backends keep working. Fix in order: (1) append the brick hostname→IP lines to /etc/hosts on the client (check `getent hosts` first, it is the discriminator), (2) `mount -t glusterfs <brickhost>:/gv0 /mnt/swarm-gluster`, (3) `docker service update --force <svc>` so Docker re-resolves the bind mount.

## 6b. Firewall del nodo brick: ufw bloquea el puerto de datos del fuse
El cliente fuse negocia con el brick por un puerto **ephemeral** distinto del 24007 (p.ej. 58168). Si el ufw del nodo brick bloquea ese puerto, el fuse queda enfermo: el mount existe y `ls` del directorio raíz funciona, pero cualquier operación que toque el subvol caído da EIO (`mkdir: cannot create directory ...: Input/output error`) y las escrituras se cuelgan. Síntoma típico: el mismo bind mount funciona desde el host pero da EIO desde el namespace de un contenedor. Diagnóstico: `gluster volume status <vol>` imprime el puerto real del brick; probarlo con `nc -zv <brick> <puerto>` desde el cliente y mirar las reglas de ufw del nodo brick. Fix: abrir en el ufw del nodo brick el rango completo de gluster (`ufw allow 24007:24009/tcp`, `ufw allow 49152:49262/tcp` y lo mismo en udp) — los puertos de brick son efímeros y hay que abrir el rango, no solo el que salió en `volume status` —, `systemctl restart glusterd` en ambos nodos y remount limpio del fuse (matar el proceso fuse por PID, `umount -l`, remontar). Ojo: tras reiniciar glusterd el cliente fuse viejo queda huérfano (conexión muerta) hasta que se remonta; el remontaje usa `mount -t glusterfs -o log-level=ERROR localhost:/gv1 <mount>` — la opción `heartbeat` no la acepta el helper y falla `Invalid option: heartbeat`. No es un bug de gluster: es la única conexión que atraviesa el firewall.

## 6d. Sacar datos de un volumen con fuse enfermo: leer el brick, no el mount
Cuando el fuse del cliente está corrupto (lecturas truncadas, `Error -5 while decompressing`, ficheros que aparecen y desaparecen), no copiar a través del mount: leer el **brick path directo** (ext4 local, sin fuse) en el nodo que lo aloje. En un volumen distributed cada fichero vive en un solo brick, así que hay que copiar de **ambos** bricks y fusionar en el destino. Los dirs con permisos 700 del uid de la app (conf, ccnet, logs) dan Permission denied a rsync lanzado como usuario normal: usar pipe de tar con sudo en ambos extremos (`sudo tar -C <brick> -cf - <ruta> | ssh <otro> 'sudo tar -xf - -C <dest>'`), que preserva dueño y permisos y no se detiene en los dirs cerrados. Verificar el conteo de ficheros en destino (`find <dest> -type f | wc -l`) contra el esperado, no el tamaño de rsync: un rsync sobre fuse enfermo puede reportar GB transferidos y dejar un destino incompleto.

## 6c. `pkill -f` mata la propia sesión ssh
`pkill -f patron` desde un `ssh host 'pkill -f patron'` coincide también con el propio proceso `bash -c` que lleva la orden (su cmdline contiene el patrón) y mata la sesión antes de imprimir nada: el ssh sale 255 sin output, y parece que el comando "no hizo nada". Usar `pgrep -f patron` + `kill <pid>` por PID, o el truco del corchete (`pkill -f 'proces[o]-name'`) para que el patrón no se auto-coja.

## 7. Peers are keyed by hostname, not IP

`gluster peer status` shows hostnames, so a node that changes IP after a reboot keeps working as long as `/etc/hosts` maps its hostname to the new address on every peer (`getent hosts <node>` on all three). Do not reconfigure the volume for an IP move, and do not chase a dead IP: check ARP and `getent` first.

## 8. Clients that mount the cluster over sshfs

Mounting a brick export over sshfs into a workstation freezes that workstation when the Pi saturates I/O: every process touching the mount goes D-state and PSI `io full` pins the desktop while RAM, swap and CPU look innocent. Remove such a mount cleanly:

- comment the fstab line **and** stop+disable the generated automount unit — systemd escapes the hyphens (`mnt-pi\x2dnas-raid\x2dhdd.automount`); get real names with `systemctl list-units --type=automount | grep mnt`;
- `umount -l` when the mount is stuck, then `systemctl daemon-reload`;
- verify `mount | grep -E 'sshfs|<host>'` returns nothing.

Snapshot fstab first: `cp -a /etc/fstab /etc/fstab.bak-$(date +%F)`.

When the goal is a mount that exists **at boot** instead of on first access, drop
`x-systemd.automount` and leave the entry as a plain
`_netdev,nofail,x-systemd.mount-timeout=20` mount. Then `systemctl stop mnt-<escaped>.automount`
and `systemctl daemon-reload`: an automount unit left loaded keeps answering the path, so
`mount`/`findmnt` still report `autofs` and the fstab edit looks like it did nothing. Point
`backupvolfile-server=` at an **IP, not a hostname** — at boot the client has no DNS, and a
hostname there turns the failover path into a 20 s stall. `mount` prints
`mount option 'nofail' is not handled (yet?)` for glusterfs; that is the fuse helper ignoring
an option systemd already honours, not an error.

Retiring an obsolete mountpoint: `find <dir> -depth -type d -empty -delete` only removes the
tree while it is genuinely empty, so a directory holding one stray file survives and gets
reported instead of silently deleted along with the rest.

## 9. RAID0 under a brick has zero tolerance

A brick on a md RAID0 doubles capacity and removes all redundancy: losing either member loses the brick, and in a distributed volume that slice is gone. Check SMART per member (`smartctl -A /dev/sdX`). Tens of thousands of `Reallocated_Sector_Ct` / `UDMA_CRC_Error_Count` with SMART still saying PASSED means a disk that will drop off the SATA bus. Say that plainly instead of calling the array ready because `mdadm --detail` reports `clean`.

When a brick reports `N` while `gluster volume start <vol> force` says success, read the brick log and the brick host's dmesg before touching the volume: `posix_fs_health_check ... open_for_write() ... Read-only file system` + `health-check failed, going down` means the brick's backing filesystem was remounted read-only (I/O errors, failed array), not a gluster bug; `index.c: ... Failed to create [Input/output error]` on restart confirms it. On the brick host check `cat /proc/mdstat`, `ls /dev/sd*`, `sudo dmesg -T | grep -iE 'EXT4-fs|md0|ata|I/O error'` and `mount | grep <fs>` — `mount` can still print `rw` while writes fail with EROFS because ext4 hit `Detected aborted journal` / `Remounting filesystem read-only`. With a broken RAID0 the brick cannot be recovered in software: restore the SATA link/power and both members, or accept that its slice is unavailable.

Mounting a distribute volume with one brick down still succeeds (one surviving brick serves its files; paths hashed to the dead brick return EIO/`Transport endpoint is not connected` later). The client fuse mount can die while `mnt-<name>.mount` still reads `active`; repair with `umount -l <path>`, `systemctl reset-failed mnt-<escaped>.mount`, `systemctl start mnt-<escaped>.automount`, then `ls <path>` to trigger it, and verify with `mount | grep <path>` plus a real directory listing (not just `systemctl is-active`).

**Prefer `x-systemd.automount` in fstab for `nofail` gluster mounts on workstations.** A plain `_netdev,nofail,x-systemd.mount-timeout=20` entry still leaves `mnt-x.mount` failed when bricks are not ready at boot (e.g. brick host rebooting); systemd marks the boot degraded, and on a host whose console is a DisplayLink monitor GRUB recordfail then leaves the boot blocked on an invisible menu. With `defaults,_netdev,nofail,x-systemd.automount,x-systemd.mount-timeout=20` the boot never waits, the automount unit stays active and the first access retries; `backupvolfile-server=` must be an IP. After editing fstab, `cp -a /etc/fstab /etc/fstab.bak-...`, `systemctl daemon-reload`, and check `systemctl cat mnt-<name>.automount` exists.

## 10. Replicate → distributed: layout, capacity and data migration

- Say the trade in one sentence before creating anything: distributed sums the bricks and drops the `min()` ceiling, but a brick loss loses that hash slice with no heal to run. Replication removal is a capacity decision, not an availability one.
- **The hash range is split evenly across bricks; what skews placement is free space.** `fix-layout` assigns equal ranges, but `cluster.min-free-disk` (10 % default) makes a brick above the threshold refuse new files and DHT redirect them to another subvol: a 93 %-full brick keeps ~13 % of what you copy and the other one absorbs the rest. `cluster.weighted-rebalance on` (default) then pulls files towards the emptier brick at rebalance time. This is invisible in `df` and fatal later: the receiving brick fills while the other stays idle, then the next migration hits ENOSPC on one brick with terabytes free on the other.
- Read the real ranges with `getfattr -m . -d -e hex --absolute-names <brick>` and look at `trusted.glusterfs.dht`. The xattr is named `dht`, not `layout` — grepping for `layout` returns nothing and looks like a missing attribute; `-m trusted.glusterfs.dht` matches only the range (`.commithash` carries none). An even split on two bricks reads `0x0000000100000000000000007ffffffe` vs `0x00000001000000007fffffffffffffff`.
- Measure real placement per brick, never from the client: `du -sm <brick>` on each node vs `du -sm <mount>`. A 7 MB brick next to a 17 GB client view means everything is on one brick.
- To fix it, free space on the starved node **first**, then `gluster volume rebalance <vol> fix-layout start`. fix-layout rewrites directory layouts from current free space and only then do new writes prefer it; it moves no data. `gluster volume rebalance <vol> start` is what actually moves existing files (hours for hundreds of GB on Pi-class hardware, but fast when the tree has few large files).
- Both forms still exist in GlusterFS 11 (`gluster volume rebalance <vol> help` prints the syntax); a `fix-layout` over a few thousand large files finishes in seconds and `rebalance status` then reports `fix-layout completed`. `start` prints `Rebalanced-files` and `size` per node — divide `size` by run time for the real rate (~100 MB/s on Pi + GbE) and cross-check that the source brick's `df ... avail` is climbing, which is the figure that decides whether the next copy fits.
- `rebalance status` prints **one row per node** and each node's rebalancer finishes on its own: one node reads `completed` while another still says `in progress`, so gate on `grep -c in.progress == 0` (or every row `completed`), never on the first `completed`. A non-zero `skipped` is normal — it counts files already sitting on the right subvol — and `failures` is the only column that should be zero. Expect a distribute volume to end near-but-not-exactly 50/50: the target is equal *free* space, and the starting free space differs (`weighted-rebalance on`).
- `du -sm <brick>` as a non-root user undercounts and prints `cannot read directory <brick>/.glusterfs: Permission denied`; run it under `sudo` or read capacity from `df` — a short `du` figure is a permissions artifact, not a lost brick.
- Order that avoids ENOSPC: fix-layout → `start` (migrate what is already written) → copy the next tree in. Copy first and the new data hashes straight into the brick with no room, while the brick with terabytes free only receives redirected leftovers.
- On a distribute volume `df` adds up the used space of the brick filesystems, so a brand-new empty volume reports the used of every *other* tree on those disks. Read per-brick `df`, not the mount's used figure.
- Fill a new distributed volume from a host that is also a brick: rsync runs as a local read and half the writes cross the network, so budget ~50-100 MB/s regardless of local disk speed.
- Migration, cutover and verification recipe: `references/distributed-migration.md`.

## 11. Mount cutover: stale namespaces and `--delete`

- After `umount`/`mount` on a node, running containers keep the **old mount namespace**: they still see the unmounted volume. Restart every service whose bind mount lives under the path — `docker service update --force <svc>` for swarm services, `docker restart` for plain containers — or they will silently write into a detached filesystem.
- When rsync'ing a volume root into another volume that also gained sibling trees, `--delete` must be paired with `--exclude <sibling>`: excluded paths survive `--delete` (only `--delete-excluded` removes them). Without the exclude the pass deletes the tree you just migrated.
- Swap the volume name in fstab on every client in one sweep (`sed -i 's|:/gv0|:/gv1|' /etc/fstab`), keep the `backupvolfile-server=`, stop the systemd automount unit before `umount`, and remount via `mount <path>` so the automount unit is regenerated.
- `docker service scale` / `update` only reaches services in the swarm the CLI is pointed at. When one volume is consumed by stacks living in **two different swarms**, scale down on a manager of each one — `docker service ls` on the wrong leader shows a short or empty list and silently leaves a consumer running through the cutover. Check `docker node ls` per host to know which swarm you are on before trusting any service list.

- **Enumerate every consumer of the volume before touching the first host, then get explicit scope from the user.** A host that merely mounts the volume is a consumer even if it belongs to a different swarm than the one you are migrating, and its `fstab` line must be cut over or explicitly excluded. Grep the mount path in `/etc/fstab` and run `findmnt -no SOURCE <path>` on each candidate host, print the list with what each one stores there, and confirm — the host list in the migration doc is a plan, not authorization. Include the ex-arbiter and any brick host that mounts the volume through `localhost:`: they are easy to forget because they are not clients in the usual sense.
- **Say the cost of an excluded consumer before executing, not after.** The old volume's space is held by the volume on each brick, not by its clients, so leaving one consumer on the old volume means the old volume cannot be deleted: no space is reclaimed, and the tree exists twice and diverges from the moment both sides accept writes. That is a decision the user makes, not a detail of the cutover.
- When the user narrows scope mid-cutover, revert the hosts already switched and report per-host state (`fstab` line + `findmnt` source + backup file present) — do not re-argue from the plan.
- **Per-host `fstab` backup is the progress marker.** `cp -a /etc/fstab /etc/fstab.pre-<vol>-$(date +%Y%m%d-%H%M%S)` before editing each host. After an interruption the presence of that file plus the `findmnt` source is how you tell which hosts were already cut over, so a resume never re-does or skips one. Revert = restore the newest backup, `systemctl daemon-reload`, restart the automount unit, then verify the source is the old volume again.
- **Push a script instead of nesting quotes through ssh.** `ssh host 'cat > /tmp/x.sh' < local.sh` then `ssh host 'echo <pw> | sudo -S bash /tmp/x.sh'`. Nested `sh -c "..."` inside ssh single quotes drops backslashes, and a mangled `grep` returns empty output that reads exactly like "the line is not there" — a false negative that nearly got a correctly configured host rewritten by hand. When absence matters, dump the file (`cat -A /etc/fstab`) instead of grepping for one field; never conclude a config line is missing from a doubly-quoted remote command. `scp` is unavailable on minimal DietPi nodes (`/usr/lib/sftp-server` missing), while `ssh 'cat > path'` always works.

## 12. Reporting a migration in flight

A status question mid-migration gets four numbers and one sentence, nothing else: transfer rate, bytes/percent done against the real source total, ETA, and free space per brick (that is the figure the next step depends on) — then the next gated action and what it costs in downtime. No recap of the topology, no re-explaining decisions already taken, no narration of the commands just run; the user knows this cluster. Close with the one open decision (e.g. whether to take the outage window now) rather than assuming it.

Read the run's handoff/migration doc for the **plan**, never for the **state**: it is written at
a checkpoint and lags the live cluster (a doc can say "services 1/1, step 6.4 pending" while the
services are already at 0/0 and the final pass finished). Measure peer status, mounts, service
replica counts, free space and the last log summaries, answer from the measurements, then write
the verified snapshot back into the doc before replying — and name the check behind every
"completado" you report, because the user audits claims against measurements.

## 13. Renaming a mount that hosts a brick is not a mount rename

A brick's export path is **stored in the volume metadata** (`gluster volume info` prints it). Moving the tree with `mv` — even with every byte intact — leaves the volume pointing at the old path, so the brick comes up `N`/offline and the volume degrades; on a distribute volume that slice simply drops out of the namespace. Do not treat a filesystem rename as a gluster operation. The correct move is `gluster volume add-brick <vol> <host>:<new-path>`, then `gluster volume remove-brick <vol> <host>:<old-path> start`, with **both paths alive** so gluster migrates the data itself — never a bare `mv` of the brick directory.

- **Check the volume type before any `remove-brick ... force`.** The CLI warns "Remove-brick force will not migrate files from the removed bricks" — on a distribute volume (no replica) that call removes those files from the namespace; it is only safe when the data lives on a surviving replica. `gluster volume info` → `Type: Replicate` vs `Type: Distribute` decides it.
- **On this homelab the same mount is usually ALSO the Docker data-root** (`docker info | grep 'Docker Root Dir'`, and `/etc/docker/daemon.json` `data-root`). Renaming the mount without flipping daemon.json and re-binding every service leaves Docker stuck `activating` (swarm down) because the data-root path is gone. A brick mount is rarely a plain data disk — confirm both before proposing a "rename".
- **The gluster `y/n` prompt over ssh without a TTY loops forever**: `echo y |` / `printf 'y\n' |` does not satisfy it because it reads from the controlling terminal. Run gluster through a pty (`ssh -t host 'sudo gluster ...'`) or `--mode=script`; never ship `... force` into a non-interactive ssh and expect it to answer.
- **Recover a brick whose export path was briefly missing** (mount unmounted/renamed and restored): once the dir is back at the expected path, `gluster volume start <vol> force` brings that brick `N → Y`, then `volume heal <vol> info` converges to 0 entries.
- **Rollback of a partial mount-rename needs no data copy.** If the "move" was within the same md/block filesystem, remount the array at the ORIGINAL mountpoint (fstab back + `mount -a`), verify with `mount | grep` and `ls -d <path>/docker <path>/gluster_bricks/*`, restart Docker with daemon.json reverted — the data never left the array. Sanity-check a suspicious `mv`: one that returns in under a second for ~TB of data moved nothing (`|| true` swallowed the failure); confirm the data still sits on the source by having the same filesystem show it at a remount.

When this has already gone wrong (mount half-renamed, bricks offline, Docker `activating`), reporting order is: which gluster volumes were actually mutated (`volume info` brick list — the last failed command may never have run), an explicit no-data-loss statement backed by the brick dirs still present on the array, then the recovery steps above.

## Reference

`references/distributed-migration.md` — end-to-end recipe for converting a replicated volume to distributed and pulling a large external tree (hundreds of GB, thousands of files) into it: brick sizing, batched `rsync --remove-source-files` sized to the receiving brick's headroom, manifest verification when the source is deleted, cutover order and cleanup.

`scripts/heal-progress.sh` — samples brick size and file count on both nodes, prints MB/s, ETA and the pending-entry delta; run it instead of re-deriving du/date arithmetic by hand.

`scripts/manifest-diff.sh` — src/dst path+size manifest diff for a copy or cutover: classifies absences as excluded / real, prints byte totals, refuses an empty manifest (false pass) and names the files to inspect on both mounts.

`references/gfid-split-brain-repair.md` — verified end-to-end repair of a single file stuck in gfid split-brain on a 2-data-brick volume (EIO through the mount, brick-side delete, rewrite via the client, orphan `.glusterfs` hardlink, exit criteria).
