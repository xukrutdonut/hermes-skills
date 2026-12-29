# Device Access in Swarm Mode (Critical Limitation)

Docker Swarm (`docker stack deploy` / `docker service create`) **cannot** pass
hardware devices to containers. This is not a missing compose feature — it is a
fundamental cgroup restriction:

- `privileged: true` is **silently ignored** by Swarm (no error, no effect).
- `devices:` directive is **not supported** in Swarm compose.
- `cap_add: ALL` grants all Linux capabilities (CapEff = 0x1ffffffffff) but
  the **cgroup device controller** still blocks `os.open()` on char devices
  with `EPERM` ("Operation not permitted"), regardless of file permissions
  (even `crw-rw-rw-` world-writable devices are blocked).
- Bind-mounting `/dev` or `/dev/ttyUSB0` makes the device node **visible**
  inside the container (`ls -la` shows it) but `open()` still fails with EPERM.
- `docker service update --device-add` does **not exist** (only `--mount-add`).

### Workaround: docker compose standalone on the node

When a container needs direct hardware access (USB serial, GPIO, I2C, etc.),
use `docker compose` (standalone, not Swarm) directly on the node where the
device is physically connected:

```yaml
# docker-compose.standalone.yml — NOT deployed via swarm
services:
  my-daemon:
    image: 192.168.0.101:5555/my-daemon:latest
    restart: unless-stopped
    privileged: true
    volumes:
      - /dev:/dev          # live view of host devices (see note below)
    command:
      - "--port"
      - "/dev/my-device"   # udev symlink, NOT /dev/ttyUSB0
```

```bash
# On the device node directly (not via swarm manager):
docker compose -f docker-compose.standalone.yml up -d
```

Standalone `docker compose` honors `privileged: true` — the cgroup device
allow-list is configured correctly. Trade-off: no Swarm features (replicas,
failover, overlay networks). For hardware-attached daemons this is acceptable
— the device is on one node, so failover is meaningless anyway.

### `volumes: /dev:/dev` vs `devices:` (important)

Use `volumes: /dev:/dev` with `privileged: true` instead of `devices:` when:
- The USB device may be physically unplugged/replugged (hot-plug scenario)
- The device node name may change (ttyUSB0 → ttyUSB1 on replug)

The `devices:` directive creates a **static bind** to a specific device node at
container creation time. If the device disappears (unplugged) and reappears as
a different node (e.g. `/dev/ttyUSB1` instead of `/dev/ttyUSB0`), the container
cannot see the new device — `open()` fails with `ENOENT` ("No such file or
directory") even though the device exists on the host.

Mounting all of `/dev` as a volume gives the container a **live view** of host
devices: replugged devices appear automatically inside the container without
restarting it.

### Use udev symlinks, not /dev/ttyUSBN

USB-serial adapters get numbered `/dev/ttyUSB0`, `/dev/ttyUSB1`, etc. based on
plug order. On replug, the number may change. Always configure a udev symlink
(see below) and have the daemon use `/dev/my-device` instead of `/dev/ttyUSBN`.

### Network connectivity without overlay

Standalone containers cannot reach Swarm services by alias (e.g.
`homeassistant`). Use the host IP directly: `http://192.168.0.193:8123`
instead of `http://homeassistant:8123`.

### udev rules for stable device names

Create a udev rule on the device node so the serial adapter always gets a
stable symlink regardless of USB plug order:

```bash
# Get the serial number:
udevadm info -a /dev/ttyUSB0 | grep -m1 'ATTRS{serial}'

# Create the rule — note: SUBSYSTEM is "tty", NOT "usb-serial":
echo 'SUBSYSTEM=="tty", ATTRS{serial}=="<SERIAL>", SYMLINK+="my-device", MODE="0666"' \
  | sudo tee /etc/udev/rules.d/99-my-device.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
# Verify: ls -la /dev/my-device
```

**Pitfall**: `udevadm test` may report the correct SUBSYSTEM as `tty`, not
`usb-serial`. If a `usb-serial` rule doesn't create the symlink, switch to
`SUBSYSTEM=="tty"`.

### Building ARM64 images for an HTTP (insecure) registry

When the private registry uses plain HTTP (e.g. `192.168.0.101:5555`), a
standard `docker buildx build --push` fails because BuildKit tries HTTPS by
default. The fix is to create a dedicated buildx builder with a
`buildkitd.toml` that declares the registry as HTTP+insecure:

```bash
# Create buildkitd config
cat > /tmp/buildkitd.toml <<'EOF'
[registry."192.168.0.101:5555"]
  http = true
  insecure = true
EOF

# Create the builder
docker buildx create --name insecure-armbuilder \
  --driver docker-container \
  --config /tmp/buildkitd.toml \
  --platform linux/arm64

# Build + push
docker buildx build --builder insecure-armbuilder \
  --platform linux/arm64 \
  -t 192.168.0.101:5555/my-image:latest \
  --push .
```

**Prerequisite**: QEMU binfmt must be registered for cross-platform builds
(`docker run --privileged --rm tonistiigi/binfmt --install all`).

**Pitfall — OCI manifest vs old Docker distribution registry (Docker 29.x)**:
Docker 29.x BuildKit generates OCI image manifests by default. The Docker
distribution registry on older Pi nodes may reject OCI manifests —
`docker manifest inspect` returns "no such manifest" after a successful
push, and Swarm reports "unsupported platform on N nodes". `--provenance=false`
does NOT fix this on Docker 29.x (it produces an OCI manifest, not index).
The reliable fix is `DOCKER_BUILDKIT=0` (legacy builder → Docker v2 manifest):

```bash
# On the arm64 target node via SSH:
ssh user@arm64-node "cd /tmp/<build-dir> && \
  DOCKER_BUILDKIT=0 docker build -t <registry>:5555/<image>:<tag> . && \
  DOCKER_BUILDKIT=0 docker push <registry>:5555/<image>:<tag>"
```

See `references/cross-architecture-image-building.md` for the full manifest
mediaType diagnostic table, `docker save/load` bypass for corrupted
registries, and the native-build procedure.

### Migrating registry references across stack files

When consolidating registries (e.g. migrating from multiple obsolete
registries to a single one), use `sed` across all `.yml` files in the
production directory:

```bash
# On the swarm manager, replace all obsolete registry refs
ssh arkantu@<manager-ip> "
  sed -i \
    's/raspberrypi5-1-nas:5555/192.168.0.101:5555/g; \
     s/192.168.0.193:5555/192.168.0.101:5555/g; \
     s/192.168.0.105:5555/192.168.0.101:5555/g' \
    /home/arkantu/produccion/swarm-stacks/*.yml \
    /home/arkantu/produccion/*.yml

  # Verify: should return 0 matches
  grep -rl 'raspberrypi5-1-nas:5555\|192.168.0.193:5555\|192.168.0.105:5555' \
    /home/arkantu/produccion/swarm-stacks/*.yml \
    /home/arkantu/produccion/*.yml
"
```

**Pitfall**: Recursive `grep -r` on the manager can timeout over SSH (large
directory trees, GlusterFS). Use glob-limited `grep -l` on `*.yml` files
directly instead of recursive search.

**Pitfall**: Before migrating, verify the target registry has the images or
plan to re-push them. Use `curl http://<registry>:5555/v2/_catalog` to list
available images and `curl http://<registry>:5555/v2/<image>/tags/list` to
check specific tags.

