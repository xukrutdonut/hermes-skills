#!/usr/bin/env bash
# heal-progress.sh — measure GlusterFS self-heal progress from outside glusterd.
# Usage: ./heal-progress.sh <src-host> <src-brick> <dst-host> <dst-brick> [interval_s]
#   ./heal-progress.sh 192.168.0.193 /mnt/raid-ssd-pi-nas/gluster_bricks/gv0/brick \
#                      192.168.0.105 /mnt/ssd-fast/gluster_bricks/gv0/brick 60
# Why: 'gluster volume heal <vol> info summary' blocks for minutes and can return
# empty, so destination-brick growth is the only dependable progress signal.
set -u
SRC_HOST=${1:?src host}; SRC_BRICK=${2:?src brick}
DST_HOST=${3:?dst host}; DST_BRICK=${4:?dst brick}
INT=${5:-60}
SSH=${SSH:-"ssh -o ConnectTimeout=6"}

du_mb()  { $SSH "$1" "du -sm '$2' | cut -f1" 2>/dev/null; }
nfiles() { $SSH "$1" "find '$2' -type f 2>/dev/null | wc -l" 2>/dev/null; }

SRC_MB=$(du_mb "$SRC_HOST" "$SRC_BRICK"); SRC_F=$(nfiles "$SRC_HOST" "$SRC_BRICK")
D1_MB=$(du_mb "$DST_HOST" "$DST_BRICK"); D1_F=$(nfiles "$DST_HOST" "$DST_BRICK")
printf '%s src=%sMB/%sf dst=%sMB/%sf pendientes=%sf\n' "$(date +%H:%M:%S)" \
  "$SRC_MB" "$SRC_F" "$D1_MB" "$D1_F" "$((SRC_F - D1_F))"

while true; do
  sleep "$INT"
  SRC_MB_N=$(du_mb "$SRC_HOST" "$SRC_BRICK"); SRC_F_N=$(nfiles "$SRC_HOST" "$SRC_BRICK")
  D2_MB=$(du_mb "$DST_HOST" "$DST_BRICK");   D2_F=$(nfiles "$DST_HOST" "$DST_BRICK")
  RATE=$(( (D2_MB - D1_MB) / INT ))
  LEFT=$(( SRC_MB_N - D2_MB ))
  if [ "$RATE" -gt 0 ]; then ETA="$(( LEFT / RATE / 60 )) min"; else ETA="sin avance"; fi
  printf '%s dst=%sMB/%sf %sMB/s faltan=%sMB ETA=%s origen=%sMB(delta %+sMB) pendientes=%sf\n' \
    "$(date +%H:%M:%S)" "$D2_MB" "$D2_F" "$RATE" "$LEFT" "$ETA" "$SRC_MB_N" \
    "$(( SRC_MB_N - SRC_MB ))" "$(( SRC_F_N - D2_F ))"
  D1_MB=$D2_MB; SRC_MB=$SRC_MB_N
  if [ "$LEFT" -le 0 ]; then echo "bytes igualados: comprobar igualmente el recuento de ficheros"; fi
done
