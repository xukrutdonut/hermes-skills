#!/usr/bin/env bash
# Read-only health check for a GlusterFS volume: peers, type, per-brick capacity,
# heal progress. Makes NO topology changes.
# Usage: gv-healthcheck.sh <vol> [node ...]     (nodes = data nodes with ssh access)
set -u
VOL="${1:?uso: $0 <volumen> [nodo ...]}"
shift || true

say() { printf '\n=== %s ===\n' "$1"; }

say "peers"
gluster peer status 2>&1 | grep -E 'Hostname|State|Number of Peers'

say "volumen (leer el Type real, no el que se supone)"
gluster volume info "$VOL" 2>&1 | grep -E 'Type|Status|Number of Bricks|Brick[0-9]|arbiter'

say "bricks: capacidad (única fuente válida)"
timeout 30 gluster volume status "$VOL" detail 2>&1 \
  | grep -E 'Brick +:|Online|Disk Space Free|Total Disk Space'
echo
echo "NOTA: df sobre el punto de montaje NO vale: refleja el fs de un solo brick."

say "heal pendiente ('info summary' CUELGA; usar 'info')"
TMP=$(mktemp)
if timeout 600 gluster volume heal "$VOL" info >"$TMP" 2>&1; then
  grep -E '^Brick |Number of entries' "$TMP"
  echo "lineas devueltas: $(wc -l <"$TMP")"
else
  echo "heal info no respondio en 600s -> brick inalcanzable o volumen degradado"
fi
rm -f "$TMP"

say "progreso del heal (crecimiento del brick receptor en 60s)"
for n in "${@:-}"; do
  [ -z "$n" ] && continue
  a=$(ssh -o ConnectTimeout=5 "$n" "du -sm /mnt/*/gluster_bricks/$VOL/brick 2>/dev/null | cut -f1" | head -1)
  sleep 60
  b=$(ssh -o ConnectTimeout=5 "$n" "du -sm /mnt/*/gluster_bricks/$VOL/brick 2>/dev/null | cut -f1" | head -1)
  if [ -n "${a:-}" ] && [ -n "${b:-}" ]; then
    echo "$n: ${a}MB -> ${b}MB (+$(( b - a ))MB en 60s = $(( (b - a) / 60 ))MB/s)"
  fi
done

say "prueba de servicio (obligatoria antes de decir 'sano')"
cat <<'EOF'
  f=/mnt/<mount>/.hc-$$; dd if=/dev/urandom of=$f bs=1M count=16 status=none; sync
  h1=$(md5sum $f | cut -d' ' -f1); dd if=$f of=/dev/null bs=1M status=none
  h2=$(md5sum $f | cut -d' ' -f1); [ "$h1" = "$h2" ] && echo INTEGRO || echo SOSPECHOSO; rm -f $f
EOF

echo
echo "Antes de dar un brick por listo: smartctl -A en CADA miembro (5/187/199)."
