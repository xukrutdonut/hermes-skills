# AMD Polaris / RX 480 wedge — cold-boot recovery + safe bench

Session-proven detail for the GPU-wedge class of problem (2026-10-04).

## Wedge signature (only a physical cold boot clears it)
A Polaris (RX 480/470) wedge is unmistakable in the kernel log:
- Onset: `amdgpu 0000:01:00.0: Disabling VM faults because of PRT request!`
  (a plain `vulkaninfo --summary` reconnaissance can trigger it).
- Then a storm of `ring comp_1.x.x / gfx timeout` lines.
- SMU dead: thousands of `failed ret is 65535`; `pp_dpm_sclk` (and the other
  `pp_dpm_*`) empty — the card stops reporting clocks.
- A process inside a container sits in state `D` on the GPU ioctl, so the
  container can neither be stopped nor recreated: Docker answers
  `did not receive an exit event` and the container stays in `Created`.

Recovery: ONLY a physical cold boot. `unbind`/rebind and secondary-bus-reset
(SBR) do NOT revive a hung Polaris — its ATOM BIOS does not re-init. Don't
burn time on them.

## The `GPU recovery disabled.` false positive (cost a full bench cycle)
When `amdgpu.gpu_recovery=0` (a deliberate setting on hosts where a zombie GPU
must not be allowed to take the box down), the driver prints
`amdgpu 0000:01:00.0: GPU recovery disabled.`
twice at INIT. It is NOT a ring timeout and NOT a failed recovery attempt.

Noise vs. real wedge:
- Noise: the line sits among init lines, immediately before
  `hwmgr_sw_init smu backed is polaris10_smu`, at the same second as boot.
  Two occurrences per boot is normal.
- Real wedge: `ring ... timeout`, `Disabling VM faults ... PRT request`, or
  `failed ret is 65535` — none of which appear on a clean boot.

Consequence: any health-check / preflight whose fatal regex matches
`GPU recovery disabled` reports the GPU dirty on EVERY clean boot, so the
"ready" verdict is unreachable by construction. Keep the fatal pattern to
`ring .* timeout` | `Disabling VM faults` (optionally `failed ret is 65535`);
report `GPU recovery disabled` as informational.

## Cold-boot verification (before touching the GPU)
```
journalctl -k -b --no-pager | grep -E 'ring .* timeout|PRT request|failed ret is 65535'
```
Must print nothing. Then confirm `pp_dpm_sclk` is populated and the driver
probe succeeded (SMU responds).

## Safe minimal-load bench protocol
Goal: measure the card without re-triggering the wedge.
1. Preflight (`--check`) → must be READY.
2. Canary: smallest model only, a few seconds. If the canary hangs, STOP —
   do not escalate to the full run.
3. Full bench: few small models, tiny workload
   (e.g. `-p 64 -n 32 -r 1 -b 64 -ub 16 -ngl 99`), one run each, cooldown
   between models.
4. Keep Vulkan submits short (`GGML_VK_MAX_NODES_PER_SUBMIT=1`,
   `GGML_VK_DISABLE_ASYNC=1`) — long submits are a suspected trigger.
5. Post-run integrity: no new `ring ... timeout` / `Page fault`, `devcoredump`
   empty, `sclk` ramps under load and falls back to idle. Record real pp/tg.
6. A ring-timeout-only watchdog (ALLOW_SBR=0) may run alongside: it only
   alerts and never attempts a futile SBR.

HONEST LIMIT — state it, don't hide it: a minimal-load bench does NOT exercise
the sustained-compute failure mode (wedge after ~10-15 min of continuous
decode). Do not report the card as "fully validated". Sustained stress needs
its own harness that aborts on the first ring timeout — a separate task.

## Publishing the built image to the local insecure registry
After `docker compose up -d --build`:
```
docker tag <img>:latest <reg>/<img>:latest
docker tag <img>:latest <reg>/<img>:$(date +%F)
docker push <reg>/<img>:latest && docker push <reg>/<img>:$(date +%F)
```
Verify by read-back, not by the push's exit code: `/v2/<name>/tags/list` lists
the tags, and a manifest HEAD returns 200. The HEAD needs
`Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json`
— without the OCI type you get a misleading 404 on a manifest that exists.

## Harness pitfall
A long `docker compose up -d --build` can be aborted when run in the
foreground (non-zero/blank exit). Run it with `background=true` +
`notify_on_complete=true` and then poll/wait.
