# Inference Runaway Prevention (GPU keeps burning after a freeze)

When a headless host serves local LLM inference (ninfer, OVMS, llama.cpp,
vLLM) on a discrete GPU, a generated request whose client disappears can keep
**the GPU at full TXV indefinitely**: the engine has no wall-clock bound on an
in-flight generation, only an abort on client disconnect. The symptom chain
is unmistakable — host appears hung, fan pegged to 100 %, GPU at high util
with no active connection, CPU thermal-throttle lines in the journal.

A hardware watchdog that stayed armed for hours without firing is the tell
that the kernel is fine and the fault is the runaway (see the SKILL.md rule
"watchdog timing discriminates the hang class"). The fan at 100 % on telemetry
loss is CORRECT failsafe behavior (it protects the card) — do not "fix" it.

## Protection layers (apply all that are available)

### 1. Make the engine release the GPU when idle
Prefer the engine's native idle-unload over leaving a model resident. For
ninfer (llama.cpp-style INI presets) this is a per-model / global key, surfaced
as the CLI flag `--unload-idle-seconds N`:

```ini
[*]
unload-idle-seconds = 300   ; model unloads after 5 min without requests
```

First generation after an idle unload pays model load time (~45-70 s on a
35B-A3B) — document that in the service so it is not misread as a hang. If the
engine supports suspend (`--model-suspend` / `--sleep-idle-seconds`), prefer
it over unload when resume is fast.

### 2. Bound the pending queue (but know its limit)
`pending_timeout_ms` (ninfer `--pending-timeout-ms`, default 600000 = 10 min)
expires requests still WAITING in the FIFO before they start — it does NOT bound
a generation already running. Do not rely on it as a cutoff for in-flight work.
`default-max-tokens` caps output length, which bounds a healthy generation but
not one stalled in decode with no client.

### 3. Watchdog-kill an orphaned generation (belt-and-suspenders)
When the engine aborts only on client disconnect, anything that wedges the
client (proxy timeout, LiteLLM hop) leaves the GPU busy with no TCP peer.
Add a host-side periodic check: if the GPU shows util > 0 but there is no
active connection to the inference port, kill the engine process (it will
restart on the next request). Concretely for ninfer-serve on :8090:

```bash
# every 60 s via a systemd timer or cron: kill if busy but no client
X=$(curl -s http://127.0.0.1:9101/... | jq '.util');  # GPU util via telemetry
CONN=$(ss -tn state established '( sport = :8090 )' | wc -l)
[ "${X:-0}" -gt 0 ] && [ "$CONN" -eq 0 ] && \
  systemctl restart ninfer-serve   # or kill the engine binary
```

Implementation pitfall (tested live): parse `ss` output by FIELD INDEX, it
is not stable across flag combos. With plain `ss -tn state established`
the "local address:port" is field **3**; with `ss -tnH` (headerless) it is
field **2** (Recv-Q=0 Send-Q=1 Local=2 Peer=3). Grab the port by splitting
each of the local and peer columns on the last `:` and comparing, count both
so a NAT'd/loopback peer still matches, and validate against a live
`ss -tnH ... | grep ':8090'` line — a wrong index returns 0 connections and
the watchdog falsely restarts a legitimate in-flight generation. Test the
streak trigger by monkeypatching `gpu_util`/`established_to` and sweeping
counter ticks; never force-restart ninfer under a real live load just to
test (it drops a legitimate request).

## Applying the fix: config changes take effect only on engine restart
An INI/preset or CLI-flag change (e.g. adding `unload-idle-seconds`) does NOT
reach a running engine until it restarts — a `Type=oneshot RemainAfterExit`
service keeps serving the old argv after you edit its preset file. Before
forcing `systemctl restart` to apply it, check for live connections to the
inference port (`ss -tn state established '( sport = :8090 )'`); restarting
mid-generation drops a legitimate in-flight request. Either apply the change
during an idle window or document that the deposit lands on the next natural
restart (reboot, watchdog clear, crash), so the first generation after it
pays model load time and is not misread as a hang.

## Engine-specific notes

- ninfer-serve flags live in the router INI preset, not the engine binary;
  the runaway fix belongs in that INI.
- OVMS (`openvino/model_server`) segfaulting in `libopenvino.so` under load is a
  separate incident from a runaway but shares the symptom of a GPU left busy —
  check the container's own logs, not just nvidia-smi.

## Attribute GPU load to the right card before diagnosing
A host with several accelerators can mislead: a workload pegged to the Intel
iGPU binds `/dev/dri/...` and `accel0`, a V100 workload binds the nvidia
driver. Before concluding "the GPU is burning", resolve which card a process
actually uses from the container's device bindings
(`docker inspect --format '{{.HostConfig.DeviceRequests}} {{.HostConfig.Devices}}' <c>`)
or the process's GPU affinity (`nvidia-smi --query-compute-apps=`). Two
engines responding to unrelated symptom reports on the same host is not a
single runaway — triage each workload against its own device and its own
container log.

## Pitfall
A fan controller that scales to 100 % on telemetry loss is doing its job. The
moment you treat fan-at-100 % as the defect, you either disable the failsafe
or chase the wrong component. The defect is the engine holding the GPU busy;
fix the engine or kill its orphaned process.
