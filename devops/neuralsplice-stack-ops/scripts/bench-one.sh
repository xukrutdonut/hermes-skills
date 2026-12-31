#!/bin/sh
# bench-one.sh <name> <gguf> <port> [extra splice-up args...]
# Bench de una instancia GESTIONADA de NeuralSplice dentro del container (splice up).
# Uso: docker cp scripts/bench-one.sh neuralsplice:/tmp/ && docker exec neuralsplice sh -c 'chmod +x /tmp/bench-one.sh && /tmp/bench-one.sh nombre /models/X.gguf 18101'
#
# Medición fiable: el tok/s se lee del LOG del servidor (lineas "tg = X t/s" o "N ms per token"),
# NO del JSON de curl (bajo carga el parseo del response falla y sale ERR aunque el server responda).
# Readiness fiable: sondeo de chat con timeout CORTO (-m 15) hasta ver "choices"; NO /v1/models
# (lista el modelo en cuanto el server up, antes de cargar) ni un chat con timeout largo (bloquea).
name=$1; gguf=$2; port=$3; shift 3
out=/tmp/bench-$name.txt
log=/tmp/bench-$name.log
rm -f "$out" "$log"

splice up "$gguf" --port "$port" "$@" > "$log" 2>&1 &
sup=$!

PROMPT='Explica paso a paso como funciona un transformer, con analogias.'
chat() {
  curl -s -m 90 -X POST "http://127.0.0.1:$1/v1/chat/completions" \
    -H 'Content-Type: application/json' \
    -d "{\"model\":\"$gguf\",\"messages\":[{\"role\":\"user\",\"content\":\"$PROMPT\"}],\"max_tokens\":128,\"temperature\":0}"
}

# 1) puerto real de servicio: linea "listening on" del log (fallback directo) o puerta gestionada
srv=""; i=0
while [ $i -lt 600 ]; do
  srv=$(grep -oE 'listening on http://127\.0\.0\.1:[0-9]+' "$log" 2>/dev/null | tail -1 | grep -oE '[0-9]+$')
  [ -n "$srv" ] && break
  chat "$port" | grep -q '"choices"' && { srv=$port; break; }
  sleep 3; i=$((i+3))
done
[ -z "$srv" ] && srv=$port

# 2) readiness: chat corto hasta que el modelo responda de verdad
i=0
while [ $i -lt 400 ]; do
  curl -s -m 15 -X POST "http://127.0.0.1:$srv/v1/chat/completions" \
    -H 'Content-Type: application/json' \
    -d "{\"model\":\"$gguf\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"max_tokens\":4,\"temperature\":0}" 2>/dev/null | grep -q '"choices"' && break
  sleep 2; i=$((i+2))
done

# 3) warmup + 3 generaciones; tok/s desde el log
chat "$srv" > /dev/null 2>&1
j=0
while [ $j -lt 3 ]; do chat "$srv" > /dev/null 2>&1; j=$((j+1)); done
sleep 1
awk '/tg =/ {for(i=1;i<=NF;i++) if($i=="tg"){print $(i+2); break}}' "$log" > /tmp/bench-$name.tps
grep -oE '[0-9.]+ ms per token' "$log" | awk '{print 1000/$1}' >> /tmp/bench-$name.tps
n=$(wc -l < /tmp/bench-$name.tps)
if [ "$n" -gt 0 ]; then
  sort -n /tmp/bench-$name.tps | awk -v n="$n" '{a[NR]=$1} END{mid=int((n+1)/2); printf "median_tps=%s n=%s\n", (n%2?a[mid]:(a[mid]+a[mid+1])/2), n}' >> "$out"
else
  echo "no_tps_lines" >> "$out"
fi

grep -iE "rejecting|managed decode|monolith|direct:|failed|drafter|listening on" "$log" | cut -c1-150 >> "$out" 2>/dev/null

kill $sup 2>/dev/null
pkill -f "splice-door serve --model $gguf" 2>/dev/null
pkill -f "ls-worker-llamacpp --model $gguf" 2>/dev/null
pkill -f "llama-server.*$gguf" 2>/dev/null
pkill -f "ls-tokenizer --model $gguf" 2>/dev/null
sleep 2
echo "DONE $name srv=$srv" >> "$out"
