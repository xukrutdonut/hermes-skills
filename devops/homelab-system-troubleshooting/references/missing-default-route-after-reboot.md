# Missing Default Route After Reboot (NetworkManager + Static IP)

## Session Context

A Docker Swarm service (`wp-translator_translator`) on a Raspberry Pi 5
(`192.168.0.105`, `raspberrypi5-2-manager`) could not reach an external
WordPress host at `89.117.169.108:65002`. The container logs showed:

```
ssh: connect to host 89.117.169.108 port 65002: Network is unreachable
```

## Diagnosis

The host's routing table had **no default route** — only local subnets:

```
$ ip route
172.17.0.0/16 dev docker0 ...
172.18.0.0/16 dev br-a798dece54ab ...
172.19.0.0/16 dev docker_gwbridge ...
192.168.0.0/24 dev eth0 proto kernel scope link src 192.168.0.105 metric 100
# NO default route — missing!
```

NetworkManager had the gateway configured in the connection profile
(`ipv4.gateway: 192.168.0.1`, `ipv4.method: manual`) and even logged
`policy: set 'Wired connection 1' (eth0) as default for IPv4 routing and DNS`,
but the route was never installed in the kernel. This is a known NM bug with
static IP configurations: the `ipv4.gateway` field and even explicit
`ipv4.routes '0.0.0.0/0 192.168.0.1 100'` do not reliably produce a kernel
default route on some NM versions / kernel combinations.

## Key Diagnostic Commands

```bash
# Check for default route
ip route show default   # empty = missing

# Check NM profile has gateway configured
nmcli -f ipv4.method,ipv4.gateway,ipv4.routes con show "Wired connection 1"

# Check NM logs — NM says "set as default" but route never appears
journalctl -u NetworkManager --no-pager -n 50 | grep -iE 'route|gateway|default'

# Verify gateway is reachable on LAN
ping -c 1 -W 2 192.168.0.1
```

## Fix: Manual Route + Persistent systemd Service

### Immediate fix

```bash
sudo ip route add default via 192.168.0.1 dev eth0 metric 100
```

### Persistent fix (survives reboot)

Created three files on the host:

1. **Script** (`/usr/local/bin/ensure-default-route.sh`):
   - Checks `ip route show default` for the expected gateway.
   - If absent, runs `ip route add` (or `ip route replace` as fallback).
   - Logs via `logger` to syslog.

2. **systemd service** (`/etc/systemd/system/ensure-default-route.service`):
   - `Type=oneshot`, runs the script once at boot.
   - `After=network-online.target docker.service` (runs after networking
     and Docker are up, so Docker bridge routes don't interfere).
   - `WantedBy=multi-user.target`.

3. **systemd timer** (`/etc/systemd/system/ensure-default-route.timer`):
   - `OnBootSec=30sec`, `OnUnitActiveSec=60sec` — checks every 60 seconds.
   - `WantedBy=timers.target`.

Enable both:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now ensure-default-route.service
sudo systemctl enable --now ensure-default-route.timer
```

The script is stored in the skill at `scripts/ensure-default-route.sh` and can
be copied to the target host with `scp` then made executable.

## Why Not Fix NetworkManager Itself?

Tried three NM approaches, all failed to install the kernel route:
1. `nmcli con mod ... ipv4.routes '0.0.0.0/0 192.168.0.1 100'` + `nmcli con up`
2. Clearing `ipv4.gateway` and using only `ipv4.routes`
3. Setting both `ipv4.gateway` and `ipv4.routes` together

NM consistently reported "set as default for IPv4 routing" in its logs but the
route never appeared in `ip route`. The systemd timer approach is more robust
because it directly manipulates the kernel routing table and self-heals every
60 seconds regardless of NM's behavior.

## Pitfall: Don't Confuse With Container Networking

The first symptom was a Docker Swarm container reporting "Network is
unreachable" to an external host. This could be misdiagnosed as:
- A Docker network misconfiguration
- A DNS resolution failure
- An iptables/nat rule problem
- A firewall blocking the port

The actual cause was the **host** having no default route, which meant ALL
outbound internet traffic from both host and containers was broken. Always
check `ip route show default` on the host first when containers can't reach
external IPs.