#!/usr/bin/env python3
"""Benchmark every preset a llama.cpp router (--models-preset) serves from one GPU.

Per preset: cold load, pure decode, a prefill ladder, VRAM/temperature and one
agent turn with two tools. One request per point, temperature 0, nonce in the
prompt to defeat the prompt cache, and an abort if the device leaves the PCI bus.

BEFORE RUNNING: stop any watchdog that probes a fixed model name. With a single
resident slot, its probe evicts the model under test and inserts a 60-80 s reload
(one absurdly slow point, no error). Restart the probes with `start` afterwards.

Run it detached and expect the launching ssh call to hang until its timeout:
  ssh host 'nohup python3 bench-router-presets.py out.json > bench.log 2>&1 </dev/null &'
  sleep 60; ssh host 'tail -n 40 bench.log; ls -l out.json'

Configuration (env):
  BENCH_URL   default http://127.0.0.1:1235/v1/chat/completions (use the proxy port
              only if you want retries hidden; measure the raw router)
  BENCH_DEV   default /sys/bus/pci/devices/0001:01:00.0 (AMD card; on an iGPU point
              it at the drm card dir or leave it and telemetry reports -1)
  BENCH_MODELS optional JSON: [["id", ctx, [tok,...]], ...]

usage: python3 bench-router-presets.py [out.json]
"""
import glob, json, os, sys, time, urllib.request, urllib.error

URL = os.environ.get("BENCH_URL", "http://127.0.0.1:1235/v1/chat/completions")
DEV = os.environ.get("BENCH_DEV", "/sys/bus/pci/devices/0001:01:00.0")
HWMON = DEV + "/hwmon/hwmon*/temp1_input"

# (id, ctx served, prompt ladder in approximate tokens). Cap the ladder by the
# preset's own ctx-size: a point that overflows measures nothing but a 400.
MODELS = json.loads(os.environ["BENCH_MODELS"]) if os.environ.get("BENCH_MODELS") else [
    ("qwen3-0.6b",             4096,  [600, 2000]),
    ("lfm2.5-1.2b-instruct",   8192,  [1000, 3000, 6000]),
    ("qwen3-4b-instruct-2507", 16384, [1000, 3000, 6000]),
    ("lfm2.5-8b-a1b",          8192,  [1000, 3000, 6000]),
    ("granite-4.0-h-tiny",     65536, [1000, 3000, 6000, 12000]),
]

FILLER = ("La historia del Mediterraneo esta llena de puertos, rutas y conflictos. "
          "Cada ciudad costera desarrollo su propia tradicion marinera y comercial, "
          "y con ella un dialecto, una moneda y una forma de mirar el mar. ")

TOOLS = [
    {"type": "function", "function": {
        "name": "get_weather", "description": "Current weather for a city",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                       "required": ["city"]}}},
    {"type": "function", "function": {
        "name": "get_time", "description": "Current time for a city",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                       "required": ["city"]}}},
]


def tele():
    """(temperature C, VRAM MB) or (nan, -1) when the paths do not exist."""
    t, vram = float("nan"), -1
    try:
        t = int(open(sorted(glob.glob(HWMON))[0]).read().strip()) / 1000
    except Exception:
        pass
    try:
        vram = int(open(DEV + "/mem_info_vram_used").read().strip()) // 1048576
    except Exception:
        pass
    return t, vram


def sclk():
    try:
        return [l.split()[0] + l.split()[1] for l in open(DEV + "/pp_dpm_sclk") if "*" in l][0]
    except Exception:
        return "?"


def device_present():
    # No DEV configured => nothing to watch; never abort.
    return True if DEV == "" else bool(glob.glob(DEV + "/pp_dpm_sclk"))


def texto(ntok, nonce):
    reps = max(1, int(ntok * 3.6 / len(FILLER)))
    return ("[%s] Summarise the text in one sentence, then list 5 key ideas:\n"
            % nonce) + FILLER * reps


def post(body, timeout):
    req = urllib.request.Request(URL, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as f:
        return json.loads(f.read()), time.time() - t0


def call(model, messages, max_tokens, timeout=900, extra=None):
    body = {"model": model, "messages": messages, "max_tokens": max_tokens,
            "temperature": 0, "stream": False}
    if extra:
        body.update(extra)
    return post(body, timeout)


def main(out_path):
    results = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "url": URL,
               "sclk": sclk(), "models": {}, "errors": []}
    for mid, nctx, ladder in MODELS:
        m = {"id": mid, "n_ctx": nctx, "ladder": [], "tool_call": None}
        print("\n=== %s (ctx %d) ===" % (mid, nctx), flush=True)

        # 1) cold load: first request to this name after the previous eviction
        try:
            _, w = call(mid, [{"role": "user",
                               "content": "[cold%d] say ok" % int(time.time())}], 8)
            m["cold_load_s"], m["cold_ok"] = round(w, 1), True
            print("  cold load + 1st token: %.1fs" % w, flush=True)
        except Exception as e:
            m["cold_ok"], m["cold_err"] = False, str(e)[:200]
            print("  LOAD FAILED: %s" % e, flush=True)
            results["models"][mid] = m
            if not device_present():
                results["errors"].append("device off the bus after %s" % mid)
                break
            continue

        # 2) pure decode (short window, long generation)
        try:
            d, w = call(mid, [{"role": "user", "content":
                               "[tg%d] Write a continuous 200-word essay about Phoenician "
                               "navigation in the Mediterranean, no lists." % int(time.time())}],
                        256)
            tm = d.get("timings", {})
            m["decode"] = {"gen_tok": d.get("usage", {}).get("completion_tokens"),
                           "tg": round(tm.get("predicted_per_second") or 0, 2),
                           "ms_per_tok": round(1000 / (tm.get("predicted_per_second") or 1), 1),
                           "wall_s": round(w, 1),
                           "finish": d.get("choices", [{}])[0].get("finish_reason")}
            print("  decode: %s tok/s (%s tok, %s)" % (m["decode"]["tg"],
                  m["decode"]["gen_tok"], m["decode"]["finish"]), flush=True)
        except Exception as e:
            m["decode"] = {"error": str(e)[:200]}
            print("  decode FAILED: %s" % e, flush=True)

        # 3) prefill ladder
        for ntok in ladder:
            nonce = "pp%d-%d" % (ntok, int(time.time()))
            try:
                d, w = call(mid, [{"role": "user", "content": texto(ntok, nonce)}], 96)
                tm, u = d.get("timings", {}), d.get("usage", {})
                t, vram = tele()
                row = {"target_tok": ntok, "prompt_tok": u.get("prompt_tokens"),
                       "pp": round(tm.get("prompt_per_second") or 0, 2),
                       "tg": round(tm.get("predicted_per_second") or 0, 2),
                       "ttft_s": round((tm.get("prompt_ms") or 0) / 1000, 2),
                       "wall_s": round(w, 1), "temp_c": round(t, 1), "vram_mb": vram}
                m["ladder"].append(row)
                print("  prefill %5d tok: pp=%6.1f ttft=%6.1fs tg=%5.1f wall=%6.1fs "
                      "temp=%.0fC vram=%dMB" % (row["prompt_tok"], row["pp"], row["ttft_s"],
                                                row["tg"], row["wall_s"], t, vram), flush=True)
            except Exception as e:
                det = ""
                if isinstance(e, urllib.error.HTTPError):
                    det = " HTTP%d %s" % (e.code, e.read().decode()[:150].replace("\n", " "))
                m["ladder"].append({"target_tok": ntok, "error": str(e)[:150] + det})
                print("  prefill %5d tok FAILED: %s%s" % (ntok, e, det), flush=True)
                if not device_present():
                    results["errors"].append("device off the bus at %s/%d" % (mid, ntok))
                    break

        # 4) one agent turn with tools
        try:
            d, w = call(mid, [
                {"role": "system", "content": "[tc%d] You are an agent. Use the provided "
                 "tools when they are needed; do not answer from memory." % int(time.time())},
                {"role": "user", "content": "What is the weather in Santiago de Compostela "
                 "right now? Look it up with get_weather."}], 256, extra={"tools": TOOLS})
            ch = d.get("choices", [{}])[0]
            tcs = ch.get("message", {}).get("tool_calls") or []
            m["tool_call"] = {"finish": ch.get("finish_reason"),
                              "tool": tcs[0]["function"]["name"] if tcs else None,
                              "args": tcs[0]["function"].get("arguments") if tcs else None,
                              "wall_s": round(w, 1)}
            print("  tool_call: finish=%s tool=%s (%.1fs)" % (
                m["tool_call"]["finish"], m["tool_call"]["tool"], w), flush=True)
        except Exception as e:
            m["tool_call"] = {"error": str(e)[:200]}
            print("  tool_call FAILED: %s" % e, flush=True)

        t, vram = tele()
        m["end_temp_c"], m["end_vram_mb"] = round(t, 1), vram
        results["models"][mid] = m
        if not device_present():
            results["errors"].append("device off the bus after %s" % mid)
            break

    results["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(out_path, "w") as f:
        json.dump(results, f, indent=1)
    print("\nsaved to %s" % out_path, flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/bench-router-presets.json")
