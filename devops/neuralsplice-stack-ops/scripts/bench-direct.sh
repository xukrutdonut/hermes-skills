#!/bin/sh
# bench-direct.sh <name> <gguf> <port> [extra llama-server args...]
# Bench de UN GGUF con llama-server DIRECTO (sin supervisor de splice up). Ruta limpia y
# comparable cuando la puerta gestionada es lenta/flaquera: mismos flags que el fallback directo.
# Uso: docker cp scripts/bench-direct.sh neuralsplice:/tmp/ && docker exec neuralsplice sh -c 'chmod +x /tmp/bench-direct.sh && /tmp/bench-direct.sh nombre /models/X.gguf 18140'
#
# Medición fiable: tok/s desde el LOG del servidor (lineas "tg = X t/s" o "N ms per token"),
# no del JSON de curl. Readiness: sondeo de chat corto (-m 15) hasta ver "choices".
name=$1; gguf=$2; port=$3; shift 3
out=/tmp/bd-$name.txt
log=/tmp/bd-$name.log
rm -f "$out" "$log"

LS=/opt/llama.cpp/build-ls/bin/llama-server
"$LS" --model "$gguf" --host 127.0.0.1 --port "$port" \
  --ctx-size 8192 --n-gpu-layers 0 --parallel 1 --temp 0 "$@" > "$log" 2>&1 &
srv=$!

PROMPT='Explica paso a paso como funciona un transformer, con analogias.'
chat() {
  curl -s -m 90 -X POST "http://127.0.0.1:$port/v1/chat/completions" \
    -H 'Content-Type: application/json' \
    -d "{\"model\":\"$gguf\",\"messages\":[{\"role\":\"user\",\"content\":\"$PROMPT\"}],\"max_tokens\":128,\"temperature\":0}"
}

i=0
while [ $i -lt 400 ]; do
  curl -s -m 15 -X POST "http://127.0.0.1:$port/v1/chat/completions" \
    -H 'Content-Type: application/json' \
    -d "{\"model\":\"$gguf\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"max_tokens\":4,\"temperature\":0}" 2>/dev/null | grep -q '"choices"' && break
  sleep 2; i=$((i+2))
done

chat > /dev/null 2>&1
j=0
while [ $j -lt 3 ]; do chat > /dev/null 2>&1; j=$((j+1)); done
sleep 1
awk '/tg =/ {for(i=1;i<=NF;i++) if($i=="tg"){print $(i+2); break}}' "$log" > /tmp/bd-$name.tps
grep -oE '[0-9.]+ ms per token' "$log" | awk '{print 1000/$1}' >> /tmp/bd-$name.tps
n=$(wc -l < /tmp/bd-$name.tps)
if [ "$n" -gt 0 ]; then
  sort -n /tmp/bd-$name.tps | awk -v n="$n" '{a[NR]=$1} END{mid=int((n+1)/2); printf "median_tps=%s n=%s\n", (n%2?a[mid]:(a[mid]+a[mid+1])/2), n}' >> "$out"
  head -1 /tmp/bd-$name.tps | sed 's/^/first_tps=/' >> "$out"
  tail -1 /tmp/bd-$name.tps | sed 's/^/last_tps=/' >> "$out"
else
  echo "no_tps_lines" >> "$out"
fi

kill $srv 2>/dev/null
sleep 2
echo "DONE $name" >> "$out"
