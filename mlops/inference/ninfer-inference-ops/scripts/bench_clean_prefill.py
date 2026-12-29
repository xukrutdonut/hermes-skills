#!/usr/bin/env python3
"""Bench limpio de prefill/decode en un endpoint OpenAI-compatible (ninfer-serve :8090).

Reglas que aplica:
  - prompts con prefijo unico para esquivar la cache de prefijo (verifica cache 0 en req#done)
  - espera a que no haya clientes en :8090 antes de cada caso
  - detecta solapamiento (otro req#N started en la ventana) y reintenta
  - usa el campo `prefill`/`decode` de la linea req#N done del journal; si no la encuentra,
    cae a la medida del cliente (prompt/TTFT, (out-1)/(total-TTFT))

Uso:
  python3 bench_clean_prefill.py [--url http://127.0.0.1:8090/v1/chat/completions] \
      [--key ninfer] [--model qwen4-35b-a3b] [--unit journal-ninfer-v100]

Ajusta la unidad del journal si el servicio cambia de nombre. Salida JSON por linea.
"""
import argparse, json, random, re, subprocess, time, urllib.request

WORDS = ("celula neurona axon dendrita sinapsis genoma variante proteina enzima receptor "
         "canal membrana nucleo mitocondria ribosoma transcripcion traduccion epigenetica "
         "fenotipo genotipo cobertura exon intron promotor enhancer regulacion").split()


def make_prompt(n_words, salt):
    rng = random.Random(salt)
    ws = []
    for i in range(n_words):
        ws.append(rng.choice(WORDS))
        if i % 12 == 11:
            ws.append(".")
    return f"[espécimen {salt:08x}] " + " ".join(ws) + "\n\nResume el texto en una sola frase."


def active_conns(port):
    out = subprocess.run(["ss", "-Htn", "state", "established", "( sport = :%d )" % port],
                         capture_output=True, text=True).stdout
    return len([l for l in out.splitlines() if l.strip()])


def wait_idle(port, timeout=45):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if active_conns(port) == 0:
            return True
        time.sleep(0.5)
    return False


def journal_lines(unit, since_epoch):
    out = subprocess.run(["journalctl", "--user", "-u", unit,
                          "--since", "@%d" % int(since_epoch), "-o", "cat", "--no-pager"],
                         capture_output=True, text=True).stdout
    return out


def req(url, key, model, prompt, max_tokens, timeout=900):
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens, "temperature": 0, "stream": True,
            "stream_options": {"include_usage": True}}
    r = urllib.request.Request(url, data=json.dumps(body).encode(),
                               headers={"Content-Type": "application/json",
                                        "Authorization": "Bearer " + key})
    t0 = time.time(); ttft = None; ntok = 0; usage = None
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode().strip()
            if not line.startswith("data: "):
                continue
            p = line[6:]
            if p == "[DONE]":
                break
            try:
                d = json.loads(p)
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
    t1 = time.time()
    return dict(t0=t0, t1=t1, ttft=ttft or 0, dt=t1 - t0,
                prompt_tokens=(usage or {}).get("prompt_tokens", 0),
                completion=(usage or {}).get("completion_tokens", ntok))


def parse_journal(unit, t0, prompt_tokens):
    txt = journal_lines(unit, t0)
    done = []
    for line in txt.splitlines():
        m = re.search(r"req#(\d+) done .*?prompt ([\d,]+) \| output (\d+) .*?"
                      r"TTFT ([\d.]+)s \| total ([\d.]+)s \| prefill ([^|]+?) \| decode ([\d.]+) tok/s"
                      r"(?: \| mtp accepted (\d+)/(\d+) \(([\d.]+)%\))?", line)
        if m and abs(int(m.group(2).replace(",", "")) - prompt_tokens) <= 2:
            done.append(dict(req=int(m.group(1)), prompt=int(m.group(2).replace(",", "")),
                             output=int(m.group(3)), ttft=float(m.group(4)),
                             total=float(m.group(5)), prefill=m.group(6).strip(),
                             decode=float(m.group(7)),
                             mtp=(int(m.group(8)), int(m.group(9)), float(m.group(10)))
                             if m.group(8) else None,
                             cache_ok=("cache 0 (0.0%)" in line)))
    starts = [int(x) for x in re.findall(r"req#(\d+) started", txt)]
    return done, starts


def run_case(name, n_words, out_tokens, salt, args):
    for attempt in range(4):
        if not wait_idle(args.port):
            continue
        prompt = make_prompt(n_words, salt + attempt)
        r = req(args.url, args.key, args.model, prompt, out_tokens)
        done, starts = parse_journal(args.unit, r["t0"], r["prompt_tokens"])
        if len(set(starts)) > 1:  # otro cliente en vuelo
            print(json.dumps({"case": name, "retry": "overlap", "starts": starts}), flush=True)
            time.sleep(2)
            continue
        eng = done[-1] if done else None
        rec = dict(case=name, prompt_tokens=r["prompt_tokens"], out=r["completion"],
                   ttft=round(r["ttft"], 3), total=round(r["dt"], 3),
                   client_prefill=round(r["prompt_tokens"] / r["ttft"], 1) if r["ttft"] else 0,
                   client_decode=round((r["completion"] - 1) / (r["dt"] - r["ttft"]), 1)
                   if r["ttft"] and r["dt"] > r["ttft"] and r["completion"] > 1 else 0,
                   engine=eng)
        print(json.dumps(rec), flush=True)
        return rec
    print(json.dumps({"case": name, "error": "no_clean_slot"}), flush=True)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8090/v1/chat/completions")
    ap.add_argument("--key", default="ninfer")
    ap.add_argument("--model", default="qwen4-35b-a3b")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--unit", default="ninfer-v100")
    args = ap.parse_args()
    # (nombre, palabras ~2 tokens/palabra, tokens de salida)
    specs = [("pf_512", 400, 24), ("pf_2k", 1600, 24), ("pf_8k", 6400, 24),
             ("pf_32k", 25600, 24), ("pf_64k", 51200, 24), ("pf_84k", 67000, 24),
             ("dec_short", 60, 256), ("dec_ctx32k", 25600, 256)]
    for i, (name, nw, out) in enumerate(specs):
        run_case(name, nw, out, 1000 + i * 97, args)


if __name__ == "__main__":
    main()
