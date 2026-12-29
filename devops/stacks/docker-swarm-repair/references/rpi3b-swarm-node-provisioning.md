# RPi3B Swarm Node Provisioning (DietPi)

Session: 2026-09-19 — provisioning rpi3b-3 (.103) after DietPi reinstall,
and migrating rpi3b-4 (.104) from SD-GlusterFS to NAS gv0 client.

## Node Specs

- Raspberry Pi 3B: ARM Cortex-A53 quad-core 1.2GHz, 1GB RAM, 100Mbps Ethernet
- SD card only (no USB SSD in this swarm)
- DietPi OS (Debian 13 trixie)
- **Architecture**: RPi3B has a 64-bit CPU. DietPi can install as armhf
  (32-bit, default) or aarch64 (with `arm_64bit=1` in config.txt).
  Check with `dpkg --print-architecture` on the node. This matters for
  Docker images: armhf needs arm32v7 images, aarch64 needs arm64 images.
  The Docker install commands below use `[arch=armhf]` — change to
  `[arch=arm64]` if the node runs aarch64.

## DietPi Boot Configuration

### /boot/dietpi.txt

```
AUTO_SETUP_NET_ETH0_ENABLED=1
AUTO_SETUP_NET_WIFI_ENABLED=0
AUTO_SETUP_NET_ETH0_STATIC=1
AUTO_SETUP_NET_ETH0_IP=192.168.0.103
AUTO_SETUP_NET_ETH0_MASK=255.255.255.0
AUTO_SETUP_NET_ETH0_GATEWAY=192.168.0.1
AUTO_SETUP_NET_ETH0_DNS=192.168.0.102
AUTO_SETUP_LOCALE=es_ES.UTF-8
AUTO_SETUP_KEYBOARD_LAYOUT=es
CPU_GOVERNOR=performance
```

**Pitfall**: CPU_GOVERNOR setting in dietpi.txt only applies after reboot.
To apply in hot: `echo performance | sudo tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor`

### /boot/config.txt (RPi3B overclock + disable wifi/bt)

```
gpu_mem=16
arm_freq=1350
gpu_freq=400
core_freq=425
sdram_freq=500
over_voltage=4
temp_limit=80
disable_wifi=1
disable_bt=1
audio_pwm_mode=off
max_usb_current=1
```

**Pitfall**: Always back up before rewriting: `cp /boot/config.txt /boot/config.txt.bak.$(date +%Y%m%d)`

### /boot/cmdline.txt (kernel tuning)

Must preserve the PARTUUID from the original file. Extract it first:
```bash
PARTUUID=$(grep -oP 'PARTUUID=\K[a-f0-9-]+' /boot/cmdline.txt.bak)
```

Add: `elevator=deadline noatime nodiratime logo.nologo quiet loglevel=1 fastboot`

**Pitfall**: Don't use `$(...)` expansion inside a heredoc with quoted
delimiter — the variable won't expand. Extract PARTUUID to a variable first,
then substitute directly, or use an unquoted heredoc.

## System Tuning

### /etc/sysctl.d/99-optimize.conf

```ini
vm.swappiness=1
vm.vfs_cache_pressure=50
vm.dirty_ratio=10
vm.dirty_background_ratio=5
vm.max_map_count=262144
vm.overcommit_memory=1
fs.file-max=2097152
fs.inotify.max_user_watches=524288
fs.inotify.max_user_instances=512
net.ipv6.conf.all.disable_ipv6=1
net.ipv6.conf.default.disable_ipv6=1
net.core.somaxconn=65535
net.core.netdev_max_backlog=5000
net.ipv4.tcp_congestion_control=bbr
net.ipv4.tcp_rmem=4096 87380 16777216
net.ipv4.tcp_wmem=4096 65536 16777216
```

**Pitfall**: On 1GB RAM RPi3B, swappiness=1 (not the usual 10-20) to minimize
SD card swap wear. zram handles swap in RAM with compression instead.

### /etc/security/limits.d/99-rpi.conf

```
*       soft    nofile  65536
*       hard    nofile  1048576
root    soft    nproc   32768
root    hard    nproc   65536
```

### zram swap (replaces SD swap)

```ini
# /etc/systemd/system/zram-swap.service
[Unit]
Description=Configure zram swap
After=local-fs.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/bash -c 'echo lz4 > /sys/block/zram0/comp_algorithm && echo $(awk "/MemTotal/{printf \"%d\", \\$2/2}" /proc/meminfo)K > /sys/block/zram0/disksize && mkswap /dev/zram0 && swapon -p 100 /dev/zram0'
ExecStop=/bin/bash -c 'swapoff /dev/zram0 && echo 1 > /sys/block/zram0/reset'

[Install]
WantedBy=multi-user.target
```

~477M zram swap on 1GB RAM, lz4 compression, priority 100 (preferred over
SD swap). Enable: `systemctl enable --now zram-swap.service`

**Pitfall**: If the service file is accidentally created as a directory
(e.g. by `mkdir -p` on the path), `rm -rf` the directory first, then create
the file with `cat >` or write_file.

### tmpfs mounts in /etc/fstab

DietPi already provides tmpfs for /tmp and /var/log. Add /var/tmp:
```
tmpfs /var/tmp tmpfs defaults,size=100M,noatime,nosuid,nodev 0 0
```

## Docker Installation (armhf)

```bash
# Add Docker's GPG key and repo (Debian trixie)
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=armhf signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/debian trixie stable" | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

**Pitfall**: RPi3B is armhf (32-bit), not arm64. Docker images must be
arm32v7-compatible. Many modern images only ship arm64 — check with
`docker manifest inspect <image>` before deploying.

### /etc/docker/daemon.json

```json
{
  "insecure-registries": ["192.168.0.101:5555"],
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "10m",
    "max-file": "3"
  },
  "storage-driver": "overlay2",
  "userland-proxy": false
}
```

**Pitfalls** (all encountered on armhf RPi3B swarm nodes):

- **`"storage-driver": "overlayfs"` is WRONG** — must be `"overlay2"`.
  `overlayfs` causes "driver not supported" on startup. A node may
  appear to work if Docker started before the bad config was written,
  but a fresh start will fail. Always verify daemon.json after writing
  it offline.

- **`"live-restore": true` is incompatible with Swarm mode** — Docker
  refuses to start. Do NOT include this key on any node that will join
  a Swarm.

- **`"default-ulimits"` with `"nproc"` fails on armhf** — causes
  "wrong rlimit value: RLIMIT_" error. Set nproc limits in
  `/etc/security/limits.d/99-rpi.conf` instead (see above), not in
  daemon.json. If ulimits are needed in daemon.json, use only
  `"nofile"`.

## Docker Swarm Join

```bash
# If node has leftover swarm state from previous installation:
docker swarm leave -f

# Join as manager (token from leader .101)
docker swarm join --token SWMTKN-1-xxx 192.168.0.101:2377
```

The manager join token joins the node as a manager automatically — no
need to run `docker node promote` afterwards. Only the worker token
requires promotion.

After joining, verify from any manager:
```bash
docker node ls   # should show all nodes, new node as Reachable
```

**Pitfall**: If the node was previously in a swarm (e.g. before DietPi
reinstall), `docker swarm join` fails with "already in swarm". Force leave
first: `docker swarm leave -f`.

**Pitfall**: After a node rejoins, it gets a new node ID. The old stale
entry may still appear in `docker node ls` as `Down`. Remove it from the
leader: `docker node rm -f <old-node-id>`.

**Pitfall**: If Docker fails to start repeatedly after config changes,
systemd enters rate-limit ("Start request repeated too quickly"). Run
`systemctl reset-failed docker` before `systemctl start docker`.

## Utility Packages

```bash
sudo apt install -y tmux htop ncdu iotop sysstat glusterfs-client
```

## Full Verification Checklist

```bash
# Network
ip addr show eth0 | grep 192.168.0.103
ping -c 1 192.168.0.1   # gateway

# Docker
docker version --format '{{.Server.Version}}'
docker info 2>/dev/null | grep -E "Swarm|Is Manager|Node Address"

# Swarm (from leader .101)
docker node ls   # should show .101 Leader, .103 Reachable, .104 Reachable

# GlusterFS
mount | grep swarm-gluster
df -h /mnt/swarm-gluster

# zram
swapon --show    # zram0 priority 100

# sysctl
sysctl vm.swappiness  # should be 1

# CPU governor
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor  # performance
```