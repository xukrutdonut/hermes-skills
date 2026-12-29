#!/usr/bin/env python3
"""TTFT / prefill / decode probe for an OpenVINO IR LLM on this host.

Splits prefill from decode using a streamer callback (first chunk timestamp),
which is the only way to tell whether a slow turn is prompt-bound or token-bound.

Usage:
  python3 bench-ov-genai.py <model_dir> [--device GPU] [--tokens 6000]
                           [--max-new 80] [--props '{"KV_CACHE_PRECISION":"u8"}']

Notes:
  * Run while the GPU is otherwise idle (stop the OVMS container first) or numbers drift 10-30%.
  * The prompt is repeated filler; reported prefill uses the TARGET token count, so treat it
    as ~5% accurate, which is plenty for A/B decisions.
  * The first generation after load is a warm-up outlier - always compare second runs.
"""
import argparse
import json
import time

import openvino_genai as ovg

FILLER = "La acidosis metabolica cronica se define por un descenso sostenido del bicarbonato serico. "


def build_prompt(target_tokens):
    # ~4 chars/token for plain prose
    reps = max(1, int(target_tokens * 4 / len(FILLER)))
    return FILLER * reps + "\n\nResume el texto en 3 bullets."


def run(model_dir, device, prompt, max_new, props):
    print(f"=== props: {props or {}} ===", flush=True)
    t0 = time.time()
    pipe = ovg.LLMPipeline(model_dir, device, **props)
    print(f"load: {time.time() - t0:.1f}s", flush=True)

    cfg = ovg.GenerationConfig()
    cfg.max_new_tokens = max_new
    cfg.ignore_eos = True

    first = {"t": None}

    def on_chunk(_chunk):
        if first["t"] is None:
            first["t"] = time.time()

    t0 = time.time()
    out = pipe.generate(prompt, cfg, on_chunk)
    total = time.time() - t0
    text = out if isinstance(out, str) else out.texts[0]

    ttft = (first["t"] - t0) if first["t"] else float("nan")
    decode = (total - ttft) if first["t"] else float("nan")
    est_prompt_tokens = len(prompt) / 4
    print(f"total={total:.2f}s ttft={ttft:.2f}s chars_out={len(text)}", flush=True)
    if decode and decode > 0:
        print(
            f"prefill={est_prompt_tokens / max(ttft, 0.01):.0f} tok/s  "
            f"decode={max_new / decode:.1f} tok/s",
            flush=True,
        )

    del pipe


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model_dir")
    ap.add_argument("--device", default="GPU")
    ap.add_argument("--tokens", type=int, default=6000)
    ap.add_argument("--max-new", type=int, default=80)
    ap.add_argument("--props", default="{}", help='JSON plugin props, e.g. {"KV_CACHE_PRECISION":"u8"}')
    args = ap.parse_args()
    run(args.model_dir, args.device, build_prompt(args.tokens), args.max_new, json.loads(args.props))


if __name__ == "__main__":
    main()
