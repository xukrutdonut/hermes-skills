#!/bin/bash
# resume-part.sh — reanuda una descarga interrumpida hacia <part> con Range
# y sólo la promueve a <final> cuando el tamaño coincide con el esperado.
#
# uso: resume-part.sh <url> <part> <final> <expected_bytes> [log]
#   TRIES=120 resume-part.sh ...      nº de intentos (def. 80)
#   Para encadenar (peso + mmproj):
#     resume-part.sh "$U1" a.part a.gguf N1 log1 && resume-part.sh "$U2" b.part b.gguf N2 log2
#
# El tamaño esperado sale del manifiesto de origen, no de una estimación:
#   https://huggingface.co/api/models/<org>/<repo>?blobs=true  -> siblings[].size
set -u

url=${1:?url}
part=${2:?part}
final=${3:?final}
exp=${4:?expected_bytes}
log=${5:-${part}.resume.log}
TRIES=${TRIES:-80}

mkdir -p "$(dirname "$log")" "$(dirname "$part")"

if [ -f "$final" ]; then
  s=$(stat -c%s "$final" 2>/dev/null || echo 0)
  if [ "$s" -eq "$exp" ]; then echo "$(date +%T) ya completo $final ($s)" | tee -a "$log"; exit 0; fi
  mv -f "$final" "$part"
fi

for i in $(seq 1 "$TRIES"); do
  sz=$(stat -c%s "$part" 2>/dev/null || echo 0)
  echo "$(date +%T) intento $i desde $sz/$exp" >>"$log"
  curl -L -C - --retry 5 --retry-all-errors --retry-delay 5 \
       --connect-timeout 30 --speed-limit 8192 --speed-time 120 \
       -o "$part" "$url" >>"$log" 2>&1
  # 416 = ya estaba completo: el tamaño manda, no el código de salida
  sz=$(stat -c%s "$part" 2>/dev/null || echo 0)
  if [ "$sz" -ge "$exp" ]; then
    mv -f "$part" "$final"
    echo "$(date +%T) OK $final $sz" | tee -a "$log"
    exit 0
  fi
  sleep 15
done

echo "$(date +%T) ABANDONO $final sz=$sz de $exp" | tee -a "$log"
exit 1
