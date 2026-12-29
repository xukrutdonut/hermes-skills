# OVMS Intel GPU Service — Health Audit Checklist

Use when asked "what happened to / is X working?" about the OpenVINO
Model Server (Intel Arc) service. Complements
[ovms-deployment.md](ovms-deployment.md) (how to deploy) and
[gpu-cpu-verification.md](gpu-cpu-verification.md) (how to prove the GPU
is doing the work). This file is the end-to-end audit sequence.

Measured against `ia-gpu-intel-openvino` on khazad-dum, 2026-10-02.

## 1. Container and API liveness

```bash
docker inspect ia-gpu-intel-openvino --format \
  'Status={{.State.Status}} Restarts={{.RestartCount}} StartedAt={{.State.StartedAt}} Image={{.Config.Image}}'
docker port ia-gpu-intel-openvino
curl -s -m 15 http://localhost:8006/v1/models -o /dev/null -w 'v1/models HTTP %{http_code}\n'
curl -s -m 15 http://localhost:8006/v2/health/ready -o /dev/null -w 'OVMS ready HTTP %{http_code}\n'
```

Note there is **no Docker healthcheck** on the stock OVMS image, so
`Health=n/a` is expected — do not read it as unhealthy. Use the two HTTP
probes instead.

## 2. Every model AVAILABLE (not just listed)

`/v1/models` lists configured models even if a load failed. The
authoritative per-model state is `/v1/config`, which returns
`state: AVAILABLE` + `error_code: OK` per model:

```bash
curl -s -m 15 http://localhost:8006/v1/config | grep -E '"(state|error_code)"'
```

All 8 models should read `"state": "AVAILABLE"` and `"error_code": "OK"`.

## 3. Errors *since this boot* only

`docker logs` accumulates across restarts, so historical errors look
current. Scope the query to the boot time:

```bash
START=$(docker inspect ia-gpu-intel-openvino --format '{{.State.StartedAt}}')
docker logs --since "$START" ia-gpu-intel-openvino 2>&1 \
  | grep -iE 'error|exception|fail|cl_out' | grep -viE 'reasoning_parser'
```

Empty output = clean boot. Two recurring historical errors that are
benign once fixed (both were resolved and still appear in old logs):
- `CL_OUT_OF_RESOURCES` — old batched-inference crash (see skill pitfalls).
- `JSON schema parse error ... Key: tool_parser` — caused by putting
  `tool_parser` in config.json instead of graph.pbtxt.

## 4. Correct GPU bound (Intel only, never the RX480)

```bash
docker inspect ia-gpu-intel-openvino --format '{{json .HostConfig.Devices}}'
```

Must show `card0`, `renderD129`, `accel0` — and must NOT show `renderD128`
(the AMD RX480). A bare `/dev/dri:/dev/dri` mount violates this on a
dual-GPU host.

## 5. Real inference, warm and measured

Do not judge speed on a cold request. The first call after a restart also
pays GPU compilation. Issue two consecutive calls:

```bash
for i in 1 2; do
  curl -s -m 180 http://localhost:8006/v1/chat/completions \
    -H 'Content-Type: application/json' \
    -d '{"model":"Qwen3-4B-int4-ov","messages":[{"role":"user","content":"Di exactamente: hola"}],"max_tokens":16}' \
    -o /tmp/ov$i.json -w "call $i: HTTP %{http_code} total=%{time_total}s\n"
done
```

Observed: 47s cold → 0.82s warm. A ~15 tok/s figure on
`qwen2.5-7b-instruct-int4-ov` (400 tok in ~26s) is normal for this iGPU.

Then confirm it is GPU-bound with the CPU-idle probe in
[gpu-cpu-verification.md](gpu-cpu-verification.md), or run
[../scripts/verify-inference-device.sh](../scripts/verify-inference-device.sh)
directly.

## 6. OpenWebUI sees the backends

The models list must be reachable *from inside* the open-webui container,
not just from the host:

```bash
docker exec open-webui sh -c 'curl -s -m 15 http://ia-gpu-intel-openvino:8000/v1/models'
docker exec open-webui sh -c 'curl -s -m 15 http://ia-gpu-amd-rx480:1234/v1/models'
```

## Known regression of the OVMS migration: /admin returns 400

The custom-build service exposed a management dashboard at `/admin`
(FastAPI `APIRouter` from `admin_dashboard.py`, documented in
[admin-dashboard.md](admin-dashboard.md)). The OVMS image does not serve
it, so after migrating, `curl http://localhost:8006/admin` returns **HTTP
400**, and the GPU admin panel is gone. The compose comment
`# Panel de administracion GPU en /admin` is then stale.

The migration also drops the bind-mounted `server.py` /
`admin_dashboard.py` / `entrypoint.sh` — those files remain in the repo
but are no longer mounted (`docker inspect ... --format '{{range .Mounts}}'`
shows only the models dir and the ov_cache volume). If the dashboard is
still wanted, it must be run as a separate sidecar; OVMS will not host it.
