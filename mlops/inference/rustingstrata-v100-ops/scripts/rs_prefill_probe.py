#!/usr/bin/env python3
"""Sonda de prefill puro contra un serve OpenAI-compatible de RustingStrata.

Uso:  python3 rs_prefill_probe.py [espera_max_s]

Por que existe (cada linea evita un error ya cometido):
  - /v1/completions NO existe en `serve` (404): se usa /v1/chat/completions.
  - El numero sale de prefill_ms/prompt_tokens de /api/stats.recent, nunca del wall time:
    con el serve ocupado el wall incluye la cola (212 s de wall frente a 3,4 s de prefill real).
  - La atribucion es por timestamp `at` (before = max(at) antes del request). Filtrar por
    completion_tokens<=2 engancha peticiones viejas de 41 tok y devuelve 89 tok/s de fantasia.
  - Se espera a busy==0 && waiting==0 antes de medir.
  - El prompt es unico (lineas numeradas); la repeticion dispara suffix/ngram y mide otra cosa.
  - cached_tokens debe ser ~0: si no, no es prefill puro.

Anota junto a cada linea: nvidia-smi --query-gpu=clocks.sm,temperature.gpu,power.draw,power.limit
"""
import json, sys, time, urllib.request

BASE = "http://127.0.0.1:8080"
MODEL = "Qwen4-35B-A3B-Q4_K_M"


def stats():
    return json.loads(urllib.request.urlopen(BASE + "/api/stats", timeout=30).read())


def wait_free(max_s=900):
    t0 = time.time()
    while time.time() - t0 < max_s:
        s = stats()
        if not s.get("busy") and not s.get("waiting"):
            return True, round(time.time() - t0)
        time.sleep(5)
    return False, round(time.time() - t0)


def probe(nchars, tag):
    parts, i = [], 0
    while len("\n".join(parts)) < nchars:
        parts.append(f"Row {i}: shard {i*31%977} routes expert {i*13%4093} of layer {i*7%41} "
                     f"through stage {i*29%101} at latency {i%17} us, batch {i*11%7919}, margin {i*3%53}.")
        i += 1
    prompt = "\n".join(parts)
    body = json.dumps({"model": MODEL,
                       "messages": [{"role": "user", "content": prompt + "\n\nAnswer with OK."}],
                       "max_tokens": 1, "temperature": 0}).encode()
    before = max((r["at"] for r in stats().get("recent", [])), default=0)
    t0 = time.time()
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    ok = True
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            r.read()
    except Exception:
        ok = False
    wall = time.time() - t0
    time.sleep(0.5)
    s = stats()
    mine = [r for r in s.get("recent", []) if r["at"] > before]
    if not mine:
        mine = sorted(s.get("recent", []), key=lambda r: r["at"])[-1:]
    rec = max(mine, key=lambda r: r["prompt_tokens"])
    return {"tag": tag, "ok": ok, "wall_s": round(wall, 2),
            "prompt_tokens": rec["prompt_tokens"], "cached_tokens": rec["cached_tokens"],
            "system_tokens": rec.get("system_tokens"), "prefill_ms": round(rec["prefill_ms"], 1),
            "prefill_tok_s": round(rec["prompt_tokens"] / (rec["prefill_ms"] / 1000), 1) if rec["prefill_ms"] else None,
            "decode_ms": round(rec.get("decode_ms") or 0, 1)}


free, waited = wait_free(int(sys.argv[1]) if len(sys.argv) > 1 else 900)
print(json.dumps({"waited_s": waited, "free": free}), flush=True)
if not free:
    sys.exit(2)
for nchars, tag in [(12000, "4k"), (48000, "16k"), (192000, "64k")]:
    print(json.dumps(probe(nchars, tag)), flush=True)
