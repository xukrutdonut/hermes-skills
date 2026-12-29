# AMD GPU Runtime Crash — Device Lost from Bus + D-State Lock

## Problem

User reported two Docker Swarm services (`wp-editorial_reviewer`,
`wp-translator`) "stuck" — not processing work. Both route inference
requests through LM Studio (port 1234) to an AMD RX 480 backend node
at 192.168.0.80.

## Diagnostic Chain

1. **Service logs**: wp-editorial_reviewer showed every entry failing
   with "No se pudo generar la versión reelaborada" — the LLM never
   returned a response. wp-translator showed DeepL quota exhausted
   (HTTP 456) AND LLM fallback also not responding.

2. **LLM server health**: `/v1/models` endpoint worked (returned model
   list), but `/v1/chat/completions` requests timed out — connected but
   0 bytes received after 15s. This is the key signature: the API is
   alive enough to list models but cannot do inference.

3. **Process state**: `llama-server-real` (the inference backend) was in
   state **D** (uninterruptible sleep) — blocked on GPU I/O that will
   never complete.

4. **GPU status**: `gpu_busy_percent` = 0, VRAM showed 8.5GB/8.5GB
   (model loaded but GPU dead). `lspci` still showed the GPU. Driver
   `amdgpu` still bound in `/sys/class/drm/card2/device/driver`.

5. **dmesg** revealed the root cause:
   ```
   amdgpu: ring sdma1 timeout, signaled seq=1559, emitted seq=1561
   amdgpu: device lost from bus!
   amdgpu: GPU reset begin!. Source: 1
   amdgpu: GPU reset end with ret = -19
   amdgpu: GPU Recovery Failed: -19
   ```
   Error -19 = -ENODEV. The GPU dropped off the PCIe bus during
   operation, the driver tried to reset it, and the reset itself failed.

6. **Container unkillable**: `docker stop` failed with "did not receive
   an exit event" because the D-state process cannot be killed (not
   even with SIGKILL — it's blocked in kernel I/O).

7. **Load average**: 17.91 on a Raspberry Pi 5 — the D-state process
   was consuming kernel resources.

## Key Distinction from Other GPU Failure Modes

| Failure mode          | When it happens       | Config space | VRAM       | Process state | Fix            |
|-----------------------|-----------------------|--------------|------------|---------------|----------------|
| Warm-boot VRAM bug    | At boot/init          | Normal       | 0xffffffff | No process    | Directed rescan|
| Hot-plug config 0xff  | At hot-plug           | All 0xff     | N/A        | No process    | Cold boot      |
| **Runtime crash**     | **During operation**  | **Normal**   | **Stale**  | **D-state**   | **Host reboot**|

The runtime crash is the only mode where a process is actively stuck
in D state. The GPU was working, then died mid-operation, leaving
processes blocked on I/O to a dead device.

## Diagnostic Commands for This Mode

```bash
# Check if inference endpoint is alive but not generating
curl -s -m 5 http://<gpu-host>:1234/v1/models | python3 -m json.tool
# If this works but chat/completions times out -> backend process stuck

# Check process state — look for D (uninterruptible sleep)
ps aux | grep llama-server
# D or Dl state = blocked on dead GPU I/O

# Check GPU runtime status
cat /sys/class/drm/card*/device/gpu_busy_percent  # 0 = dead
cat /sys/class/drm/card*/device/mem_info_vram_used  # stale high value

# Confirm in dmesg
dmesg | grep -iE 'amdgpu|drm.*timeout|device lost|recovery.*fail' | tail -20

# Try to stop container (will fail if D-state process)
docker stop <container>
# Error: "did not receive an exit event" = D-state process inside
```

## Fix

**Only a host reboot resolves this.** No hot recovery is possible because:

1. The D-state process cannot be killed (SIGKILL doesn't work on
   uninterruptible sleep — it's blocked in kernel I/O on a dead device).
2. The Docker container cannot be stopped (docker waits for the process
   which never exits).
3. The amdgpu driver cannot be reloaded (module is in use by the stuck
   process).
4. The GPU's PCIe config space may look normal but the device is
   electrically non-functional — driver reset already failed (-19).

Before rebooting, check what else runs on the host:
```bash
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}'
uptime  # high load average confirms D-state resource drain
```

Swarm services will auto-restart on other nodes or after reboot.

## LM Studio lmlink Topology (This Homelab)

```
192.168.0.100 (Intel ARC Pro 130T, Docker: lms-openvino-intel)
  - OpenVINO models (local)
  - lmlink-connector -> enroutes to RX480 for [rx480] tagged models
  - Port 1236 -> container internal 1234

192.168.0.80 (AMD RX 480, Docker: lms-amd-node-isolated)
  - llama.cpp backend (Vulkan)
  - Port 1234 (direct)
  - lmlink-connector -> publishes models to Intel ARC node

192.168.0.105 (Swarm manager)
  - wp-editorial_reviewer -> LLM_API_URL=192.168.0.100:1236
  - wp-translator -> LLM_API_URL=192.168.0.80:1234
```

When the RX480 crashes, BOTH nodes' inference breaks because the Intel
ARC node's lmlink routes `[rx480]`-tagged model requests to the dead
backend, and the local OpenVINO model isn't what the services request
by name.

## Pitfall: Model Name Routing

The editorial service requests `qwen2.5-coder-7b-instruct:2` but LM
Studio resolves this to `qwen2.5-coder-7b-instruct [rx480 20.04t-s tool]`
(the remote backend via lmlink), NOT the local OpenVINO
`qwen2.5-coder-7b-instruct-int4-ov`. When the RX480 dies, the local
OpenVINO model is available but never used because the model name
doesn't match. To fall back to local inference, the service's LLM_MODEL
env var must be changed to the OpenVINO model identifier.