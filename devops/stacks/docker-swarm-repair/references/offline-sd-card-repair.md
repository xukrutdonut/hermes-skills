# Offline SD Card Repair for DietPi RPi Nodes

Session: 2026-09-20 — rpi3b-2 (.102) SD card repaired on a working machine
after the node would not boot due to fstab hang from stale GlusterFS entries.

## When to Use

A DietPi RPi node fails to boot (or hangs at boot) because:
- `/etc/fstab` contains stale GlusterFS mounts (e.g. `rpi3b-volume`) or
  NFS swap entries that reference unreachable bricks/hosts
- The network config is wrong (IP conflict, dhcp+static混合)
- `dietpi.txt` is empty or misconfigured
- Kernel/boot tuning is missing

Instead of booting the node and fixing remotely (which is impossible if
it won't boot), remove the SD card, connect it to a working Linux machine
via a USB SD reader, and repair all config files offline.

## Detecting and Mounting the SD Card

```bash
# Insert SD card via USB reader, then detect:
lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT /dev/sdb

# Typical DietPi SD layout:
#   sdb1  FAT32  (boot partition, ~300MB, LABEL boot)
#   sdb2  ext4   (rootfs, rest of card)

# Mount both partitions:
sudo mkdir -p /mnt/sdb2
sudo mount /dev/sdb2 /mnt/sdb2
# Boot partition often auto-mounts under /run/media/<user>/<UUID>
# If not:
sudo mkdir -p /mnt/sdb1
sudo mount /dev/sdb1 /mnt/sdb1
```

**Pitfall**: The boot partition may auto-mount under
`/run/media/arkantu/9132-BE83` (or similar UUID-based path). Check
`lsblk` first — don't force-mount if already mounted.

## Files to Repair (All on the Mounted SD)

### 1. /etc/fstab (at /mnt/sdb2/etc/fstab)

Remove ALL stale entries: old GlusterFS volumes, NFS swap, swap files.
Add tmpfs mounts and the new NAS gv0 GlusterFS client mount.

```bash
# Read current fstab to identify stale entries
cat /mnt/sdb2/etc/fstab
```

Rewrite with: rootfs only + tmpfs (/tmp 1G, /var/log 50M, /var/tmp 100M)
+ gv0 NAS mount. See `rpi3b-swarm-node-provisioning.md` for the exact
fstab content and `glusterfs-client-mount-nas.md` for the gv0 entry.

### 2. /etc/network/interfaces (at /mnt/sdb2/etc/network/interfaces)

Fix IP conflicts. A common failure: `iface eth0 inet dhcp` followed by
`address 192.168.0.100` — this is a dhcp+static conflict with the wrong
IP.

Write a clean static config:
```
auto eth0
iface eth0 inet static
    address 192.168.0.102
    netmask 255.255.255.0
    gateway 192.168.0.1
    dns-nameservers 192.168.0.1 9.9.9.9
```

Disable WiFi: `iface wlan0 inet manual` (or omit entirely).

### 3. /etc/hosts (at /mnt/sdb2/etc/hosts)

Add gv0 cluster hostnames + rpi3b swarm hostnames. Critical for
GlusterFS client to resolve brick hostnames. See
`glusterfs-client-mount-nas.md` for the hostname list.

### 4. /boot/dietpi.txt (on boot partition)

Write static IP, CPU governor=performance, WiFi country ES, WiFi
disabled. See `rpi3b-swarm-node-provisioning.md` for exact content.

### 5. /boot/config.txt (on boot partition)

Overclock + disable WiFi/BT. See `rpi3b-swarm-node-provisioning.md`.

### 6. /boot/cmdline.txt (on boot partition)

Preserve PARTUUID from original! Extract first:
```bash
PARTUUID=$(grep -oP 'PARTUUID=\K[a-f0-9-]+' /mnt/sdb1/cmdline.txt)
```

Write: `root=PARTUUID=<preserved> rootfstype=ext4 elevator=deadline
rootwait fsck.repair=yes net.ifnames=0 logo.nologo quiet loglevel=1
console=tty1 noatime nodiratime`

**Do NOT include `fastboot`** — it suppresses the boot-time fsck, so a
dirty-shutdown orphan inode list is never replayed and the rootfs stays
mounted `ro` at every boot (dockerd then fails to start with "read-only
file system"). Keep `fsck.repair=yes` so the orphans get cleaned on boot.


### 7. /etc/sysctl.d/99-optimize.conf (at /mnt/sdb2/etc/sysctl.d/)

See `rpi3b-swarm-node-provisioning.md` for exact content.

### 8. /etc/security/limits.d/99-rpi.conf (at /mnt/sdb2/etc/security/limits.d/)

See `rpi3b-swarm-node-provisioning.md` for exact content.

### 9. Docker daemon.json (at /mnt/sdb2/etc/docker/daemon.json)

If Docker is already installed on the SD (dockerd binary present),
write the daemon.json. See `rpi3b-swarm-node-provisioning.md`.

### 10. Glusterd cleanup (offline)

Remove stale volume config so glusterd doesn't try to reconnect to
dead bricks on next boot:
```bash
sudo rm -rf /mnt/sdb2/var/lib/glusterd/vols/rpi3b-volume
sudo rm -rf /mnt/sdb2/var/lib/glusterd/peers/*
```

### 11. zram swap service (at /mnt/sdb2/etc/systemd/system/zram-swap.service)

Write the zram-swap.service file. It won't run until the node boots,
but having it pre-written saves a step. See
`rpi3b-swarm-node-provisioning.md` for the unit file.

### 12. Create mount point + remove old dirs

```bash
sudo mkdir -p /mnt/sdb2/mnt/swarm-gluster
sudo rm -rf /mnt/sdb2/mnt/rpi3b-gluster
# Remove old swap file if present:
sudo rm -f /mnt/sdb2/var/swap
```

## Writing Files: The sudo -S tee Pitfall

**Pitfall**: `echo password | sudo -S tee /mnt/sdb2/etc/fstab` does NOT
work. `tee` reads its stdin from the pipe, but `sudo -S` consumes stdin
for the password. The file content never reaches `tee`.

**Fix**: Use write_file to write content to /tmp, then `sudo cp`:
```bash
# In the agent, use write_file(path='/tmp/interfaces-rpi3b-2', content='...')
# Then:
sudo cp /tmp/interfaces-rpi3b-2 /mnt/sdb2/etc/network/interfaces
```

This is the reliable pattern for all config files that need root
permissions on the mounted SD.

## Sync and Unmount

After all files are written:
```bash
sync
sudo umount /mnt/sdb2
sudo umount /mnt/sdb1   # or /run/media/arkantu/9132-BE83
```

Verify with `lsblk /dev/sdb` — no mountpoints should remain.

## Post-Boot Verification

After reinserting the SD into the RPi and booting:

```bash
# SSH in and verify:
sshpass -p <pass> ssh arkantu@192.168.0.102 "
  ip addr show eth0 | grep 192.168.0.102
  mount | grep swarm-gluster
  swapon --show
  sysctl vm.swappiness
  cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
  docker info 2>/dev/null | grep -E 'Swarm|Is Manager'
"
```

Then join the swarm as manager:
```bash
# On .102:
docker swarm join --token SWMTKN-1-xxx 192.168.0.101:2377
# The manager token joins as manager directly — no promote needed.
# On .101 (leader):
docker node rm -f <old-stale-node-id>  # if old entry exists
```

## Pitfalls

- **Boot partition auto-mount path**: The FAT boot partition may mount
  under `/run/media/<user>/<UUID>` not `/mnt/sdb1`. Check `lsblk` before
  mounting.
- **PARTUUID must be preserved**: The cmdline.txt PARTUUID is specific
  to the SD card's partition table. Do NOT copy it from another node.
  Extract from the original cmdline.txt on the SD.
- **Docker may already be installed**: Check for `/mnt/sdb2/usr/bin/dockerd`
  and `/mnt/sdb2/usr/bin/docker`. If present, Docker survived the reinstall
  and only needs daemon.json + swarm join, not a fresh install.
- **Old swap file**: DietPi creates `/var/swap` (1.1GB). Remove it from
  the SD if zram swap is the replacement.
- **fstab is the #1 boot hang cause**: A stale GlusterFS entry without
  `nofail` will block boot indefinitely. This is always the first thing
  to check when a node won't boot.
- **Network dhcp+static conflict**: DietPi's network/interfaces may
  have `iface eth0 inet dhcp` with static address lines below it — this
  is not a valid config and causes the interface to get DHCP with the
  wrong IP or fail entirely. Rewrite as pure static.