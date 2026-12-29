# GlusterFS Client-Only Mount from NAS

Session: 2026-09-19 — rpi3b swarm (.101/.102/.103/.104) migrating from SD-based
GlusterFS bricks to NAS-hosted gv0 as clients only.

## Why SD-Based GlusterFS Bricks Don't Work on RPi3B

The rpi3b swarm originally had a 4-node GlusterFS replicate volume
(`rpi3b-volume`) with bricks on each node's SD card. This is not viable:

- **SD card random 4K I/O: ~1-5 MB/s** — GlusterFS needs responsive brick I/O;
  replicate mode doubles every write across N bricks, so a 1 MB/s SD becomes
  ~0.25 MB/s effective throughput for a 4-way replicate.
- **RPi3B Ethernet is 100 Mbps (not gigabit)** — the network is the bottleneck
  before GlusterFS even touches the brick. Real-world ~10 MB/s max.
- **USB bus shared with SD card** — on RPi3B, the SD card reader and USB
  share the same bus, so USB traffic throttles SD I/O and vice versa.
- **1 GB RAM** — GlusterFS page cache is minimal; every read goes to brick.
- **SD endurance** — replicate mode writes to every brick on every change.
  SD cards wear out quickly under sustained write amplification.

**Decision**: no GlusterFS bricks on SD cards. Mount the NAS gv0 volume as
clients only — no peer, no brick, no SD wear.

## NAS gv0 Architecture

The NAS (.193) hosts a GlusterFS volume `gv0` (938G total, 885G free) with
real storage (HDD LVM 7.3T + SSD md0 1.9T). The gv0 cluster peers are:
- `raspberrypi5-1-nas` (192.168.0.193) — NAS, brick server
- `raspberrypi5-2-manager` (192.168.0.105) — rpi5 swarm manager, brick
- `raspberrypi5-4-hailo` (192.168.0.80) — rpi5-hailo, brick

RPi3B nodes mount as **clients only** — they are NOT peers in the gv0 cluster.

## The /etc/hosts Hostname Resolution Pitfall (Critical)

**Symptom**: `mount -t glusterfs 192.168.0.193:/gv0 /mnt/swarm-gluster` fails
with `no subvolumes up` or `Connection failed`. Log shows:
```
glusterfs: ... No subvolumes up
```

**But all ports are reachable by IP**:
- Port 24007 (glusterd): OPEN on .193, .105, .80
- Brick ports (dynamic, e.g. 51590, 51899, 49225): OPEN from the client

**Root cause**: The GlusterFS client connects to glusterd on port 24007 and
receives the volume specification, which lists bricks by **hostname**
(`raspberrypi5-1-nas:/data`, `raspberrypi5-2-manager:/data`, etc.), not by
IP. The client then tries to connect to those hostnames. If the client node
cannot resolve them (no DNS entry, no /etc/hosts entry), the connection
fails — even though the IP was reachable in the initial glusterd query.

**Fix**: Add all gv0 cluster hostnames to `/etc/hosts` on the client node:

```bash
sudo cat >> /etc/hosts << 'EOF'

# === GlusterFS gv0 cluster (NAS) ===
192.168.0.193 raspberrypi5-1-nas
192.168.0.105 raspberrypi5-2-manager
192.168.0.80  raspberrypi5-4-hailo
EOF
```

Verify resolution before mounting:
```bash
ping -c 1 -W 2 raspberrypi5-1-nas  # must resolve to 192.168.0.193
```

After adding hosts, the mount succeeds:
```bash
sudo mount -t glusterfs raspberrypi5-1-nas:/gv0 /mnt/swarm-gluster
```

**Key insight**: Always use the hostname in the mount command (matching what
glusterd reports), not a bare IP. The IP works for glusterd but the client
follows the hostnames in the volume spec for brick connections.

## Persistent fstab Entry

```fstab
raspberrypi5-1-nas:/gv0 /mnt/swarm-gluster glusterfs defaults,_netdev,nofail,x-systemd.automount,backupvolfile-server=raspberrypi5-2-manager 0 0
```

Key options:
- `_netdev` — mount after network is up
- `nofail` — don't block boot if NAS is down
- `x-systemd.automount` — mount on first access, not at boot (avoids boot
  delays if NAS is slow to respond)
- `backupvolfile-server` — fallback to .105 if .193 is unreachable

## Verification

```bash
mount | grep swarm-gluster          # should show the mount
df -h /mnt/swarm-gluster            # should show 938G / 885G free
echo test > /mnt/swarm-gluster/.write-test && rm /mnt/swarm-gluster/.write-test
```

## Stale GlusterFS Mount Freezes SSH (Critical Pitfall)

When an SD-based GlusterFS brick is disconnected (brick node down or SD
corrupted), any process that accesses the mount point hangs in D state
(uninterruptible sleep). This includes:

- `ls /mnt/rpi3b-gluster/`
- `du -sh /mnt/rpi3b-gluster/`
- `mount | grep gluster` (if the mount is stale, even this can hang)
- SSH sessions that have the mount in their path

**On .101 (rpi3b-1)**, the old rpi3b-volume GlusterFS mount with disconnected
bricks caused the entire SSH session to hang — even `hostname && echo OK`
timed out. The node was effectively frozen by the stale GlusterFS mount.

**Fix**: Physical reboot of the affected node, then immediately:
1. Comment out or remove the old GlusterFS fstab entry
2. `umount -l /mnt/rpi3b-gluster` (lazy unmount if still stuck)
3. Migrate to the NAS gv0 client mount as described above

**Prevention**: Never use `_netdev` without `nofail` on GlusterFS mounts
where brick nodes may go offline. The `nofail` option prevents boot from
blocking on a stale mount.