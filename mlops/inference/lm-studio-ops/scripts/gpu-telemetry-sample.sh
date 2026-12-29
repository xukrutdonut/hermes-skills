#!/usr/bin/env bash
# 1 Hz telemetry sampler for a max-load soak. Writes CSV, exits after N seconds.
# usage: gpu-telemetry-sample.sh <out.csv> <seconds>
# Launch it BEFORE the load so the first rows are the idle baseline.
out="${1:-/tmp/gpu-soak.csv}"; dur="${2:-600}"
echo "t,sm_mhz,mem_mhz,temp_c,mem_temp_c,power_w,util_pct,thr_sw_thermal,thr_hw_thermal,thr_power" > "$out"
start=$(date +%s)
while true; do
  t=$(( $(date +%s) - start ))
  [ "$t" -ge "$dur" ] && break
  vals=$(nvidia-smi --query-gpu=clocks.sm,clocks.mem,temperature.gpu,temperature.memory,power.draw,utilization.gpu,clocks_throttle_reasons.sw_thermal_slowdown,clocks_throttle_reasons.hw_thermal_slowdown,clocks_throttle_reasons.sw_power_cap --format=csv,noheader,nounits | tr -d ' ')
  echo "$t,$vals" >> "$out"
  sleep 1
done
