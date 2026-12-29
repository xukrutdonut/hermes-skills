#!/usr/bin/env python3
"""Benchmark any OpenAI-compatible endpoint over a stream: prefill and decode tok/s.

Works the same against LM Studio (:1234), llama.cpp, vLLM and OVMS,
which is what makes two configurations comparable. It deliberately reads the stream
instead of a `timings` block: LM Studio does not return one, and reasoning models put
their tokens in `delta.reasoning_content` rather than `delta.content`.

    ./bench-openai-stream.py --url http://127.0.0.1:1234/v1/chat/completions \
        --model qwen/qwen3.8-27b --max-tokens 300 --text "Escribe un haiku"

    ./bench-openai-stream.py ... --prompt-file docs/DETAILS.md --offset 20000 --chars 20000

Run the same two shapes against both endpoints (short prompt / ~5k-token prompt) and
compare the pairs; a single short request measures nothing because one or two dozen
tokens are dominated by the first-token stall.
"""
import argparse
import json
import sys
import time
import urllib.request


def bench(url, model, prompt, max_tokens, show):
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    req = urllib.request.Request(
        url, json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    t0 = time.time()
    ttft = None
    chunks = 0
    text = ""
    usage = {}
    with urllib.request.urlopen(req, timeout=1800) as resp:
        for line in resp:
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            payload = line[5:].strip()
            if payload == b"[DONE]":
                break
            try:
                data = json.loads(payload)
            except Exception:
                continue
            if data.get("error"):
                sys.exit(f"server error: {data['error']}")
            if data.get("usage"):
                usage = data["usage"]
            for choice in data.get("choices") or []:
                delta = choice.get("delta") or {}
                piece = (
                    delta.get("content")
                    or delta.get("reasoning_content")
                    or delta.get("reasoning")
                    or ""
                )
                if piece:
                    if ttft is None:
                        ttft = time.time() - t0
                    text += piece
                    chunks += 1
    total = time.time() - t0
    if ttft is None:
        sys.exit("no tokens arrived: is the model loaded and the server up?")
    prompt_tokens = usage.get("prompt_tokens") or 0
    completion = usage.get("completion_tokens") or chunks
    reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    print(
        f"prefill {prompt_tokens} tok in {ttft:.1f} s = {prompt_tokens / ttft:.1f} tok/s"
        f" | decode {completion} tok in {total - ttft:.1f} s = "
        f"{completion / (total - ttft):.2f} tok/s | total {total:.1f} s"
        + (f" | reasoning {reasoning}" if reasoning is not None else "")
    )
    if show:
        print("  reply:", text[:200].replace("\n", " "))
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True, help="full /v1/chat/completions URL")
    ap.add_argument("--model", required=True)
    ap.add_argument("--max-tokens", type=int, default=300)
    ap.add_argument("--text", help="prompt text")
    ap.add_argument("--prompt-file", help="file to slice the prefill test from")
    ap.add_argument("--offset", type=int, default=20000)
    ap.add_argument("--chars", type=int, default=20000)
    ap.add_argument("--repeat", type=int, default=1, help="runs; the 2nd shows the cache effect")
    args = ap.parse_args()

    if args.text:
        prompt = args.text
    elif args.prompt_file:
        with open(args.prompt_file) as fh:
            prompt = fh.read()[args.offset: args.offset + args.chars]
    else:
        prompt = (
            "Escribe una funcion de Python que invierta una lista enlazada, "
            "con docstring y dos doctests."
        )

    for run in range(args.repeat):
        print(f"run {run + 1}/{args.repeat}", end="  " if run else "  ")
        bench(args.url, args.model, prompt, args.max_tokens, show=(run == 0))


if __name__ == "__main__":
    main()
