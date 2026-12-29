# GlusterFS Offline Brick — 0-Byte File Recovery

## Scenario

JDownloader container was removed but its config/volumes remained on
rpi5 (192.168.0.105, raspberrypi5-2-manager). The docker-compose.yml
mapped `/output` to `/mnt/synologyNAS/...` (a dead NAS). However, the
actual downloads were stored in a GlusterFS volume (`gv0`) at
`swarm-storage/jdownloader/output/`.

## Problem

When reading through the GlusterFS mount (`/mnt/swarm-gluster/...`),
all 7 PDF files appeared as **0 bytes**. The Gluster volume `gv0` is a
replicate volume with 3 bricks:

- Brick1: raspberrypi5-2-manager (local) — **OFFLINE** (N/A in status)
- Brick2: raspberrypi5-1-nas — **ONLINE**
- Brick3: raspberrypi5-4-hailo (arbiter) — ONLINE

The local brick was down, so GlusterFS served the files with correct
metadata (names, timestamps) but no data — 0 bytes.

## Diagnosis

```bash
# Check which bricks are online
sudo gluster volume status gv0
# Look for "N/A" in the Online column = brick is down

# Verify files through the mount (will show 0 bytes if brick is down)
find /mnt/swarm-gluster/swarm-storage/jdownloader/output -type f -exec ls -lh {} \;

# Check the brick directly on the node that is ONLINE
ssh raspberrypi5-1-nas 'find /mnt/raid-ssd-pi-nas/gluster_bricks/gv0/brick/swarm-storage/jdownloader/output -type f -exec ls -lh {} \;'
# Files here have their REAL sizes (6.7M, 33M, 93M, etc.)
```

## Recovery Procedure

1. Identify which brick is online via `gluster volume status`.
2. SSH to the node with the online brick.
3. Read/copy files directly from the brick path (not through the
   GlusterFS mount).
4. Copy to the target destination:

```bash
# rsync from the online brick directly (through the manager as jump host)
ssh arkantu@192.168.0.105 \
  "rsync -av 'raspberrypi5-1-nas:/mnt/raid-ssd-pi-nas/gluster_bricks/gv0/brick/swarm-storage/jdownloader/output/' /tmp/jdownloader_pdfs/"

# Then scp from .105 to local
scp "arkantu@192.168.0.105:/tmp/jdownloader_pdfs/*.pdf" /home/arkantu/Documentos/
```

## Key Lessons

- **0-byte files through GlusterFS mount ≠ data loss.** When a replicate
  brick is offline, Gluster may serve file metadata without data. Always
  check `gluster volume status` before concluding files are empty.
- **Read bricks directly** for recovery. The brick path bypasses the
  GlusterFS FUSE mount and reads from the raw filesystem.
- **Dead NAS references in docker-compose**: the compose file may map
  volumes to paths on hardware that no longer exists. Check the actual
  GlusterFS/swarm-storage paths for the real data location.
- **Docker container gone but data remains**: even after `docker rm`,
  bind-mount data persists on the host filesystem. Check
  `docker-compose.yml` in the config directory for volume mappings.

## Homelab GlusterFS Layout (gv0)

- Volume type: Replicate `1 x (2 + 1) = 3` (two data bricks + one arbiter)
- Brick1: raspberrypi5-2-manager (.105) : `/mnt/ssd-fast/gluster_bricks/gv0/brick`
- Brick2: raspberrypi5-1-nas (.193)     : `/mnt/raid-ssd-pi-nas/gluster_bricks/gv0/brick`
- Brick3: raspberrypi5-4-hailo (.80)    : `/mnt/docker-ssd/gluster_bricks/gv0/brick` (arbiter)
- Client mount on .105: `/mnt/swarm-gluster` -> `localhost:/gv0` (fuse.glusterfs,
  autofs). Khazad-dum reaches the same tree over sshfs as `/mnt/swarm-storage`.

Verify the paths instead of trusting this list — `sudo gluster volume status gv0`
and `sudo gluster volume info` print the bricks the running volume actually uses.

## The volume mount is not the brick, and `df` on it lies

`/mnt/swarm-gluster` is the **client** mount of the volume; the brick is a plain
directory on one node's disk. Same tree through both paths, completely different
meaning: writes through the mount get replicated, writes **into a brick** bypass
Gluster and desynchronise the replicas — read bricks directly for recovery, never
write to one.

`df -h /mnt/swarm-gluster` is **whatever the brick it resolves to reports**, and
that number is unrelated to the volume: it can come out as the sum of two bricks
(938 G + 938 G ≈ 1,9 T) or as a single brick's ext4 stats — measured again as
`1,9 T / 1,7 T used / 96 %`, which was exactly the .193 array's `df` including
871 G of *non-gluster* data (`/mnt/raid-ssd-pi-nas/reev`) living on the same
disks. Both readings are fiction for capacity planning. Never take space from
the mount; ask each brick:

```bash
gluster volume status <vol> detail | grep -E 'Brick +:|Disk Space Free|Total Disk Space'
```

The real ceiling is the **smallest data brick**, because every block lives on
both members of the replica set, and a pending heal has to write the whole
divergence into the receiving brick.

## Health check order (and the command that hangs)

1. `gluster peer status` — every peer must say `Peer in Cluster (Connected)`.
2. `gluster volume info <vol>` — read the real `Type:`; a volume everyone calls
   "distributed" is frequently still `Replicate 1 x (2 + 1) = 3`.
3. `gluster volume status <vol> detail` — Online Y/N plus per-brick free space.
4. `du -sh <brick>` on each data node — the two members of a replica set must be
   the same size. `Number of entries: 0` for one brick does not mean "healed":
   it means that brick has nothing to *push*; the pending list hangs off the
   brick that has to send.
5. Proof through a client mount: 16 MB from `/dev/urandom` → `sync` → `md5sum`
   → read back → `md5sum` again → compare. Identical hashes prove the volume
   serves data and quorum is satisfied. Status output alone does not.

**`gluster volume heal <vol> info summary` hangs** — killed at 280 s twice with
empty output on a volume whose heal was visibly running. Use `heal info` (no
`summary`): it took ~5 min and returned ~450 KB for ~10k entries, so redirect it
to a file and grep the `Brick`/`Number of entries` headers. For progress, measure
the receiving brick instead — `du -sm <brick>` twice, 60 s apart; Pi-class
hardware heals at tens of MB/s (60 MB/s measured), which is what turns a
600 GB divergence into an ETA. Cross-check
`grep -c 'Completed data selfheal' /var/log/glusterfs/glustershd.log`.

A volume serving through one brick with hundreds of heal-pending entries is
**degraded, not healthy** — the mount answering is not the check. Losing the
second data brick in that state is how you get a split-brain, and rebuilding an
array out from under a brick that still has pending heals destroys the only copy
of those entries. Heal first, then touch disks.

## Peers are stored by hostname: re-addressing a node does not break the volume

An arbiter brick whose node came back on a different IP (`raspberrypi5-4-hailo`
is **192.168.0.80**; .221 was its old lease) reconnects on its own, because peer
state stores the `Hostname:` and resolves it at use time. Before editing any
config, verify with `getent hosts <node>` on every node, and grep the old
address before calling it unused (`/etc/hosts`, `/etc/fstab`, `/etc/glusterfs`,
compose files). A dead address answering ARP as `(incompleto)` is gone, not
flapping.

## Do not call a RAID0 brick "ready" on SMART PASSED

`smartctl -H` says PASSED on disks that are actively dying. Per member, read the
raw attributes:

```bash
for d in sda sdb; do echo "-- $d"; smartctl -A /dev/$d | grep -E '^  5|^187|^197|^198|^199|^194'; done
```

`5 Reallocated_Sector_Ct` / `187 Reported_Uncorrect` / `199 UDMA_CRC_Error_Count`
in the tens of thousands on one member and zero on its twin = the disk is dying on
the cable/HAT, and in RAID0 that is the whole array. Report the serial and say
plainly that the array is not safe to put data on; do not convert a replica
volume to `distribute` (dropping the only copy) while any brick is unhealed, any
receiving brick lacks space for the divergence, or a member fails this check.

## Removing sshfs mounts into a brick node (workstation hard-freeze)

A desktop mounting that array over sshfs goes into D-state when the Pi saturates
its own disk, and the session hard-freezes. All three parts are needed:

```bash
sudo cp -a /etc/fstab /etc/fstab.bak-$(date +%Y%m%d)
sudo perl -i -pe 's{^(arkantu@192\.168\.0\.193:.*fuse\.sshfs.*)$}{# DESACTIVADO: $1}' /etc/fstab
systemctl list-units --all --type=automount | grep mnt   # real escaped names
systemctl stop    mnt-pi\x2dnas-raid\x2dhdd.automount
systemctl disable mnt-pi\x2dnas-raid\x2dhdd.automount
systemctl daemon-reload
```

- `umount` alone leaves the `x-systemd.automount` trigger armed and the mount
  returns; the unit names are escaped (`\x2d` for `-`). `umount` on a mount stuck
  in D-state fails — `umount -l` releases it.
- GNU sed BRE alternation `(a|b)` dies with "unmatched ("; use `perl -i -pe`
  with `s{}{}` delimiters when the pattern contains paths.
- Verify at the end: `mount | grep -E 'sshfs|pi-nas'` empty **and** no automount
  unit left. Re-runnable probe: `scripts/gv-healthcheck.sh <vol> <node>…`.