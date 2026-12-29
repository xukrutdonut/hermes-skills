# USB Serial Device Dockerization — Efergy E2 Classic Session

## Context

- **Device**: Efergy E2 Classic electricity monitor with FTDI USB-serial adapter
- **FTDI serial**: A100eEop (0403:6001)
- **NAS node**: 192.168.0.193 (raspberrypi5-1-nas, aarch64, Debian 13 trixie)
- **Swarm manager**: 192.168.0.105 (raspberrypi5-2-manager)
- **Registry**: 192.168.0.101:5555 (HTTP, insecure)
- **HA**: 192.168.0.193:8123 (Home Assistant Container, swarm service)

## Problem

Docker Swarm cannot pass hardware devices to containers. Three approaches
failed in Swarm:

1. `privileged: true` in compose — silently ignored by Swarm, no effect.
2. `cap_add: ALL` — grants all capabilities (CapEff=0x1ffffffffff) but
   cgroup device controller still blocks `open()` with EPERM.
3. `docker service update --device-add` — flag does not exist in Swarm.

Bind-mounting `/dev/ttyUSB0` makes the device node visible inside the
container (`ls -la` shows it) but `open()` fails with EPERM because the
cgroup device allow-list is not configured.

## Solution: docker compose standalone on the device node

```yaml
services:
  efergy-e2:
    image: 192.168.0.101:5555/efergy-e2:latest
    restart: unless-stopped
    privileged: true
    volumes:
      - /dev:/dev
    command:
      - "--port"
      - "/dev/efergy-e2"
      - "--ha-url"
      - "http://192.168.0.193:8123"
      - "--ha-token"
      - "<token>"
      - "--voltage"
      - "230"
      - "--debug"
```

Key points:
- `privileged: true` works in standalone compose (not in Swarm).
- `volumes: /dev:/dev` instead of `devices:` — see below.
- `--port /dev/efergy-e2` — udev symlink, not `/dev/ttyUSBN`.
- HA URL uses host IP, not overlay alias (no overlay in standalone).

## `volumes: /dev:/dev` vs `devices:`

The `devices:` directive (`devices: /dev/ttyUSB0:/dev/ttyUSB0`) creates a
static bind to a specific device node at container creation time. This breaks
in two scenarios:

1. **Hot-plug**: USB device unplugged and replugged. The device node
   disappears and reappears. The container cannot see the new node —
   `open()` fails with `ENOENT`.

2. **Node number change**: FTDI adapters get numbered by plug order.
   `/dev/ttyUSB0` on first plug may become `/dev/ttyUSB1` on replug if
   another USB-serial device was present. The `devices:` bind points to
   the old node which no longer exists.

Mounting all of `/dev` as a volume gives the container a live view: replugged
devices appear automatically without restarting the container.

## udev rule for stable device name

```bash
# Get FTDI serial number:
udevadm info -a /dev/ttyUSB0 | grep -m1 'ATTRS{serial}'

# Create rule (SUBSYSTEM is "tty", NOT "usb-serial"):
echo 'SUBSYSTEM=="tty", ATTRS{serial}=="A100eEop", SYMLINK+="efergy-e2", MODE="0666"' \
  | sudo tee /etc/udev/rules.d/99-efergy-ftdi.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
# Verify: ls -la /dev/efergy-e2 -> ttyUSB1 (or ttyUSB0, depends on plug order)
```

The daemon always opens `/dev/efergy-e2` regardless of which ttyUSB number
the adapter gets.

## Buildx for ARM64 with HTTP registry

Standard buildx push to an HTTP registry fails (BuildKit tries HTTPS).
Solution: custom builder with buildkitd.toml:

```bash
cat > /tmp/buildkitd.toml <<'EOF'
[registry."192.168.0.101:5555"]
  http = true
  insecure = true
EOF

docker buildx create --name insecure-armbuilder \
  --driver docker-container \
  --config /tmp/buildkitd.toml \
  --platform linux/arm64

# Prerequisite: QEMU binfmt
docker run --privileged --rm tonistiigi/binfmt --install all

# Build + push
docker buildx build --builder insecure-armbuilder \
  --platform linux/arm64 \
  -t 192.168.0.101:5555/efergy-e2:latest \
  --push .
```

## Registry migration

The swarm had references to three registries:
- `raspberrypi5-1-nas:5555` (193, obsolete — no container running, port not listening)
- `192.168.0.193:5555` (same as above, IP form)
- `192.168.0.105:5555` (manager, also being consolidated)

All migrated to `192.168.0.101:5555` via `sed -i` across `.yml` files:

```bash
sed -i 's/raspberrypi5-1-nas:5555/192.168.0.101:5555/g; \
        s/192.168.0.193:5555/192.168.0.101:5555/g; \
        s/192.168.0.105:5555/192.168.0.101:5555/g' \
  /home/arkantu/produccion/swarm-stacks/*.yml \
  /home/arkantu/produccion/*.yml
```

21 references in `webapps-static.yml`, 3 in `neuroimagelab-stack.yml`,
2 in `zotero-stack.yml` — all migrated. Verification grep returned 0
remaining obsolete refs.

## Deploy workflow

```bash
# 1. Build + push ARM64 image (from host 192.168.0.100)
docker buildx build --builder insecure-armbuilder --platform linux/arm64 \
  -t 192.168.0.101:5555/efergy-e2:latest --push .

# 2. Copy compose to NAS
scp docker-compose.standalone.yml arkantu@192.168.0.193:/tmp/docker-compose.efergy.yml

# 3. Pull + redeploy on NAS
ssh arkantu@192.168.0.193 "
  docker pull 192.168.0.101:5555/efergy-e2:latest && \
  docker compose -f /tmp/docker-compose.efergy.yml down && \
  docker compose -f /tmp/docker-compose.efergy.yml up -d
"

# 4. Check logs
ssh arkantu@192.168.0.193 "docker logs tmp-efergy-e2-1 --tail 20"
```

## Efergy E2 Classic USB protocol summary

- **Baudrate**: 38400
- **Header**: `45 4C` (EL)
- **Probe**: `45 4C 01 00` → `45 4C 01 A5` (0xA5 = E2 Classic device ID)
- **Keep-alive**: `45 4C 04 01` (CMD_CONFIG) — prevents USB mode decay
- **Data**: `45 4C 03 00` (CMD_DATA_OFFSET) → 24 hourly slots, 3 bytes each
  - [ADC_high][ADC_low][exp_signed]
  - exp: 0xFF=-1, 0x01=+1, 0x02=+2
  - current_A = (ADC_high<<8 | ADC_low) / (1 << (15 - exp))
  - power_W = current_A * voltage (230V)
- **Instant power**: `45 4C F0 00` (CMD_INSTANT_PWR) — activates live mode
- **USB mode decay**: E2 exits USB mode after inactivity. Keep-alive every
  ~10s maintains the session. Physical unplug/replug required to re-enter
  USB mode after decay.

## Python daemon bug: global variable not updated

The daemon had a bug where `main()` saved `--port` arg to a local variable
without updating the global `PORT`. `open_serial()` used the global which
kept the default value. Fix: add `PORT` to the `global` statement in
`main()` and assign `PORT = args.port`.

## HA REST API posting

- Only 2 POST per cycle (HA bans IP for excessive POSTs).
- Sensors: `sensor.efergy_e2_power` (instantaneous W) and
  `sensor.efergy_e2_daily` (daily avg W with min/max/hourly attributes).
- HA Energy Dashboard needs kWh (energy), not W (power). A template or
  integration sensor is required to derive kWh from power for the Energy
  Dashboard.