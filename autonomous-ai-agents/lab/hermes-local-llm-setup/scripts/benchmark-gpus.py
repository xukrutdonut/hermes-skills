#!/usr/bin/env python3
"""Benchmark Intel Arc (1234) vs AMD RX480 (1235) en LM Studio.

Runs inside the Hermes Docker container. Uses 172.17.0.1 (Docker host gateway)
to reach LM Studio instances on the host. 

Usage:
    python3 scripts/benchmark-gpus.py [--host 172.17.0.1] [--max-tokens 200]
"""
import urllib.request, json, time, sys, argparse

def main():
    parser = argparse.ArgumentParser(description="Benchmark dual GPU LM Studio instances")
    parser.add_argument("--host", default="172.17.0.1", help="Docker host gateway IP")
    parser.add_argument("--max-tokens", type=int, default=200, help="Max tokens per response")
    parser.add_argument("--timeout", type=int, default=120, help="Request timeout in seconds")
    args = parser.parse_args()

    HOST = args.host
    PORTS = {"Intel Arc": 1234, "AMD RX480": 1235}

    # Discover available models from Instance 1
    try:
        req = urllib.request.Request(f"http://{HOST}:1234/v1/models")
        with urllib.request.urlopen(req, timeout=10) as resp:
            all_models = [m["id"] for m in json.loads(resp.read()).get("data", [])]
    except Exception as e:
        print(f"ERROR: Cannot reach LM Studio at {HOST}:1234 - {e}")
        print("If Hermes runs in Docker, use --host 172.17.0.1")
        sys.exit(1)

    # Filter out embedding models
    EMBEDDING_KEYWORDS = ["embedding", "bge", "nomic", "paraphrase"]
    MODELS = [m for m in all_models
              if not any(kw in m.lower() for kw in EMBEDDING_KEYWORDS)]

    print(f"Found {len(MODELS)} chat models (filtered out embeddings)")

    PROMPT = "Explica brevemente qué es la acidosis metabólica y sus causas principales. Responde en español."

    def benchmark_model(port, model_id):
        url = f"http://{HOST}:{port}/v1/chat/completions"
        payload = json.dumps({
            "model": model_id,
            "messages": [{"role": "user", "content": PROMPT}],
            "max_tokens": args.max_tokens,
            "temperature": 0.7,
            "stream": False,
        }).encode()
        req = urllib.request.Request(url, data=payload,
                                     headers={"Content-Type": "application/json"})
        try:
            t_start = time.time()
            with urllib.request.urlopen(req, timeout=args.timeout) as resp:
                t_end = time.time()
                data = json.loads(resp.read())
            total_time = t_end - t_start
            usage = data.get("usage", {})
            ct = usage.get("completion_tokens", 0)
            tps = ct / total_time if total_time > 0 else 0
            return {
                "ok": True,
                "total_time": round(total_time, 2),
                "completion_tokens": ct,
                "tokens_per_sec": round(tps, 1),
            }
        except Exception as e:
            return {"ok": False, "error": str(e)[:120]}

    print("=" * 80)
    print(f"BENCHMARK: Intel Arc (1234) vs AMD RX480 (1235)")
    print(f"Host: {HOST} | Max tokens: {args.max_tokens} | Timeout: {args.timeout}s")
    print("=" * 80)

    results = {}
    for model in MODELS:
        print(f"\n--- {model} ---")
        results[model] = {}
        for gpu_name, port in PORTS.items():
            print(f"  {gpu_name} (:{port})... ", end="", flush=True)
            r = benchmark_model(port, model)
            results[model][gpu_name] = r
            if r["ok"]:
                print(f"OK  {r['tokens_per_sec']} tok/s | {r['total_time']}s | {r['completion_tokens']} tokens")
            else:
                print(f"FAIL: {r['error']}")

    # Summary table
    print("\n" + "=" * 80)
    print("RESUMEN")
    print("=" * 80)
    print(f"{'Modelo':<45} {'Intel tok/s':>12} {'AMD tok/s':>12} {'Ganador':>10}")
    print("-" * 80)

    for model in MODELS:
        intel = results[model].get("Intel Arc", {})
        amd = results[model].get("AMD RX480", {})
        intel_tps = intel.get("tokens_per_sec") if intel.get("ok") else None
        amd_tps = amd.get("tokens_per_sec") if amd.get("ok") else None

        if intel_tps is not None and amd_tps is not None:
            winner = "Intel" if intel_tps > amd_tps else "AMD"
            diff = abs(intel_tps - amd_tps) / min(intel_tps, amd_tps) * 100
            winner_str = f"{winner} (+{diff:.0f}%)"
        else:
            winner_str = "-"

        intel_str = f"{intel_tps}" if intel_tps is not None else "FAIL"
        amd_str = f"{amd_tps}" if amd_tps is not None else "FAIL"
        print(f"{model:<45} {intel_str:>12} {amd_str:>12} {winner_str:>10}")

    print("=" * 80)

if __name__ == "__main__":
    main()