#!/bin/bash
# Status check for an eGPU that enumerates but may be electrically dead.
# Usage:  ./egpu-reboot-check.sh [PCI_ADDR]      (default 2e:00.0)
#        echo <sudopass> | sudo -S ./egpu-reboot-check.sh
#
# Answers, in order: is it on the bus / does it hold a driver / is the link up /
# did firmware assign BARs / does MMIO actually answer / is udev hammering it.
# "MMIO: EIO" on every BAR + BARs reverting to 0 in config space = dead ASIC
# (on Thunderbolt the config space you read is the host router's cache).

ADDR="${1:-2e:00.0}"
DEV="/sys/bus/pci/devices/0000:${ADDR}"
SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"

if ! lspci -s "$ADDR" >/dev/null 2>&1; then
  echo "RESULT: device $ADDR NOT on the PCI bus (absent / unplugged / link down)"
  exit 1
fi
echo "=== device"
$SUDO lspci -s "$ADDR" -nn

DRV=$(basename "$(readlink "$DEV/driver" 2>/dev/null)" 2>/dev/null)
echo "driver bound     : ${DRV:-none}"
echo "driver_override  : $(cat "$DEV/driver_override" 2>/dev/null || echo '(null)')"

# --- link chain up to the endpoint
echo "=== links"
for d in $(lspci -s "$ADDR" -PP 2>/dev/null | grep -o '[0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]\.[0-9a-f]'); do
  spd=$($SUDO lspci -vv -s "$d" 2>/dev/null | grep -m1 'LnkSta:' | tr -s '\t ' ' ')
  echo "  $d $spd"
done

# --- BARs the kernel believes in
echo "=== BAR assignment (kernel resource tree)"
$SUDO cat "$DEV/resource" 2>/dev/null | awk 'NF==3 && $1!="0x0000000000000000" {printf "  %s-%s flags=%s\n",$1,$2,$3}'

# --- config space view (may be a Thunderbolt proxy cache)
echo "=== BAR registers in config space"
$SUDO lspci -xxx -s "$ADDR" 2>/dev/null | sed -n '3p' | sed 's/^/  /'

# --- the only test that matters
echo "=== MMIO probe (4 bytes from every BAR)"
MMIO_OK=0; MMIO_ERR=0
for i in 0 1 2 3 4 5; do
  R="$DEV/resource$i"
  [ -e "$R" ] || continue
  read -r B E _ < <($SUDO cat "$DEV/resource" 2>/dev/null | sed -n "$((i+1))p")
  [ "$B" = "0x0000000000000000" ] && continue
  if $SUDO dd if="$R" of=/dev/null bs=4 count=1 2>/dev/null; then
    echo "  BAR$i $B: OK"; MMIO_OK=$((MMIO_OK+1))
  else
    echo "  BAR$i $B: EIO (device not responding)"; MMIO_ERR=$((MMIO_ERR+1))
  fi
done

# --- vendor driver verdict
echo "=== vendor driver probes since boot"
$SUDO dmesg | grep -E 'fallen off the bus|probe with driver .* failed' | tail -3 | sed 's/^/  /'
if command -v nvidia-smi >/dev/null; then
  nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>&1 | head -1 | sed 's/^/  nvidia-smi: /'
fi

# --- udev/modprobe storm (probes in 10 s)
C1=$($SUDO dmesg | grep -c 'probe routine failed')
sleep 10
C2=$($SUDO dmesg | grep -c 'probe routine failed')
echo "  failed probes: $C1 -> $C2 in 10s  (growth = modprobe/udev storm)"
if [ "$C2" -gt "$C1" ]; then
  echo "  fix: echo none | $SUDO tee $DEV/driver_override   # reapply after every reboot"
fi

# --- verdict
echo "=== verdict"
if [ "$MMIO_ERR" -gt 0 ] && [ "$MMIO_OK" -eq 0 ]; then
  echo "  DEAD ENDPOINT: enumerated, config space readable, no MMIO response."
  echo "  Software cannot fix it. Cut 12 V at the enclosure PSU (10 s), reseat"
  echo "  the aux connectors, power-cycle the ENCLOSURE (a host reboot does not"
  echo "  power-cycle an eGPU), then re-run this check."
  exit 2
fi
echo "  MMIO answers on at least one BAR — re-check the driver binding and dmesg."
exit 0
