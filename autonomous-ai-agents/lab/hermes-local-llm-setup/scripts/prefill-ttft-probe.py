#!/usr/bin/env python3
"""Measure cold vs warm prefill (TTFT) on any OpenAI-compatible server.

Why: on an iGPU server the whole per-turn cost is prefill of the *prompt*, so
measuring tok/s of the model is useless — measure time-to-first-token for the
prompt sizes Hermes actually sends (~20-26k tokens with full tools).

Usage:
  python3 prefill-ttft-probe.py http://127.0.0.1:8006/v1 <model-id> [sizes...]
  python3 prefill-ttft-probe.py http://127.0.0.1:1234/v1 model 500 3000 12000

Each size is sent twice: the first call uses a unique tag so OVMS/llama.cpp
prefix caches MISS (cold), the second is byte-identical (warm). Warm TTFT near
0.1-1s proves the cache works; a slow second call means the prefix keeps
changing (model id, system prompt, tool list) or cache_size is too small.
"""
import json
import sys
import time
import urllib.request


def mk_prompt(ntok_approx: int, tag: str) -> str:
    # ~4 chars/token of prose; the tag makes the prefix unique per run so it
    # cannot hit the server's prefix cache.
    unit = "Registro %s de la nota tecnica sobre rendimiento del servidor. " % tag
    return unit * max(1, ntok_approx * 4 // len(unit) + 1)


def call(base_url: str, model: str, prompt: str, max_tokens: int = 16):
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "stream": True,
        }
    ).encode()
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    ttft = None
    chunks = 0
    with urllib.request.urlopen(req, timeout=1800) as resp:
        for line in resp:
            line = line.strip()
            if not line.startswith(b"data: ") or line == b"data: [DONE]":
                continue
            if ttft is None:
                ttft = time.time() - t0
            delta = (json.loads(line[6:]).get("choices") or [{}])[0].get("delta") or {}
            if delta.get("content"):
                chunks += 1
    return ttft or 0.0, time.time() - t0, chunks


def main() -> None:
    if len(sys.argv) < 3:
        print(__doc__)
        raise SystemExit(2)
    base_url, model = sys.argv[1], sys.argv[2]
    sizes = [int(x) for x in sys.argv[3:]] or [500, 3000, 12000]
    for ntok in sizes:
        prompt = mk_prompt(ntok, "c%dx" % ntok)
        ttft, total, n = call(base_url, model, prompt)
        print(
            "~%dtok cold: ttft=%.2fs total=%.2fs chunks=%d prefill~%.0f tok/s"
            % (ntok, ttft, total, n, ntok / max(ttft, 0.001)),
            flush=True,
        )
        ttft2, total2, n2 = call(base_url, model, prompt)
        print(
            "~%dtok warm: ttft=%.2fs total=%.2fs chunks=%d" % (ntok, ttft2, total2, n2),
            flush=True,
        )


if __name__ == "__main__":
    main()
