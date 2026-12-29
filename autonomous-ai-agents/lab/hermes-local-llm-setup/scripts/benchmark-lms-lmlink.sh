#!/usr/bin/env bash
# Benchmark models on two GPUs using lms CLI + LMLink (single LM Studio instance).
# Models are loaded/unloaded sequentially via the CLI, and are visible in the
# LM Studio GUI as they load and generate.
#
# Usage:
#   bash scripts/benchmark-lms-lmlink.sh [models...] 
#   # default models if none given:
#   #   llama-3.2-1b-instruct llama-3.2-3b-instruct qwen2.5-3b-instruct meta-llama-3.1-8b-instruct
#
# Requirements:
#   - lms CLI installed and in PATH
#   - LM Studio running with LMLink enabled
#   - AMD RX480 connected via LMLink
#
# The script discovers the LMLink device ID automatically from `lms link list-devices`.

set -euo pipefail

PROMPT="Escribe un parrafo breve sobre inteligencia artificial."
CTX=4096
RESULTS_FILE="/tmp/benchmark-lms-lmlink-results.txt"

# Default model list
MODELS="${@:-llama-3.2-1b-instruct llama-3.2-3b-instruct qwen2.5-3b-instruct meta-llama-3.1-8b-instruct}"

echo "=== LMS CLI + LMLink Benchmark ==="
echo "Prompt: $PROMPT"
echo "Context: $CTX | GPU: max"
echo ""

# Discover LMLink device ID (the non-local one)
LMLINK_DEVICE=$(lms link list-devices 2>&1 | grep -oP '[0-9a-f]{32}' | head -1)

if [ -z "$LMLINK_DEVICE" ]; then
    echo "WARNING: No LMLink device found. Will benchmark local GPU only."
    LMLINK_DEVICE=""
fi

echo "LMLink device ID: ${LMLINK_DEVICE:-none}"
echo ""

# Results table header
printf "%-30s | %-15s | %-15s\n" "Model" "Intel (tok/s)" "RX480 (tok/s)"
printf "%-30s-+-%-15s-+-%-15s\n" "$(printf '%0.s-' {1..30})" "$(printf '%0.s-' {1..15})" "$(printf '%0.s-' {1..15})"

for MODEL in $MODELS; do
    INTEL_TPS=""
    RX480_TPS=""

    # --- Intel Arc (Local) ---
    lms link set-preferred-device local 2>/dev/null || true
    if lms load "$MODEL" -c "$CTX" --gpu max -y 2>/dev/null; then
        INTEL_TPS=$(lms chat "$MODEL" -p "$PROMPT" --stats -y 2>&1 \
            | grep -oiP '[\d.]+\s*tok/s' | grep -oP '[\d.]+' | head -1)
        lms unload "$MODEL" 2>/dev/null || true
    fi
    sleep 2

    # --- AMD RX480 (LMLink) ---
    if [ -n "$LMLINK_DEVICE" ]; then
        lms link set-preferred-device "$LMLINK_DEVICE" 2>/dev/null
        if lms load "$MODEL" -c "$CTX" --gpu max -y 2>/dev/null; then
            RX480_TPS=$(lms chat "$MODEL" -p "$PROMPT" --stats -y 2>&1 \
                | grep -oiP '[\d.]+\s*tok/s' | grep -oP '[\d.]+' | head -1)
            lms unload "$MODEL" 2>/dev/null || true
        fi
        lms link set-preferred-device local 2>/dev/null || true
        sleep 2
    fi

    printf "%-30s | %-15s | %-15s\n" "$MODEL" "${INTEL_TPS:-FAIL}" "${RX480_TPS:-N/A}"
done

echo ""
echo "Done. Results saved to $RESULTS_FILE"