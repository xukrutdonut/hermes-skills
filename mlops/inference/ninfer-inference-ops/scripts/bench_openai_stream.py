#!/usr/bin/env python3
"""Bench de un endpoint OpenAI-compatible (ninfer-serve :8090, LiteLLM, vLLM...).

Mide lo que importa en produccion, por streaming y con usage real:
  TTFT      segundos hasta el primer token de contenido
  prefill   prompt_tokens / TTFT
  decode    (completion_tokens - 1) / (total - TTFT)   -> tok/s sostenido

Uso:  python3 bench_openai_stream.py [etiqueta] [--url URL] [--model ID] [--ctx-tokens N]

Por que streaming y no el resumen del CLI: la cifra de resumen del binario `ninfer`
mezcla prefill y decode y sobreestima en prompts cortos. Con streaming el decode sale
del tiempo entre el primer y el ultimo token.

Pitfall: los modelos de razonamiento (Qwen3, `--reasoning`) gastan los tokens en
`reasoning_content` y devuelven `content` vacio con `max_tokens` bajo; el script manda
`chat_template_kwargs.enable_thinking=false` para que decode mida generacion real.
Si el servidor ignora ese campo, subir max_tokens a >=300 en vez de bajar de 16.
"""
import argparse
import json
import time
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8090/v1/chat/completions"


def bench(url, model, prompt, max_tokens=256, label="", think=False, timeout=600):
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if not think:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    t0 = time.time()
    ttft = None
    ntok = 0
    usage = None
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode().strip()
            if not line.startswith("data: "):
                continue
            payload = line[6:]
            if payload == "[DONE]":
                break
            try:
                d = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if d.get("usage"):
                usage = d["usage"]
            ch = d.get("choices") or [{}]
            delta = ch[0].get("delta") or {}
            if delta.get("content") or delta.get("reasoning_content"):
                if ttft is None:
                    ttft = time.time() - t0
                ntok += 1
    dt = time.time() - t0
    prompt_tokens = (usage or {}).get("prompt_tokens", 0)
    completion = (usage or {}).get("completion_tokens", ntok)
    decode = (completion - 1) / (dt - ttft) if ttft and dt > ttft and completion > 1 else 0.0
    prefill = prompt_tokens / ttft if ttft else 0.0
    print(
        f"{label:12s} prompt={prompt_tokens:6d} out={completion:4d} "
        f"TTFT={ttft or 0:6.2f}s decode={decode:7.1f} tok/s prefill={prefill:7.1f} tok/s"
    )
    return decode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("label", nargs="?", default="model")
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--model", default="ninfer")
    ap.add_argument("--ctx-tokens", type=int, default=120,
                    help="repeticiones de la frase de relleno en la prueba de prompt largo")
    ap.add_argument("--think", action="store_true")
    a = ap.parse_args()

    long_ctx = "La mitosis es el proceso de division celular. " * a.ctx_tokens
    bench(a.url, a.model, "Di exactamente: OK", 16, f"{a.label}/corto", a.think)
    bench(a.url, a.model, long_ctx + "\n\nResume lo anterior en una sola frase.", 256,
          f"{a.label}/largo", a.think)
    bench(a.url, a.model, "Escribe un parrafo de 150 palabras sobre la fotosintesis.", 400,
          f"{a.label}/gen", a.think)


if __name__ == "__main__":
    main()
