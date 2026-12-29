#!/usr/bin/env bash
# amdgpu wedge probe — read-only. Run as root (or with sudo).
# Answers: is the AMD GPU hard-wedged (SMU), or is only the LLM service broken?
# Usage: ./gpu-wedge-probe.sh [card]   (card defaults to card1)
set -u
CARD="${1:-card1}"
DEV="/sys/class/drm/$CARD/device"

echo "== host time / uptime =="
date; awk '{printf "uptime %.0f s (%.1f min)\n",$1,$1/60}' /proc/uptime
echo
echo "== boot list =="
journalctl --list-boots 2>/dev/null | tail -4
echo
echo "== CLASS A: SMU wedge (ret 65535) in CURRENT boot =="
n=$(journalctl -b 0 -o cat 2>/dev/null | grep -c "last message was failed ret is 65535")
echo "occurrences: $n   (>0 => GPU hard-wedged, cold reboot; note sudo audit noise can add 1-2)"
echo "-- window in kern.log --"
grep -a 65535 /var/log/kern.log 2>/dev/null | awk -F'T' '{print $2}' | cut -d: -f1-2 | uniq -c | tail -5
echo "-- last PRT request --"
grep -a "PRT request" /var/log/kern.log 2>/dev/null | tail -2
echo
echo "== CLASS B: BO teardown failures (-512) =="
dmesg -T 2>/dev/null | grep -c "GEM object close (-512)" | sed 's/^/lines: /'
dmesg -T 2>/dev/null | grep -a "GEM object close (-512)" | tail -1
echo
echo "== GPU state ($CARD) =="
for f in gpu_busy_percent mem_info_vram_used mem_info_vram_total \
         power_dpm_force_performance_level hwmon/hwmon*/temp1_input; do
  printf '%-36s' "$f"
  cat $DEV/$f 2>/dev/null | tr '\n' ' ' ; echo
done
echo
echo "== module / render nodes =="
lsmod | grep -m1 amdgpu || echo "amdgpu NOT loaded"
ls /dev/dri/ 2>/dev/null | tr '\n' ' '; echo
echo
echo "== LLM containers (duplicate llama-server = VRAM oversubscription) =="
docker ps --format '{{.Names}}\t{{.Status}}\t{{.Image}}' 2>/dev/null | grep -iE 'llm|lmstudio|gpu|llama' || echo "none"
for c in $(docker ps --format '{{.Names}}' 2>/dev/null | grep -iE 'lmstudio|llm|llama'); do
  echo "-- $c --"
  docker port "$c" 2>/dev/null
  docker exec "$c" sh -c 'ps -eo args | grep -c "[l]lama-server.real"' 2>/dev/null | sed 's/^/llama-server instances: /'
  docker exec "$c" sh -c 'tail -5 /tmp/llmster.log' 2>/dev/null
done