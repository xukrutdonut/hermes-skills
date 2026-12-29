# amdgpu / RX480 wedges during LLM inference — triage playbook

Applies to AMD Polaris (RX480/580) + amdgpu running local inference
(LLM Studio / llama.cpp Vulkan / llama-bench) in a container. Two very
different failure classes look identical to the user ("la GPU se ha caído"):

## Class A — hard wedge of the SMU (real GPU death)
Signature, in this order:

1. `amdgpu 0000:01:00.0: Disabling VM faults because of PRT request!`
   (userspace asked for sparse/PRT allocations, typically a model load or
   a large context allocation).
2. Then an unbroken flood, one line every ~3 s, until the next reboot:
   `amdgpu: SMU: last message was failed ret is 65535` (boot -1 measured
   2 438 lines over 09:18→10:50; the flood stops exactly at the reboot).
3. **No** `ring timeout`, `GPU reset`, `VM_L2_PROTECTION_FAULT` in the log:
   this is the SMU mailbox dying, not a ring hang — so `amdgpu.gpu_recovery`
   settings are irrelevant.
4. Recovery: cold reboot. SBR / FLR does NOT bring back an ATOM-BIOS-hung
   Polaris (matches the host's `gpu-watchdog` v5.8 with ALLOW_SBR=0, alert only).

Consequence: the inference process never returns, the bench/session hangs,
and the app container may sit "healthy" while the GPU is dead.

## Class B — LLM service failure (GPU is fine)
Signatures:

- Container log (`/tmp/llmster.log` in LM Studio containers):
  `Failed to load model X. Error: Engine protocol startup was aborted.`,
  `Error: Instance does not exist.`,
  `Engine protocol predict request failed: fetch failed`, `Channel Error`,
  client `ECONNRESET`.
- Kernel burst, seconds after a `docker restart`: hundreds of
  `amdgpu: failed to clear page tables on GEM object close (-512)` and
  `leaking bo va (-512)` (531 lines in one second at 12:10:37). -512 =
  ERESTARTSYS: BO teardown interrupted because the process was SIGKILLed
  while the GPU VM was still being updated. It is a *consequence* of the
  restart, not proof of a wedge.
- Root cause seen here: `/tmp/llama-server-wrapper.log` launched
  `llama-server.real` **in parallel** (PIDs 401, 438, 483 alive at once; the
  `Instancia activa detectada (PIDs: N). Terminando...` guard only fired on
  some invocations). Two models sized for 8 GB + `-c 32768`/`-c 8192` →
  VRAM oversubscription → load aborts. Fix the wrapper's pid/lock detection;
  keep exactly one model loaded; use ctx 8192 per model on an 8 GB card.

## Triage commands (read-only)
```bash
journalctl --list-boots                      # which boot was when
journalctl -b -1 -o short-iso | grep -B1 "failed ret is 65535" | grep '^2026' # flood window
grep -a 65535 /var/log/kern.log | awk -F'T' '{print $2}' | cut -d: -f1-2 | uniq -c  # flood per hour
grep -a "PRT request\|65535" /var/log/kern.log | head   # PRT precedes the flood
dmesg -T | grep -c "GEM object close (-512)"            # teardown-failure burst
cat /sys/class/drm/cardN/device/mem_info_vram_used      # VRAM in use right now
```
Container side:
```bash
docker port <ctr>                                       # host:container port mapping
docker exec <ctr> date; docker exec <ctr> sh -c 'tail -30 /tmp/llmster.log'
docker exec <ctr> sh -c 'grep -c "[l]lama-server.real" <<<"$(ps -eo args)"'   # >1 ⇒ duplicate instances
docker inspect <ctr> --format '{{json .State}}'         # Created/Started/Finished/ExitCode/RestartCount
```

## Pitfalls learned the hard way
- **Do not trust `journalctl -b 0 | grep -c 65535`.** The sudo audit records
  your own `grep … 65535` command lines into the journal, so a *clean* boot
  reports 4–6 hits. Cross-check timestamps against `/var/log/kern.log` and
  require the `SMU: last message was failed ret is 65535` string.
- **Clock skew trap.** Container TZ can be UTC while the host is CEST, so a
  container-log `[09:14:00]` is host `11:14` and a log file mtime of `11:16`
  looks impossible. Resolve with `docker exec <ctr> date` and `/proc/uptime`;
  always state which boot a log belongs to.
- **Distinguish crash-loops from the GPU.** `docker ps` flags with
  `restartCount` 80+ and `exitCode` 1/3 were an unrelated stack
  (`genomic-stack_reev`); the LLM container showed `ExitCode=0`,
  `RestartCount=0` and a ~0.1 s Finished→Started gap = manual/compose restart,
  which is the tell for "someone restarted it" vs "the policy restarted it".
- `docker events --since <past>` returns nothing for events older than the
  daemon's in-memory window — use `journalctl` (dockerd `sbJoin` lines mark
  container joins) plus `docker inspect` timestamps instead.
- A GPU that answers `mem_info_vram_used` / loads a model is **not** wedged:
  check Class A strings first before declaring the card dead.