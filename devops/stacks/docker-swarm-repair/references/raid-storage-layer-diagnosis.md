# RAID Storage Layer Diagnosis — Docker Won't Start

Session: 2026-08-25. rpi5 (raspberrypi5-2-manager, 192.168.0.105) swarm
node down, Portainer can't sync. Root cause was in the RAID/storage layer,
not in Docker or Swarm itself.

## Symptom

User reports: "mi swarm de rpi5 está down, no consigue sincronizarse con
Portainer."

The swarm manager (rpi3b-1, 192.168.0.101) shows 4 nodes, all rpi3b
nodes — rpi5 is NOT in the node list. rpi5 itself has only port 22 open
(SSH), no Docker ports (2375/2376), no Portainer agent (9001).

## Diagnostic path

### Step 1: SSH to rpi5 — Docker is inactive

```bash
ssh arkantu@192.168.0.105 "systemctl is-active docker"
# Result: inactive
```

journalctl shows Docker failing in a loop every ~5s:
```
Dependency failed for docker.service
docker.service: Job docker.service/start failed with result 'dependency'
```

### Step 2: containerd is crash-looping

```bash
systemctl status containerd.service
# Active: activating (auto-restart) (Result: exit-code)
# Process: NNNN ExecStart=/usr/bin/containerd (code=exited, status=1/FAILURE)
```

journalctl reveals the misleading error:
```
containerd: mkdir /var/lib/containerd: file exists
```

This is NOT a permissions issue. `/var/lib/containerd` is a symlink to
`/mnt/raid-ssd-pi-manager/containerd`, and the RAID mount is not mounted.
The symlink exists (so mkdir sees "file exists") but its target doesn't
(broken symlink). containerd cannot create its state directory.

### Step 3: RAID arrays are inactive

```bash
cat /proc/mdstat
# md126 : inactive sdc[0](S)
# md127 : inactive sdd[1](S)
# md0   : inactive sda[0](S)
# All disks in Spare state, arrays not assembled
```

```bash
mount | grep raid
# Nothing — no RAID mounts active
```

### Step 4: mdadm.conf is malformed

```bash
cat -A /etc/mdadm/mdadm.conf
```
```
ARRAY /dev/md/raspberrypi5-1:0 level=raid0 num-devices=2 metadata=1.2 name=raspberrypi5-1:0 UUID=0996c717...$
   devices=/dev/sda,/dev/sdd$
   devices=/dev/sdb,/dev/sdc$
```

Two `devices=` lines on a single ARRAY entry. This causes mdadm to emit
"only specify devices once" on EVERY operation — assemble, examine,
stop, everything. The second `devices=` line must be a separate ARRAY
entry.

### Step 5: Disks have mismatched array UUIDs

```
sda  SSD P3-1TB  serial 0029623046838  Array UUID 0996c717  Name raspberrypi5-1:0     role 0
sdd  SSD P3-1TB  serial 0029623046793  Array UUID 28f8ccc9  Name raspberrypi5-2:0     role 1
sdc  HDD ST1000  serial Z1D6X1AM       Array UUID 00e31b20  Name raspberrypi5-2-manager:1  role 0
sdb  HDD ST1000  serial Z4Y46KY7       (not RAID member — ext4 standalone, /mnt/hdd-pi-manager)
```

Each disk belongs to a DIFFERENT array with a unique UUID. A RAID0 array
needs 2 disks with the SAME array UUID. None of the 3 arrays can assemble
because each is missing its partner disk.

The disks came from different machines (raspberrypi5-1, raspberrypi5-2,
raspberrypi5-2-manager) and were likely swapped or mixed up during
physical reconnection.

### Step 6: fstab expects 2 RAID arrays

```
UUID=4eefe271...  /mnt/raid-ssd-pi-manager  ext4  defaults,nofail,x-systemd.device-timeout=5  0 2
UUID=974c4058...  /mnt/raid-hdd-pi-manager  ext4  defaults,nofail,x-systemd.device-timeout=10 0 2
```

Plus symlinks:
```
/var/lib/containerd -> /mnt/raid-ssd-pi-manager/containerd
/var/lib/docker      -> /mnt/raid-ssd-pi-manager/docker
```

And GlusterFS mount (also not mounted):
```
localhost:/gv0  /mnt/swarm-gluster  glusterfs  defaults,_netdev,backupvolfile-server=raspberrypi5-1-nas  0 0
```

## Root cause summary

1. rpi5 rebooted (uptime 8 min at time of diagnosis).
2. mdadm.conf is malformed (two `devices=` lines on one ARRAY entry),
   preventing automatic array assembly at boot.
3. The 3 RAID-member disks each belong to different arrays (mismatched
   UUIDs from different machines), so even with a correct mdadm.conf
   they couldn't assemble without their partners.
4. RAID mounts not mounted → symlinks to /var/lib/containerd and
   /var/lib/docker are broken.
5. containerd can't create its state dir → crash-loops with misleading
   "mkdir: file exists".
6. Docker depends on containerd → Docker won't start.
7. Swarm node can't contact manager → Portainer can't sync.

## Resolution approach

User indicated the disks may have been physically swapped. The least
destructive fix is to physically reorder the SATA cables so the correct
SSD pair and HDD pair are on the right ports, then fix mdadm.conf.

If the array UUIDs are truly from different machines and no data needs
preserving, the alternative is:
1. `mdadm --zero-superblock` on all disks to clear old metadata.
2. Create new RAID0 arrays: `mdadm --create /dev/md/ssd --level=0
   --raid-devices=2 /dev/sda /dev/sdd` and similarly for HDDs.
3. Format with ext4, update fstab UUIDs, update mdadm.conf.
4. Recreate the /var/lib/containerd and /var/lib/docker symlinks.

**Always confirm with the user before destroying data.** The user
preferred physically reordering disks over zeroing superblocks.

## Key commands for disk identification

```bash
# Model, serial, rotation (SSD=0, HDD=1)
lsblk -d -o NAME,SIZE,ROTA,MODEL,SERIAL,TRAN

# RAID metadata on each disk
for d in /dev/sd?; do
  echo "=== $d ==="
  sudo mdadm --examine "$d" 2>&1 | grep -E 'Array UUID|Name|Device Role|Raid Level|Array State'
done

# Current mount state
mount | grep -E 'raid|md|swarm'

# mdadm.conf raw view (shows hidden characters)
cat -A /etc/mdadm/mdadm.conf
```