# Gluetun VPN Client + WebUI in Docker Swarm

Deploying a containerized VPN client (Gluetun) with a web dashboard
(gluetun-webui) on a Docker Swarm cluster. Researched for the
security-stack-rpi3b stack on .101 (RPi3B, aarch64).

## Components

- **Gluetun** (`qmcgaw/gluetun:latest`) — VPN client container. Connects
  to 40+ providers. Acts as a VPN gateway: other containers can share its
  network namespace (`--network=container:gluetun`) to exit via VPN.
  ARM64 confirmed (image pulls as `arm64` on aarch64 hosts).
- **gluetun-webui** (`scuzza/gluetun-webui:latest`) — lightweight web
  dashboard on port 3000. Connects to Gluetun's HTTP control server
  (port 8000) via `GLUETUN_CONTROL_URL=http://gluetun:8000`. Supports
  up to 20 instances (`GLUETUN_{N}_URL` env vars). ARM64 confirmed.

## ProtonVPN Free Configuration

ProtonVPN Free is the best free provider for Gluetun: unlimited data,
no speed caps, 1 simultaneous device. Servers in US, NL, JP, PL, RO, CA,
NO, MX, SG, CH.

### OpenVPN (simpler credentials)

```yaml
gluetun:
  image: qmcgaw/gluetun:latest
  cap_add:
    - NET_ADMIN
  devices:
    - /dev/net/tun:/dev/net/tun
  environment:
    VPN_SERVICE_PROVIDER: protonvpn
    OPENVPN_USER: <openvpn-specific-username>
    OPENVPN_PASSWORD: <openvpn-specific-password>
    FREE_ONLY: "on"           # filter only free-tier servers
    SERVER_COUNTRIES: Netherlands
  ports:
    - "8000:8000"   # HTTP control server (for webui)
```

Credentials are OpenVPN-specific (NOT the ProtonVPN login email/password).
Find them at: account.proton.me → Downloads → OpenVPN/IKEv2 username.

### WireGuard (better performance on ARM)

```yaml
  environment:
    VPN_SERVICE_PROVIDER: protonvpn
    VPN_TYPE: wireguard
    WIREGUARD_PRIVATE_KEY: <32-byte-base64-key>
    FREE_ONLY: "on"
    SERVER_COUNTRIES: Netherlands
```

Generate the private key at: account.proton.me → Downloads → WireGuard
configuration → create config → copy `PrivateKey` value. The same key
works for all ProtonVPN servers.

### Useful env vars

| Variable | Default | Description |
|---|---|---|
| `FREE_ONLY` | off | Filter only free-tier servers |
| `SERVER_COUNTRIES` | — | Comma-separated country filter |
| `SERVER_CITIES` | — | Comma-separated city filter |
| `VPN_PORT_FORWARDING` | off | Enable NAT-PMP port forwarding (paid only) |
| `HTTP_CONTROL_ENABLED` | true | REST API on port 8000 (needed for webui) |

## gluetun-webui Configuration

```yaml
gluetun-webui:
  image: scuzza/gluetun-webui:latest
  environment:
    GLUETUN_CONTROL_URL: http://gluetun:8000
  ports:
    - "3000:3000"
  read_only: true
  tmpfs:
    - /tmp
  security_opt:
    - no-new-privileges:true
  cap_drop:
    - ALL
```

Both services must be on the same Docker network. In a Swarm stack,
the default overlay network works — gluetun-webui resolves `gluetun`
via Docker DNS.

## Critical Swarm Limitation: /dev/net/tun

Gluetun requires `/dev/net/tun` and `NET_ADMIN` capability. In Swarm
mode (`docker stack deploy`):

- `cap_add: NET_ADMIN` — works (capabilities are honored in Swarm).
- `devices:` directive — **NOT supported** by Swarm compose. This is
  the same limitation documented in the main SKILL.md under "Device
  Access in Swarm Mode."

### Workaround options

1. **Bind-mount /dev/net/tun as a volume**: `volumes: - /dev/net/tun:/dev/net/tun:rw`
   This makes the device visible inside the container. Whether `open()`
   succeeds depends on the cgroup device controller — test on the
   target node first. On RPi3B with `/dev/net/tun` as `crw-rw-rw-`,
   this may work because TUN is a virtual device, not a physical
   hardware device (unlike USB serial).

2. **docker compose standalone on the node** (recommended fallback):
   Deploy Gluetun via `docker compose up -d` directly on the Swarm
   node instead of `docker stack deploy`. Standalone compose honors
   `devices:` correctly. Trade-off: no Swarm features (replicas,
   failover) — acceptable for a single-node VPN gateway.

3. **Use a node with /dev/net/tun already created**: Ensure
   `modprobe tun` has been run on the host so `/dev/net/tun` exists
   before deploying.

## Verification

After deployment, verify the VPN is connected:

```bash
# Check Gluetun control API
curl http://<host>:8000/v1/publicip/ip
# Returns: {"ip":"x.x.x.x","country":"Netherlands",...}

# Check from the webui
curl http://<host>:3000/api/health
```

The public IP returned should be different from the host's real IP —
that confirms the VPN tunnel is active.