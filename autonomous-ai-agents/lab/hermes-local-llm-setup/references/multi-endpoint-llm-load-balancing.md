# Multi-Endpoint LLM Load Balancing Across Heterogeneous GPUs

Distribute LLM inference work across multiple GPU servers (OpenVINO Intel Arc +
AMD RX480 Vulkan) using a round-robin endpoint list with parallel workers.
Prevents any single GPU from saturating while maximizing aggregate throughput.

## Architecture

```
Application container (Swarm, .105)
├── editorial_reviewer.py  (6 workers, round-robin)
├── translator.py          (6 workers, round-robin)
│
├── Endpoint 1: OpenVINO Intel Arc (.100:1236)  — faster, larger ctx
└── Endpoint 2: RX480 Vulkan (.80:1234)        — slower, 8GB VRAM limit
```

Both endpoints expose the OpenAI-compatible `/v1/chat/completions` API.
The application round-robins requests across endpoints, distributing load
so neither GPU saturates.

## Configuration Pattern

### Environment variables (Swarm stack YAML)

```yaml
environment:
  - LLM_ENDPOINTS_JSON=[{"name":"Intel-ARC","url":"http://192.168.0.100:1236/v1","model":"qwen3-8b"},{"name":"RX480","url":"http://192.168.0.80:1234/v1","model":"ministral-8b-instruct-2410"}]
  - LLM_WORKERS=6
  - LLM_TIMEOUT=360
```

### Application code pattern (Python)

```python
import json, itertools

LLM_ENDPOINTS = json.loads(os.getenv("LLM_ENDPOINTS_JSON", "[]"))
endpoint_cycle = itertools.cycle(LLM_ENDPOINTS)

def llm_chat(messages, max_tokens=4096):
    endpoint = next(endpoint_cycle)
    # round-robin: each call picks the next endpoint
    resp = requests.post(
        f"{endpoint['url']}/chat/completions",
        json={"model": endpoint["model"], "messages": messages, "max_tokens": max_tokens},
        timeout=LLM_TIMEOUT
    )
    return resp.json()["choices"][0]["message"]["content"]
```

With `LLM_WORKERS=6` (ThreadPoolExecutor), 6 requests fly in parallel, each
hitting the next endpoint in the rotation. On 2 endpoints with 6 workers,
each GPU handles ~3 concurrent requests.

## OpenVINO Entrypoint --parallel Override Fix

### Problem

The OpenVINO SYCL container (`lms-openvino-intel`) has an `entrypoint.sh`
wrapper that constructs llama-server args. A line hard-coded parallel to 1:

```sh
ARGS+=("--parallel" "1")   # OVERWRITES whatever LM Studio configured
```

LM Studio desktop shows `PARALLEL=4` in its UI, but the actual llama-server
process inside the container runs with `--parallel 1`. This means only 1
request is processed at a time, regardless of LM Studio's setting.

### Diagnosis

```bash
# Check what the container actually runs
docker exec lms-openvino-intel ps aux | grep llama-server
# Look for --parallel value in the command line

# Or check via lms CLI
docker exec lms-openvino-intel lms ps
```

### Fix

In `entrypoint.sh`, change the hard-coded parallel to accept a parameter:

```sh
# Before (broken):
ARGS+=("--parallel" "1")

# After (fixed):
ARGS+=("--parallel" "${PARALLEL:-1}")  # respects env var or LM Studio config
```

If the entrypoint receives `$2` as the parallel value from LM Studio:

```sh
ARGS+=("--parallel" "$2")
```

After fixing, recreate the container:

```bash
docker compose down && docker compose up -d
# Verify:
docker exec lms-openvino-intel ps aux | grep -- '--parallel'
```

## RX480 VRAM Management (Prevent Cold Reset)

### The Problem

The AMD RX480 has only 8GB VRAM. With `--parallel 4` and `f16` KV cache,
VRAM saturates at 100%, causing the GPU to hang. The only recovery is a
**physical cold reboot** — software resets (`amdgpu.runpm=0`, `gpu_recovery=1`,
`bapm=0` kernel params) do NOT prevent or fix it.

### Prevention: Conservative VRAM Settings

Configure the RX480's llama-server with settings that keep VRAM under ~55%:

```sh
--parallel 2           # max 2 concurrent requests (NOT 4)
--cache-type-k q8_0    # 8-bit KV cache (half the VRAM of f16)
--cache-type-v q8_0
--ctx-size 4096        # small context (8GB can't handle 32K with parallel)
```

### Result

| Setting | f16 cache | q8_0 cache |
|---------|-----------|------------|
| parallel 4 | 8.0 GB (100%) — HANG | 6.5 GB (81%) — risky |
| parallel 2 | 6.0 GB (75%) — risky | 4.1 GB (51%) — safe |
| parallel 1 | 4.5 GB (56%) — safe | 3.2 GB (40%) — very safe |

**Safe configuration: parallel 2 + q8_0 cache = 4.1/8 GB (51%)** — leaves
headroom for transient spikes without hitting the wall.

### Monitoring VRAM

```bash
# On the RX480 host (.80)
cat /sys/class/drm/card*/device/mem_info_vram_used
# Divide by mem_info_vram_total for percentage
```

If VRAM consistently exceeds 75%, reduce `--parallel` to 1 or switch to q4_0
cache.

## Docker Swarm Image Redeploy (Stale Image)

### Problem

After updating application source code (e.g., adding multi-endpoint support),
`docker service update --force` alone does NOT pull a new image — it
recreates the container with the same image digest. The new code only takes
effect if the image is rebuilt and the service is updated with `--image`.

### Procedure

```bash
# 1. Copy updated source to the build host (swarm manager .105)
scp -o StrictHostKeyChecking=no app.py Dockerfile arkantu@192.168.0.105:/tmp/build/

# 2. Build and push to the private registry
ssh arkantu@192.168.0.105 "cd /tmp/build && docker build -t 192.168.0.101:5555/my-app:latest ."
ssh arkantu@192.168.0.105 "docker push 192.168.0.101:5555/my-app:latest"

# 3. Redeploy with --image to force pulling the new digest
ssh arkantu@192.168.0.105 "docker service update --force --image 192.168.0.101:5555/my-app:latest my-stack_service"

# 4. Verify the new image digest
ssh arkantu@192.168.0.105 "docker service ps my-stack_service --no-trunc | head -3"
# Compare the Image column digest before/after
```

### Verifying the New Container Picked Up Code Changes

```bash
# Get the new container's task ID from service ps
ssh arkantu@192.168.0.105 "docker service ps my-stack_service | head -3"

# Check that container logs show updated behavior
ssh arkantu@192.168.0.105 "docker service logs my-stack_service --since 30s | head -20"
# Look for new log lines that only exist in the updated code

# Pitfall: docker service logs --no-trunc can hang over SSH on large logs.
# Use this instead:
ssh arkantu@192.168.0.105 "docker logs \$(docker ps -q --filter name=service) --tail 25"
```

## DeepL API Quota Exhaustion (HTTP 456)

When the DeepL API key runs out of quota, requests return HTTP 456
(quotExceeded). The translator service has a `USE_LLM=true` fallback that
routes translations through the LLM endpoints instead of DeepL.

Symptoms in logs: `DeepL API error: 456` followed by `Falling back to LLM
translation`.

This is expected behavior — the LLM fallback uses the same multi-endpoint
round-robin. No action needed unless translation quality degrades.

## Multi-Service Endpoint Contention (Silent Failure)

### The Problem

When two or more services share the same LLM endpoint pool, their combined
worker count can exceed the total parallel capacity of the endpoints. Each
endpoint has `--parallel N` slots; if Service A runs 6 workers and Service B
runs 4 workers against 2 endpoints with `--parallel 2` each (4 total slots),
requests queue beyond the timeout window and start failing.

### Symptoms

- Service A (editorial) makes progress, processing entries at normal speed.
- Service B (translator) shows "+0 new strings" every batch despite logging
  successful "translations" — the count_today counter increments but no real
  translations are saved.
- No errors in logs — the LLM calls simply time out silently and the
  fallback returns the original untranslated text.
- `$wpdb->update` (or equivalent) returns 0 affected rows because the
  "translation" equals the existing value (original text), so the DB records
  no change. The service counts this as a successful iteration.

### Root Cause

1. Both services hit the same 2 endpoints with 4-6 workers each.
2. Endpoints process `--parallel 2` requests simultaneously; the rest queue.
3. Queued requests exceed `LLM_TIMEOUT` (e.g. 60s) and time out.
4. The translate function catches the exception and returns `None` or the
   original text.
5. The save function writes the original text as the "translation" — the DB
   already has that value, so 0 rows are affected.
6. The batch counter increments, creating the illusion of progress.

### Diagnosis

```bash
# Check if LLM endpoints are saturated (both GPUs busy)
lms ps  # look for PROCESSINGPROMPT / GENERATING on all endpoints

# Test a direct translation request from the service container
docker exec <translator_container> python3 -c "
import urllib.request, json, time
endpoint = 'http://<gpu-host>:<port>/v1/chat/completions'
payload = json.dumps({
    'model': '<model-name>',
    'messages': [{'role':'system','content':'Translate to French. Output ONLY the translation.'},
                 {'role':'user','content':'El nino presenta fiebre.'}],
    'temperature': 0.1, 'max_tokens': 200
}).encode('utf-8')
t0=time.time()
req = urllib.request.Request(endpoint, data=payload, headers={'Content-Type':'application/json'}, method='POST')
with urllib.request.urlopen(req, timeout=60) as resp:
    data = json.loads(resp.read().decode('utf-8'))
    print('Result:', data['choices'][0]['message']['content'])
print(f'Time: {time.time()-t0:.1f}s')
"
# If this times out while lms ps shows both GPUs busy, the endpoints are saturated.
```

### Fixes (pick one)

1. **Stagger services** — stop one service while the other runs. This is
   the simplest fix for limited GPU pools.
2. **Increase LLM_TIMEOUT** — set the translator's timeout to 360s (matching
   the editorial service) so queued requests don't time out while waiting
   for a slot.
3. **Reduce total workers** — the sum of workers across ALL services sharing
   the endpoints should not exceed `sum(endpoints * parallel_per_endpoint)`.
   For 2 endpoints x parallel 2 = 4 total slots, use 2 workers per service
   (4 total), not 6+4=10.
4. **Add a third endpoint** — if available, add another GPU to the pool to
   increase aggregate parallel capacity.

### Preventive Rule

```
total_workers(all services) <= sum(endpoints * parallel_per_endpoint)
```

For 2 endpoints with --parallel 2 each: max 4 concurrent workers total
across all services. Exceeding this causes silent timeout cascades.

### Session Reference (2026-09-03)

Services: wp-editorial-assistant (4 workers, LLM_TIMEOUT=360) and
wp-multilingual-translator (4 workers, LLM_TIMEOUT=60) on .105,
sharing Intel ARC (.100:1236, parallel 4) + RX480 (.80:1234, parallel 4).
The editorial service processed 120/279 entries successfully. The translator
showed +0 new strings per batch because its 60s timeout was too short
when both services competed for GPU time. The translator's `translate_llm`
+ `verify_and_correct_translation` pattern makes 2 LLM calls per string,
doubling the load and making timeouts even more likely.

## Concurrency Verification

To confirm parallel processing is actually working (not just configured):

```bash
# Send 4 concurrent requests and check timing
for i in 1 2 3 4; do
  curl -s -w "%{time_total}s\n" -o /dev/null \
    http://192.168.0.100:1236/v1/chat/completions \
    -H "Content-Type: application/json" \
    -d '{"model":"qwen3-8b","messages":[{"role":"user","content":"Say OK"}],"max_tokens":5}' &
done
wait
```

If parallel works: all 4 complete in ~3-4s (simultaneous).
If broken (parallel=1): they complete sequentially, total ~12-16s.