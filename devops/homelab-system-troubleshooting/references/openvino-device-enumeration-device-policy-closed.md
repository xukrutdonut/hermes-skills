# OpenVINO Device Enumeration Pitfall & DevicePolicy=closed Fix

## The Pitfall: OpenVINO Opens ALL GPU Render Nodes

OpenVINO's `ov.Core()` opens ALL `/dev/dri/renderD*` devices during
initialization — even when you explicitly request `device="GPU.0"`
(Intel Arc, renderD129). The process holds every render node open as a
file descriptor, including renderD128 (AMD RX 480) that it never uses
for compute.

This is a critical problem in dual-GPU systems: when the RX 480 hangs
and amdgpu attempts a GPU reset, the kernel must suspend ALL processes
that have renderD128 open. If OpenVINO has it open (even though it's
not using it), the kernel's suspend fails:

```
amdgpu: Failed to suspend process pid 3627
```

The GPU reset cannot complete, and the system hangs — requiring a
manual cold reboot. The OpenVINO process is an innocent bystander: it
didn't cause the crash, but it blocks the recovery.

### Verification

```bash
# After OpenVINO starts with device="GPU.0":
ls -la /proc/<PID>/fd | grep renderD
# Shows BOTH renderD128 AND renderD129 open, even though only GPU.0 is used

fuser /dev/dri/renderD128
# Lists the OpenVINO process — it holds the RX 480's render node
```

## The Fix: System Service with DevicePolicy=closed

Migrate the OpenVINO service from a **user** systemd service (which
inherits the full user session's device access) to a **system** systemd
service with `DevicePolicy=closed` and explicit `DeviceAllow` entries.

`DevicePolicy=closed` makes the cgroup BPF filter deny access to all
devices not explicitly listed in `DeviceAllow`. The OpenVINO process
cannot open renderD128 at all — `ov.Core()` enumeration of that device
fails silently, and the kernel never has to suspend it during a GPU
reset.

### Service file

```ini
# /etc/systemd/system/openvino-embedding.service
[Unit]
Description=OpenVINO Embedding Server (Qwen3 GPU + e5-small NPU)
After=network.target

[Service]
Type=simple
User=arkantu
Group=arkantu
WorkingDirectory=/home/arkantu/produccion/openvino-embedding-server

# DevicePolicy=closed: BPF denies all devices NOT in DeviceAllow
DevicePolicy=closed
DeviceAllow=/dev/dri/renderD129 rw
DeviceAllow=/dev/dri/card2 rw
DeviceAllow=/dev/accel/accel0 rw

# NPU driver lives in a snap — system services don't inherit shell env
Environment="LD_LIBRARY_PATH=/snap/intel-npu-driver/current/usr/lib/x86_64-linux-gnu"
Environment="PATH=/home/arkantu/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/snap/bin"
Environment="PYTHONUNBUFFERED=1"
Environment="HOME=/home/arkantu"

ExecStart=/usr/bin/python3 /home/arkantu/produccion/openvino-embedding-server/serve.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

### Verification after migration

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now openvino-embedding.service

# Wait for models to load, then check file descriptors:
ls -la /proc/$(pgrep -f openvino-embedding)/fd | grep -E "dri|render|accel"
# Should show: renderD129 (Intel Arc), accel0 (NPU)
# Should NOT show: renderD128 (RX 480)

fuser /dev/dri/renderD128
# Should NOT list the openvino-embedding process

# Verify embedding endpoint works:
curl -s http://localhost:8013/v1/embeddings \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen3-embedding","input":"test"}' | python3 -m json.tool
```

## NPU LD_LIBRARY_PATH Requirement for System Services

A user systemd service inherits the user's shell environment, including
`LD_LIBRARY_PATH` set by `.bashrc` (which sources the snap's NPU driver
libraries). A **system** service does NOT inherit this — it gets a
minimal environment. Without `LD_LIBRARY_PATH` pointing to the snap's
NPU driver libraries, the NPU plugin fails to load with:

```
libopenvino_intel_npu_compiler_loader.so: cannot open shared object file
```

**Fix**: explicitly set in the service file:
```ini
Environment="LD_LIBRARY_PATH=/snap/intel-npu-driver/current/usr/lib/x86_64-linux-gnu"
```

## e5-small-npu Static Shape Issue (Pre-existing, Not Fixed)

The NPU plugin uses static shapes. The e5-small-npu model was compiled
with a fixed input shape that requires padding to 512 tokens. Short
inputs produce a shape mismatch error:

```
Error: the shape of input ... is not equal to the shape in the compiled model
```

This is a model-compilation issue, not a device or service issue.
qwen3-embedding (GPU Intel Arc) works correctly with dynamic shapes.
To fix e5-small-npu, the model needs to be recompiled with dynamic
input shapes or the serving code needs to pad inputs to 512 tokens.

## Why This Matters for the GPU Reset Problem

Before this fix, the recovery chain was:

1. RX 480 ring timeout → amdgpu GPU reset begins
2. Kernel tries to suspend all processes with renderD128 open
3. OpenVINO process has renderD128 open (but doesn't use it)
4. `Failed to suspend process` → GPU reset cannot complete
5. System hangs → manual cold reboot required

After this fix:

1. RX 480 ring timeout → amdgpu GPU reset begins
2. Kernel tries to suspend all processes with renderD128 open
3. OpenVINO process does NOT have renderD128 open (DevicePolicy=closed)
4. Only the LM Studio container (the actual culprit) has renderD128
5. Kernel suspends/kills the container, GPU reset completes
6. Watchdog restarts the container → system recovers without reboot

## Key Lessons

1. **OpenVINO opens ALL render nodes** during `ov.Core()` initialization,
   not just the one specified in `device="GPU.0"`. This is a library
   behavior, not a configuration option.
2. **DevicePolicy=closed** is the correct systemd mechanism to prevent
   a service from opening devices it shouldn't. It uses cgroup BPF —
   the kernel denies the `open()` syscall, so the process never gets
   a file descriptor.
3. **System services don't inherit shell environment**. If your service
   depends on `LD_LIBRARY_PATH` from `.bashrc` or a snap, you must set
   it explicitly in the `[Service]` section.
4. **DevicePolicy=closed is defense-in-depth**, not a replacement for
   the watchdog's host-PID kill order. Both layers should be in place:
   the watchdog kills processes that slipped through, DevicePolicy
   prevents them from being there in the first place.