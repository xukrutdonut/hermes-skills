#!/bin/bash
# manifest-diff.sh — prove a tree migration/copy by path+size manifest, with absences classified.
#
# Usage:  sudo ./manifest-diff.sh SRC_ROOT DST_ROOT ['EXCLUDE_REGEX']
#   SRC_ROOT  e.g. /mnt/oldvol/          (trailing slash irrelevant)
#   DST_ROOT  e.g. /mnt/newvol/
#   EXCLUDE   ERE of paths intentionally not copied, e.g. '.Trash-|^swarm-storage/reev/'
#             (relative to the roots). Pass the SAME excludes used in the rsync.
#
# Why: rsync can exit 0 and still skip files, and `--exclude` patterns make absent files look
# like data loss. This splits absences into excluded / real, and refuses to report success on an
# empty manifest (the classic false pass of a mangled inline sed/awk/grep filter).
#
# Caveat: `find -type f` ignores symlinks, sockets and hardlinks' extra names. A path present on
# both sides with a DIFFERENT size counts as one miss + one extra — expected for files still being
# written; that is why a live pass is verified again after the writers stop.
#
# Exit: 0 = no real misses and no extras; 1 = differences; 2 = bad input/empty manifest.
set -u

SRC=${1:?usage: manifest-diff.sh SRC DST [EXCLUDE_REGEX]}
DST=${2:?usage: manifest-diff.sh SRC DST [EXCLUDE_REGEX]}
EX=${3:-}

TMP=$(mktemp -d /tmp/mdiff.XXXXXX) || exit 2
trap 'rm -rf "$TMP"' EXIT

manifest() { find "$1" -type f -printf '%s\t%P\n' 2>/dev/null | sort; }

manifest "$SRC" > "$TMP/src.txt"
manifest "$DST" > "$TMP/dst.txt"

src_n=$(wc -l < "$TMP/src.txt")
dst_n=$(wc -l < "$TMP/dst.txt")
src_b=$(awk -F'\t' '{s+=$1} END {printf "%.0f", s}' "$TMP/src.txt")
dst_b=$(awk -F'\t' '{s+=$1} END {printf "%.0f", s}' "$TMP/dst.txt")

if [ "$src_n" -eq 0 ] || [ "$dst_n" -eq 0 ]; then
  echo "ABORT: empty manifest (src=$src_n dst=$dst_n) — wrong root, wrong mount, or a filter ate the output" >&2
  exit 2
fi

echo "manifiesto_src=$src_n ($src_b bytes)  manifiesto_dst=$dst_n ($dst_b bytes)  delta_bytes=$((dst_b - src_b))"

comm -23 "$TMP/src.txt" "$TMP/dst.txt" > "$TMP/miss.txt"
comm -13 "$TMP/src.txt" "$TMP/dst.txt" > "$TMP/extra.txt"

if [ -n "$EX" ]; then
  grep -E "$EX" "$TMP/miss.txt" > "$TMP/miss_excl.txt" || true
  grep -vE "$EX" "$TMP/miss.txt" > "$TMP/miss_real.txt"
else
  : > "$TMP/miss_excl.txt"
  cp "$TMP/miss.txt" "$TMP/miss_real.txt"
fi

miss_excl=$(wc -l < "$TMP/miss_excl.txt")
miss_real=$(wc -l < "$TMP/miss_real.txt")
extras=$(wc -l < "$TMP/extra.txt")

# sanity: excluded + real must add up to the raw miss count
miss_all=$(wc -l < "$TMP/miss.txt")
[ $((miss_excl + miss_real)) -eq "$miss_all" ] || { echo "ABORT: classification mismatch" >&2; exit 2; }

echo "faltan_total=$miss_all  faltan_excluidos=$miss_excl  faltan_reales=$miss_real  sobran=$extras"

if [ "$miss_real" -gt 0 ]; then
  echo "--- faltan reales (comprobar con ls -la en AMBOS lados antes de hablar de perdida) ---"
  cat "$TMP/miss_real.txt"
fi
if [ "$extras" -gt 0 ]; then
  echo "--- sobran en destino (revisar: restos de pasadas anteriores o diferencias de tamano) ---"
  head -20 "$TMP/extra.txt"
fi

[ "$miss_real" -eq 0 ] && [ "$extras" -eq 0 ] && { echo "OK: paridad de rutas+tamanos"; exit 0; }
exit 1
