# GlusterFS volume space audit (swarm on the Pi cluster)

Why: `df` on a gluster mount is misleading, and the number that decides whether
you are in trouble is a *brick* on a specific peer, often shared with unrelated
data.

## 1. Find the bricks

From the leader (`.105`, where the volume is mounted at
`/mnt/swarm-gluster/swarm-storage` via the `systemd-1` autofs unit):

```bash
gluster volume info gv0 | grep -A3 'Bricks'
```

Typical layout: `replicate 1 x (2+1)` with arbiter — two data bricks on the
Pi5 pair (`ssd-fast` on `.105`, `raid-ssd-pi-nas` on `.193`) and one arbiter brick
that holds **no payload**, only metadata. Size questions on the arbiter are
meaningless.

## 2. Real free space = tightest data brick

`statfs` is passed through from one brick, so the volume reports that brick's
numbers. Get all of them:

```bash
for h in 192.168.0.105 192.168.0.193; do
  echo "== $h =="; ssh arkantu@$h 'df -h /mnt/ssd-fast /mnt/raid-ssd-pi-nas 2>/dev/null'
done
```

Then ask what else lives on that disk. A brick whose peer also hosts a VM image
store or immich uploads can be the constraint while the volume's own payload is
far from full — or the reverse. `du -x -h --max-depth=1 <disk>/ | sort -h` on the
peer tells you who is really eating the space.

## 3. Payload truth

```bash
sudo -n du -sb /mnt/raid-ssd-pi-nas/reev                       # exact bytes
sudo -n du -x -h --max-depth=1 <vol>/.../data | sort -h | tail -25
```

`du -sb` (bytes) is the only figure worth comparing with `df -B1`; `du -h`
rounds GiB/GB and can make a 935 GB tree look like it fits a 938 GB volume.

Group by dataset family when the tree is sharded by assembly/version, to expose
the real pruning candidates:

```bash
for p in grch37 grch38; do
  s=$(sudo -n du -sb <dir>/*${p}* 2>/dev/null | awk '{s+=$1} END{print s}'); echo "$p $s"
done
```

## 4. Practical rules

- Free space by deleting **inside the mounted volume**, never on a brick — the
  replicas resynchronise from the delete, whereas a per-brick delete leaves the
  brick out of sync.
- Mounting that volume on the desktop is `sshfs` over 1 Gbps: ~110 MB/s ceiling
  and a double FUSE hop. Fine for moving files, wrong for hot random-access
  workloads that could read directly on the peer.
- Record the payload size of each relocated dataset (`du -sb`) before and after
  the move; the source peer's `df` should drop by exactly that amount, and that
  is also the sanity check that the copy is complete.
