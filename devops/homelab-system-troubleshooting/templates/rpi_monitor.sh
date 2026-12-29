#!/bin/bash
# rpi_monitor.sh - Monitor de sistema para Raspberry Pi NAS
# Recopila metricas: CPU, RAM, discos, RAID, temperatura, SMART, Docker
# Diseñado para ejecutarse via systemd timer (oneshot) cada 5 minutos
# Requisitos: smartmontools, docker (opcional)

LOG_TAG="rpi-monitor"
TS=$(date '+%Y-%m-%d %H:%M:%S')

# CPU
CPU_TEMP=$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null | awk '{printf "%.1f", $1/1000}')
LOAD=$(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null)
UPTIME=$(uptime -p 2>/dev/null)
logger -t "$LOG_TAG" "[$TS] CPU_TEMP=${CPU_TEMP}C LOAD='$LOAD' UPTIME='$UPTIME'"

# Memoria
MEM_INFO=$(free -m | awk '/^Mem:/ {printf "total=%dM used=%dM free=%dM avail=%dM", $2, $3, $4, $7}')
SWAP_INFO=$(free -m | awk '/^Swap:/ {printf "total=%dM used=%dM", $2, $3}')
logger -t "$LOG_TAG" "[$TS] MEM: $MEM_INFO | SWAP: $SWAP_INFO"

# Discos
ROOT_USE=$(df -h / 2>/dev/null | awk 'NR==2 {printf "%s used/%s (%s)", $3, $2, $5}')
SSD_USE=$(df -h /mnt/raid-ssd-pi-nas 2>/dev/null | awk 'NR==2 {printf "%s used/%s (%s)", $3, $2, $5}')
HDD_USE=$(df -h /mnt/raid-hdd-pi-nas 2>/dev/null | awk 'NR==2 {printf "%s used/%s (%s)", $3, $2, $5}')
GLUSTER_USE=$(df -h /mnt/swarm-gluster 2>/dev/null | awk 'NR==2 {printf "%s used/%s (%s)", $3, $2, $5}')
logger -t "$LOG_TAG" "[$TS] DISK: root=[$ROOT_USE] ssd=[$SSD_USE] hdd=[$HDD_USE] gluster=[$GLUSTER_USE]"

# RAID
RAID_STATUS=$(cat /proc/mdstat 2>/dev/null | grep -E '^md[0-9]' | tr '\n' ' ')
logger -t "$LOG_TAG" "[$TS] RAID: $RAID_STATUS"

# SMART (quick check)
SMART_STATUS=""
for disk in sda sdb sdc sdd; do
    if [ -b /dev/$disk ]; then
        HEALTH=$(smartctl -H /dev/$disk 2>/dev/null | awk '/result:/ {print $NF}')
        TEMP=$(smartctl -a /dev/$disk 2>/dev/null | awk '/Temperature_Celsius/ {print $10; exit}')
        [ -z "$HEALTH" ] && HEALTH="N/A"
        [ -z "$TEMP" ] && TEMP="N/A"
        SMART_STATUS="$SMART_STATUS $disk=$HEALTH(${TEMP}C)"
    fi
done
logger -t "$LOG_TAG" "[$TS] SMART:$SMART_STATUS"

# Docker
if command -v docker &>/dev/null; then
    DCOUNT=$(docker ps -q 2>/dev/null | wc -l)
    VCOUNT=$(docker volume ls -q 2>/dev/null | wc -l)
    logger -t "$LOG_TAG" "[$TS] DOCKER: containers=$DCOUNT volumes=$VCOUNT"
fi

# Gluster (quick)
if command -v gluster &>/dev/null; then
    ONLINE=$(gluster volume status gv0 2>/dev/null | grep -c 'Online')
    logger -t "$LOG_TAG" "[$TS] GLUSTER online_bricks=$ONLINE"
fi