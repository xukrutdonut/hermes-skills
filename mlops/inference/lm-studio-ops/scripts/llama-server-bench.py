#!/usr/bin/env python3
"""Benchmark LM Studio's own llama-server runtime, sampling GPU clocks mid-request.

Answers two questions at once: does this bundled CUDA/Vulkan runtime actually
run on the card (layers offloaded, VRAM held), and is the card thermally capped
(clocks pinned at the idle floor while utilisation is high)?

Usage:
  python3 llama-server-bench.py \
      --runtime ~/.lmstudio/extensions/backends/llama.cpp-linux-x86_64-nvidia-cuda-avx2-2.71.0 \
      --model  ~/.lmstudio/models/qwen/qwen2.5-0.5b-instruct/qwen2.5-0.5b-instruct-q4_k_m.gguf \
      --ngls 99 0

--ngls 99 0 gives the GPU number next to the CPU-only number in one run; the
ratio is the only honest measure of whether offload is worth anything.
"""
import argparse
import json
import os
import subprocess
import threading
import time
import urllib.request


def query_gpu(fields):
    try:
        return subprocess.run(
            ['nvidia-smi', f'--query-gpu={fields}', '--format=csv,noheader,nounits'],
            capture_output=True, text=True, timeout=10).stdout.strip().replace('\n', ' / ')
    except Exception as exc:  # noqa: BLE001
        return f'nvidia-smi failed: {exc}'


def wait_health(port, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=1)
            return True
        except Exception:
            time.sleep(1)
    return False


def bench(args, ngl, port):
    vendor = os.path.expanduser('~/.lmstudio/extensions/backends/vendor/linux-llama-cuda-vendor-v1')
    env = dict(os.environ, LD_LIBRARY_PATH=f'{args.runtime}:{vendor}')
    log = open(f'/tmp/llama-bench-ngl{ngl}.log', 'w')
    proc = subprocess.Popen(
        [f'{args.runtime}/llama-server', '-m', args.model, '-ngl', str(ngl),
         '-c', str(args.ctx), '--port', str(port)],
        stdout=log, stderr=subprocess.STDOUT, env=env)
    samples, stop = [], threading.Event()

    def sampler():
        while not stop.is_set():
            samples.append(query_gpu('clocks.sm,temperature.gpu,power.draw,utilization.gpu'))
            stop.wait(0.5)

    try:
        if not wait_health(port):
            print(f'ngl={ngl}: server never became healthy; see /tmp/llama-bench-ngl{ngl}.log')
            return
        thread = threading.Thread(target=sampler, daemon=True)
        thread.start()
        body = json.dumps({'prompt': 'The ocean is a vast', 'max_tokens': args.tokens,
                           'ignore_eos': True}).encode()
        req = urllib.request.Request(
            f'http://127.0.0.1:{port}/v1/completions', data=body,
            headers={'Content-Type': 'application/json'})
        timings = json.load(urllib.request.urlopen(req, timeout=args.timeout))['timings']
        stop.set()
        thread.join(timeout=5)
        print(f'ngl={ngl:>3}  pp={timings["prompt_per_second"]:7.1f} tok/s  '
              f'tg={timings["predicted_per_second"]:7.1f} tok/s')
        if samples:
            print('   clocks/temp/power/util during request: '
                  + ' | '.join(samples[::max(1, len(samples) // 6)][:6]))
        log.close()
        text = open(f'/tmp/llama-bench-ngl{ngl}.log').read()
        for needle in ('no kernel image', 'CUDA error', 'failed to allocate', 'no usable GPU'):
            hits = [line for line in text.splitlines() if needle in line]
            if hits:
                print(f'   !! {needle}: {hits[0].strip()[:160]}')
    finally:
        stop.set()
        proc.terminate()
        try:
            proc.wait(15)
        except Exception:
            proc.kill()
        time.sleep(2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--runtime', required=True, help='backend dir with llama-server')
    ap.add_argument('--model', required=True, help='probe GGUF (small, e.g. Qwen2.5-0.5B Q4)')
    ap.add_argument('--ngls', nargs='+', type=int, default=[99, 0])
    ap.add_argument('--ctx', type=int, default=4096)
    ap.add_argument('--tokens', type=int, default=512)
    ap.add_argument('--timeout', type=int, default=600)
    ap.add_argument('--port-base', type=int, default=18160)
    args = ap.parse_args()
    args.runtime = os.path.expanduser(args.runtime)
    args.model = os.path.expanduser(args.model)
    print('before:', query_gpu('memory.total,memory.used,memory.free,temperature.gpu'))
    for i, ngl in enumerate(args.ngls):
        bench(args, ngl, args.port_base + i)
    print('after: ', query_gpu('memory.total,memory.used,memory.free,temperature.gpu'))


if __name__ == '__main__':
    main()
