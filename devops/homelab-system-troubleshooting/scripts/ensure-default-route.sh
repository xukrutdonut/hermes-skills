#!/bin/bash
# ensure-default-route.sh — verify and restore the default route if missing.
# NetworkManager with ipv4.method=manual sometimes fails to install the default
# route in the kernel after reboot, leaving the host with no internet access.
# This script checks for the route and adds it if absent.
#
# Install as a systemd service + timer (see references/missing-default-route-after-reboot.md):
#   /usr/local/bin/ensure-default-route.sh  (this file)
#   /etc/systemd/system/ensure-default-route.service
#   /etc/systemd/system/ensure-default-route.timer

GATEWAY="${GATEWAY:-192.168.0.1}"
IFACE="${IFACE:-eth0}"
METRIC="${METRIC:-100}"

if ! ip route show default | grep -q "default via ${GATEWAY}"; then
    ip route add default via "${GATEWAY}" dev "${IFACE}" metric "${METRIC}" 2>/dev/null || \
    ip route replace default via "${GATEWAY}" dev "${IFACE}" metric "${METRIC}" 2>/dev/null
    logger -t ensure-default-route "Default route restored via ${GATEWAY} dev ${IFACE}"
fi