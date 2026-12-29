#!/bin/bash
# Verify that OpenVINO/OVMS inference is actually computing on the Intel GPU
# and not silently falling back to CPU.
#
# Why this exists: on Intel i915 the usual GPU telemetry is unavailable --
#   * /sys/class/drm/card0/device/gpu_busy_percent  -> does NOT exist (amdgpu only)
#   * /sys/class/drm/card0/device/mem_info_vram_*  -> absent / reports 0
#     (iGPU shares system RAM, so there is no dedicated VRAM counter)
#   * intel_gpu_top works but needs root; under a non-TTY background runner
#     sudo fails with "A terminal is required to authenticate".
# So measure the INVERSE: if the work were on CPU, all 16 cores would be
# saturated. A GPU-bound run leaves the CPU mostly idle.
#
# Usage: bash verify-inference-device.sh [URL] [MODEL] [MAX_TOKENS]
#   defaults: http://localhost:8006/v1  qwen2.5-7b-instruct-int4-ov  400

set -u
URL="${1:-http://localhost:8006/v1}"
MODEL="${2:-qwen2.5-7b-instruct-int4-ov}"
MAXTOK="${3:-400}"
OUT="$(mktemp /tmp/infdev.XXXXXX.json)"

read_cpu() { awk '/^cpu /{idle=$5+$6; tot=0; for(i=2;i<=8;i++) tot+=$i; print idle, tot}' /proc/stat; }
NPROC="$(nproc)"

# Fire a long generation WITHOUT '&': the calling harness backgrounds the
# whole script, so the curl below is the only foreground child here.
echo ">>> ${MODEL} @ ${URL}  (max_tokens=${MAXTOK}, nproc=${NPROC})"
curl -s -m 300 "${URL}/chat/completions" \
  -H 'Content-Type: application/json' \
  -d "{\"model\":\"${MODEL}\",\"messages\":[{\"role\":\"user\",\"content\":\"Escribe 400 palabras sobre la historia de Roma.\"}],\"max_tokens\":${MAXTOK}}" \
  -o "$OUT" -w 'HTTP %{http_code}  total=%{time_total}s\n' &
CURL_PID=$!

sleep 3
read -r i2 t2 < <(read_cpu)
sleep 4
read -r i3 t3 < <(read_cpu)
wait "$CURL_PID"

DI=$(( i3 - i2 )); DT=$(( t3 - t2 ))
BUSY=$(awk -v d="$DI" -v t="$DT" -v n="$NPROC" 'BEGIN{printf "%.1f", (1 - d/t)*100}')

echo "--- resultado ---"
python3 - "$OUT" "$BUSY" "$NPROC" <<'PY' 2>/dev/null || echo "  (revisar $OUT)"
import json, sys
d = json.load(open(sys.argv[1]))
u = d.get("usage", {})
ct = u.get("completion_tokens", 0)
busy = float(sys.argv[2])
print(f"  completion_tokens={ct}  CPU_busy={busy}% de {sys.argv[3]} cores")
if busy < 40:
    print("  VEREDICTO: computo en GPU (CPU ociosa) -- correcto.")
elif busy > 80:
    print("  VEREDICTO: computo en CPU -- OpenVINO NO esta usando la GPU.")
    print("  Revisa: /dev/dri/card0 + renderD129 montados, ONEAPI_DEVICE_SELECTOR,")
    print("          ZE_AFFINITY_MASK=0, y que el nodo Intel sea renderD129 (NO D128).")
else:
    print("  VEREDICTO: mixto/ambiguo -- repetir con mas tokens.")
PY
rm -f "$OUT"
