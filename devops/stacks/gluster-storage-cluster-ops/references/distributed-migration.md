# Replicate → distributed + external tree ingestion

Recipe for the two jobs that usually come together: drop replication to gain capacity, and
move a large directory tree that lives outside the cluster into the new volume without
losing data or filling one brick.

## 0. Budget before touching anything

- Per-brick free space, not the mount's: `df -h <brick-mount>` on every node, plus
  `gluster volume status <vol> detail | grep -E 'Brick|Online|Disk Space Free'`.
- `gluster volume info all` — record type, `Status`, and which peer is arbiter-only (it holds
  no data and cannot become a data brick: a 200 GB disk with 130 GB free adds ~3 % capacity
  and a whole new failure surface, usually not worth it).
- Usable capacity of a distribute volume = sum of brick free space. Replication removal frees
  the replica, it does not invent space; write down both numbers so the plan is auditable.
- `find <src> -type f -printf '%s\t%P\n' | sort > /root/<tree>-manifest.txt` **before** any
  move. That manifest is the only integrity baseline you will have once the source files are
  deleted. `%s` is **bytes** — never mix it with GiB batch thresholds without dividing.

## 1. Create the distributed volume

    gluster volume create gv1 <host1>:/path/brick1 <host2>:/path/brick2 force
    gluster volume set gv1 performance.readdir-ahead on
    gluster volume set gv1 performance.write-behind on
    gluster volume set gv1 performance.cache-size 256MB
    gluster volume set gv1 network.ping-timeout 10
    gluster volume start gv1

- No `replica`/`arbiter` keyword ⇒ distribute. Verify with `gluster volume info gv1`.
- Mount with a failover volfile on every node, including the brick hosts themselves
  (`localhost:/gv1` plus `backupvolfile-server=<other peer>`), at a **temporary** mountpoint
  first (`/mnt/gv1`) so the production path keeps serving the old volume until cutover.

## 2. Check where DHT actually puts data (before the big copy)

    du -sm /path/brick1 /path/gv1-mounted-dir     # on each brick host

The hash range is split evenly across bricks, but a brick above `cluster.min-free-disk`
(10 % by default) stops accepting new files and DHT redirects them, so during a copy a
nearly-full brick keeps ~0 % of the tree and the other one takes all of it. Measure after the
first few GB instead of assuming; read the real ranges with
`getfattr -m . -d -e hex --absolute-names <brick>` → `trusted.glusterfs.dht` (grep for `dht`,
never `layout`). If the receiving brick cannot hold the tree, free space on the starved node
first, then `gluster volume rebalance <vol> fix-layout start` (seconds) **and**
`gluster volume rebalance <vol> start` (hours) — fix-layout alone leaves already-written data
where it was, so the headroom you think you created is not there yet.

## 3. Batched copy, sized to the receiving brick's headroom

Files-per-batch is the wrong unit; **bytes** is the unit, because the constraint is one
brick's free space (roughly half of each batch lands there). Keep every batch well under
2× that headroom, and make sure the largest single file also fits.

- Build file lists from the manifest (paths relative to the tree root), ~150 GiB each.
- Copy with source removal only on success:

      rsync -a --remove-source-files --out-format='%t %l %n' \
            --files-from=/root/batch_01.lst /src/tree/ /mnt/gv1/tree/

  `--remove-source-files` deletes each file only after rsync's own full-file checksum passes,
  so an interrupted run leaves a consistent partial state: rerun the same batch and it copies
  only what is missing. `--files-from` implies `-R`, so parent dirs are recreated.
- Wrap the loop in a script run under `setsid nohup` with a free-space guard that aborts the
  run (`df -m --output=avail <brick-mount>` below a floor) rather than filling a brick and
  corrupting the batch.
- Do not run a second migration in parallel on the same network/disk; they split bandwidth and
  break the headroom arithmetic.

## 4. Verify with the manifest, not with a story

    find /mnt/gv1/tree -type f -printf '%s\t%P\n' | sort > /root/dst.txt
    comm -23 /root/src-manifest-sorted.txt /root/dst.txt | wc -l    # missing
    comm -13 /root/src-manifest-sorted.txt /root/dst.txt | wc -l    # extra

Zero missing, zero extra, and equal byte totals = done. A per-file md5 pass is only possible
if an independent copy of the tree exists; if it does not, say that size+path parity plus
rsync's transfer checksums is the evidence — do not imply an md5 comparison happened.

**`rsync` exit status is not the gate; the manifest diff is.** A final `--delete` pass can exit
`rc=0` and still leave a handful of files behind (seen: three 71-byte `.../_layers/sha256/<digest>/link`
files of a registry tree). Classify every absence into exactly three buckets before reporting
data loss or success:

1. **excluded by design** — anything your own `--exclude` list matched (`.Trash-*`, the sibling
tree you are migrating). These must be filtered with the *same* pattern, and their count is
expected, not an error.
2. **rsync temp** — leading-dot partial name (`.<name>.<random>`), see above.
3. **real miss** — everything else. `ls -la` each one on **both** mounts: if it exists only in
the source, copy it with `rsync -a --relative <src>/.<path> <dst>/` and re-run the diff. Do not
re-run the whole final pass for three files, and do not wave them off as noise — an image layer
or config file missing from a registry tree is real breakage.
- Run `scripts/manifest-diff.sh <src> <dst> '<exclude-regex>'` instead of hand-rolling the
  `find | sort | comm` chain: it builds both manifests, splits absences into those buckets,
  prints byte totals and guards against an empty manifest.
- `missing=1 extra=0` is usually **not** lost data: an interrupted rsync leaves a partial temp
  (`.<name>.<random>`, roughly the size of the file) in the earlier manifest, and it never
  becomes a real file. Confirm by comparing byte totals — the difference must equal that temp's
  size exactly — and by checking the real path (no leading dot, no suffix) is present in the
  destination. Rewrite the manifest without the temp before calling the migration verified.
- Leftover empty directories on the source are expected; `find <src> -type d -empty -delete`
  after verification, and check that no process still writes there before deleting anything.

## 5. Cutover order (keeps downtime to one rsync delta)

1. Live pass of the rest of the old volume into the new one, services still running:
   `rsync -a --exclude '<new-tree>' <old-mount>/ <new-mount>/`.
2. Stop the consumers (`docker compose stop`, the swarm services that bind the path).
3. Final pass with `--delete` **and the exclude**, then the manifest diff. This is the only
   window with writes blocked; keep it to minutes.
4. Swap the volume in `/etc/fstab` on every client, stop the automount unit, `umount`, remount —
   **but confirm the client list with the user first.** Sweep the fleet for consumers
   (`grep <mount-path> /etc/fstab` + `findmnt -no SOURCE <mount-path>`) before the first host:
   hosts of another swarm that merely mount the volume are consumers too, and the user may not
   have agreed to touch them. Take `cp -a /etc/fstab /etc/fstab.pre-<vol>-$(date +%Y%m%d-%H%M%S)`
   per host — its presence is how a resumed run knows which hosts are already cut over — then
   `sed -i 's|:/<old>|:/<new>|' /etc/fstab`, `systemctl daemon-reload`, restart the automount unit
   and trigger it with `ls <mount-path>`. Revert a host = stop automount + mount unit, `umount -l`,
   restore the newest backup, `daemon-reload`, restart automount, confirm `findmnt` shows the old
   volume. If step 6 is blocked because one consumer stays behind, say what it costs (the old
   volume keeps its full size on every brick, and the tree exists twice and diverges) instead of
   proceeding to `volume delete`.
5. `docker service update --force` on each affected service — running containers keep the
   pre-umount namespace and would keep writing to the detached filesystem.
6. Start consumers, then verify through the application (a real request, not `docker ps`).

## 6. Cleanup that actually returns the space

    gluster volume stop <old> && gluster volume delete <old>
    gluster peer detach <arbiter-host>            # only after its brick is deleted
    rm -rf <old-brick-dir>                        # this is what frees the disk

Also: comment out the NFS/sshfs export that served the migrated tree, and repoint the
workstation to the gluster mount (sshfs on big trees freezes the desktop — see §8 of
SKILL.md). Then run `rebalance start` once at the end: leaving one brick at 80 % and the
other at 25 % limits future writes to the ranges of the fuller brick even though the volume
reports free space.

## 7. Tooling pitfalls that cost real time

- `echo pass | sudo -S tee /root/x.sh <<'EOF'` writes the **password** into the file: the pipe
  is `tee`'s stdin, the heredoc never reaches it, and the script fails with
  `akelarre: not found`. Add `</dev/null` to protect stdin and you get
  `tee: /root/x.sh: Permission denied` instead, because the heredoc is still not what `tee`
  reads. Both failures are the same mistake. Write the script locally, push it with
  `ssh host 'cat > /tmp/x.sh' < /tmp/x.sh` (a bare `scp` fails on minimal DietPi nodes with
  `bash: /usr/lib/sftp-server: No such file or directory`), then
  `echo pass | sudo -S install -m 755 /tmp/x.sh /root/x.sh` in a second call — or just run it in
  place with `echo pass | sudo -S bash /tmp/x.sh` when it does not need to live under `/root`.
- Never inline a compound script in `ssh host 'sudo -S sh -c "..."'`: the quote layers eat
  backslashes and the shell re-expands `$(...)` locally, so `awk -F'\t' '$2 !~ /^reev\//'`
  arrives mangled and `grep -v "^[0-9]*treev/"` arrives as a filter that matches nothing.
  Symptom is a *false pass*: the manifest comes out empty or unfiltered and the diff prints
  `faltan=0 sobran=0` (or a phantom 5.872 extras) with exit code 0. **Assert the verifier's own
  counts** — src and dst manifest line counts must match the file totals you measured earlier,
  differing only by the excluded set — before you believe a zero/zero result.
- Build the progress reader as a tiny script **on the host that owns the log**, then call it:
  `awk '{s+=$3} END {printf "%d %.0f", NR, s/1048576}' log` counts lines and MiB in one pass.
  With `--out-format='%t %l %n'` the fields are `date time size path`, so the size is **field 3**
  — summing `$2` silently returns 0 MB and looks like a dead transfer. Also `%l` is written only
  when a file **finishes**, so while a multi-hundred-MB file is in flight the byte sum stands
  still: sample twice ~90 s apart (or read `iostat`/`/proc/diskstats` write rate) before
  declaring the copy slow, and never compute an ETA from a single sample.
- Remote log timestamps come from the remote clock; a NAS left on UTC makes "last line is 12
  minutes old" look like a stall. Confirm with `date` on that host before diagnosing — and
  print the local clock beside the remote one in every progress line so a timezone/timesync
  offset does not get mistaken for a slow transfer.
- `du` on a FUSE mount and `du` on the brick disagree while data is in flight; trust the brick
  sizes for capacity and the client view only for reachability.
- Long transfers belong in `setsid nohup ... > /root/x.log 2>&1 < /dev/null &`; a foreground
  `sleep`+poll in an agent session dies with the session, not with the copy.
