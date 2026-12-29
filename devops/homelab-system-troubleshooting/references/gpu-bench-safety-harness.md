# Safe benchmarking of a wedge-prone GPU inside Docker

Pattern for re-measuring a GPU that has already crashed at least once
(validated on an AMD Polaris / RX 480 under Vulkan/RADV) **without**
re-wedging it. The point is not "a benchmark script" but a loader/unloader
with structural guards, plus honest detection of the wedged state.

## Why the guards exist

- Polaris + RADV under **sustained** compute hits a command-ring timeout;
  with amdgpu recovery disabled the device never comes back and stays
  wedged until a physical cold boot.
- The wedge trigger seen in practice: running `vulkaninfo`, which makes the
  driver print `Disabling VM faults because of PRT request!` and then loops
  `ring comp_*/gfx timeout` while `failed ret is 65535` spams every ~3 s.
- Concurrency makes it worse: two GPU clients (e.g. a live `llama-server`
  plus a bench) is a reliable way to crash it.

## Hard rules

1. **Never run `vulkaninfo` on a machine with a known-bad Polaris.** It is a
   wedge trigger, not a diagnostic.
2. **One GPU client at a time.** Unload/serve-stop the inference server
   before benching; never bench while the endpoint is serving.
3. **Never sustain compute.** Short bursts only, then release the device.
4. Recovery notes: `unbind` / secondary bus reset (SBR) do **not**
   reinitialize this class of card (ATOM BIOS does not re-init after SBR) —
   a **physical cold boot** is the only fix. Do not burn time on remote
   recovery attempts.

## Detecting the wedged state (host, no root needed)

`journalctl -k -b` works unprivileged when the user is in the `adm` group;
`dmesg` typically does not. Inside a container, neither `dmesg` nor
`/dev/kmsg` is usable — run the preflight on the **host**.

Dirty signals used as the harness gate:

- **ring timeouts > 0 in the current boot** (the primary, verified gate).
- `Disabling VM faults because of PRT request!` present in the kernel log.
- SMU dead: `failed ret is 65535` repeating, and the active `pp_dpm_sclk`
  entry is **empty**.
- Container-side sysfs sanity read: `mem_info_vram_used` and
  `pp_dpm_sclk` (safe DRM sysfs reads) plus PCI ids.

Metric traps:

- sysfs `gpu_busy_percent` reads a **false 0%** on Polaris under Vulkan
  compute (it follows the gfx ring, not the RADV compute rings). Do not
  report it as utilization.
- `radeontop` is only meaningful on a **healthy** GPU; once the SMU is
  dead it returns garbage (e.g. a 7158 GHz clock).
- hwmon/power reads go through the SMU and can themselves time out or
  spam the log while wedged — read telemetry once, opt-in, never in a
  polling loop.

## Ops consequence: the container cannot be stopped while wedged

A process inside the container that is stuck in **D state** on the wedged
GPU makes `docker stop` / `docker rm -f` / `docker compose up` hang and
fail with `tried to kill container, but did not receive an exit event`.
The kernel threads (`kworker/*+ttm`) stay in D, so containerd never sees
the namespace drain.

Therefore: **image/volume/config changes land at the next cold boot**, not
immediately. Plan the deliverable as "staged + verified, applied at cold
boot" and say so plainly instead of claiming the running container was
updated.

- Apply config drift with `docker compose up -d <service>` — it recreates
  the container when volumes/image changed. A bare `docker start` keeps the
  stale container and the new mounts never appear.
- Before recreating, confirm where persistent state lives. Named volumes
  survive recreate (e.g. `lms_amd_profile:/root/.lmstudio` holds the LM
  Studio runtime and the Vulkan backend), bind mounts obviously do too; a
  writable-layer path would be destroyed.

## Harness design (the actual guarantees)

Wrap the bench in a loader/unloader that makes re-wedging structurally
unlikely and aborts fast:

- **Exclusive lock** (`flock` on a lockfile) — two benches can never
  overlap, on the host or across containers sharing the same mount.
- **Device free check** — refuse to start if `llama-server` is running;
  unload all models (`lms unload --all` or equivalent) before and after.
- **Canary probe** — smallest model, minimal load, first. If the canary
  does not answer, abort without touching the bigger ones.
- **Minimal load per model**: one model at a time, `-r 1`, short prompt
  (`-p 64 -n 32`), small batches (`-b 64 -ub 16`). Seconds of compute, not
  minutes — orders of magnitude below the sustained-workload threshold that
  triggers the ring timeout.
- **Short submits**: `GGML_VK_MAX_NODES_PER_SUBMIT=1` (plus opt-in
  stability env vars) so no single submission runs long.
- **Hard timeout per model, no retries.** A timeout means "abort", not
  "try again".
- **Watchdog on the wedge signals** — poll `/sys/class/devcoredump` and
  the kernel log (ring timeouts); on first hit, kill and abort.
- **Distinct exit codes**: 0 clean, 1 GPU dirty / preflight refused, 3 the
  process would not die after kill (→ cold boot required).
- **Stop as soon as each run finishes.** Do not chain more work after a
  successful model.

## Deploying and verifying (do all of this before the cold boot)

- Syntax-check every script before shipping: `python3 -m py_compile x.py`,
  `bash -n x.sh`.
- Ship binaries **out** of the git repo if large (~86 MB here). Use a fetch
  script pinned to a release tag and let the launcher call it when the
  binary is missing. Beware: broad `.gitignore` rules like `*.so` / `*.bin`
  will silently strip the shared libraries from a binary directory and
  leave a broken "successful" commit.
- `docker cp` **works from a wedged container** (it is a filesystem copy,
  not an exec) — use it to salvage the bench binary before planning a
  recreate.
- Verify the harness inside the target image without touching the GPU:
  `docker run --rm --entrypoint /opt/bench/<harness>.py <image> --dry-run`
  with the same read-only mounts — confirms interpreter present, binary
  discovered, models enumerated.
- Prove the detector fires: run the preflight (`--check`) against the
  **currently wedged** GPU and confirm it reports SUCIO/dirty with exit 1.
  A detector that has never seen a real wedge is unverified.

## Pitfall: "successful" edits that did not land

An edit/patch call can report success while the file on disk is unchanged.
After patching a script, re-grep for the new token (e.g. `grep -n 'compose
up' bench-run.sh`) before relying on it; if it is missing, re-apply with the
exact current block rather than trusting the first result.
