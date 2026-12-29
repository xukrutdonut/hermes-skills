# When a long prefill kills the GPU: context ceiling, cold-cache measurement, hardening

Applies to a GPU served by `llama-server` (Vulkan/ROCm) that dies during PRE-FILL
rather than during generation, and to any node where a single oversized request
can cost a reboot. Complements the VRAM arithmetic in the main skill: here the
budget is fine and the failure is elsewhere.

## Reading the failure chain

1. `ErrorDeviceLost` / `ErrorUnknown` mid-prefill, with prefill throughput sagging
   before it (measured 79 -> 62 -> 52 tok/s across successive points).
2. Then `amdgpu: ttm finalized` and errno `-19` (ENODEV) in dmesg: the driver has
   unbound the device and **the card has left the PCIe bus**. SSH still answers,
   the GPU does not; `/sys/class/drm/card*/device/` disappears.
3. Discriminate with the numbers you already have:
   - If `mem_info_vram_used` showed GBs free at the failure point (measured
     5.22 GB of 8, ~2.7 GB free), **memory is not the cause**. Stop trying KV
     quantizations: `q8_0` at ctx 8192 (3.46 GB resident in idle) failed
     identically to f16. Time spent there is wasted.
   - If every failing point is *cumulative* context rather than one big step,
     the trigger is the total KV occupancy. Chunking the prefill does not avoid
     it — chunking only spreads the same total over more calls.
   - Suspect the link/power path when the device leaves the bus instead of just
     erroring: an x1 OCuLink eGPU, a riser, or a card fed outside spec will drop
     on sustained load while a slot-powered x16 card merely errors.

## Measure the ceiling with a COLD cache (non-negotiable)

`llama-server` keeps the KV inside the process. Consecutive requests with larger
prompts **reuse** it, so a point silently measures nothing: the response reports
`timings.prompt_n` far below your target and `cache_n` equal to the previous
total (observed `prompt_n=820 cache_n=3000` for a 3820-token target).

- Restart the server between points (or run the probes against a separate test
  port / separate instance) so the KV starts empty.
- Read `timings.prompt_n` and `cache_n` from the response body every time. If
  `cache_n` is not what you intended to reuse (0 on a fresh server), discard the
  point instead of recording it.
- The cached-prefix trick is legitimate for throughput tests and poisonous for
  ceiling tests. Same script, opposite requirement.

Measured on an 8 GB RX 480 eGPU over OCuLink x1, Qwen3-4B-Instruct Q4_K_M,
ctx 16384, KV f16, clocks pinned (see below):

| point | mode | result |
|---|---|---|
| 3010 | direct | OK, 77 tok/s prefill |
| 3820 | direct | OK, 75.6 tok/s prefill |
| 4720 | chunked 2800+720, tail 1200 | OK, 62 tok/s prefill, 7.3 tok/s decode |
| ~5600 | accumulated, warm cache | `HTTP 0` — server hung with the device lost; only a restart recovered it |
| 6309 | chunked, cold cache | `HTTP 500`, device lost |
| 8399 | 3rd chunk of a 12010 prompt | device lost |
| 7510 | direct, ctx 8192, KV q8_0 | card off the bus (`ttm finalized`, `-19`) |

The ceiling **moves with how full the KV already is**: the same 7510 prompt died
at 5599 with a warm cache and survived to 6309 with a cold one. Any rule phrased
in "tokens of this request" is therefore wrong; the ceiling must be applied to
the accumulated context.

## Enforce the ceiling in a proxy, with two thresholds

Put a small HTTP proxy in front of the server when the client cannot be trusted
to bound its prompt (chat frontends resend full history):

- **soft threshold** (measured reliable point, e.g. 3800): chunk the prefill into
  pieces with a tail large enough to trigger generation.
- **hard threshold** (e.g. 5000): **reject with HTTP 400** and a machine-readable
  body (`{"type": "prefill_ceiling_error", "n_prompt_tokens": N,
  "n_hard_max": M}`). Do not truncate silently and do not keep chunking past it —
  crossing it costs a node reboot, so refusing is the cheap outcome.
- Log the effective `max`/`hard_max`/`chunk`/`tail`/`ctx` at startup: that log line
  is the only proof of what the running process is enforcing.

## Make the node survive the next bad request

- **Pin the clocks, not just the power profile.** `power_dpm_force_performance_level
  = manual`, then `pp_dpm_sclk` index 0 (lowest, e.g. 300 MHz) and `pp_dpm_mclk`
  index 1. Prefill is VRAM-bandwidth-bound, so the fastest sclk buys little
  (measured 156 vs 77 tok/s) while `auto` (1114 MHz) dies on the first chunk. On a
  x1 link it also removes the power/link spikes.
- **Masks do not survive a GPU reset.** PCI re-enumeration returns the card to
  `auto`, which is exactly the state that kills it. Use an oneshot unit that pins
  them, declare `Requires=` **and** `After=` on the model server's unit so it can
  never start at default clocks, and add a short-interval watcher that re-applies
  when the DPM state drifts (log the re-application).
- **A `/health` timeout during a long prefill means BUSY, not dead.** Restarting
  on timeout kills legitimate work. Count only connection-refused or 5xx as
  failures, and add a separate stuck-timeout (e.g. 1800 s) so a genuinely wedged
  server is still recycled.
- **`--models-max 1`.** Two resident models on an 8 GB card is a self-inflicted
  OOM that looks like a driver bug.

## Recovery when the card is already off the bus

- Symptoms: `systemctl start`/`ssh` return exit 255 with empty output, `lspci` no
  longer lists the card, dmesg has `amdgpu: ttm finalized` + `-19`.
- A PCI rescan only makes it reappear temporarily; **reboot** is the durable fix.
- Schedule the reboot detached (`nohup sh -c "sleep 2; systemctl reboot")`) because
  the SSH channel dies with it, then verify with `uptime` — a reboot request can
  return successfully and do nothing (kill the inference server first if it is
  holding the device).

## Before publishing node configs to a repo

- Grep for the real secret strings, not just the word "password":
  `grep -rniE "<actual-pass>|Mayo-|sudo -S" --exclude-dir=.git .`. Post-mortem
  scripts are the usual leak (`echo <pass> | sudo -S journalctl`); replace with
  `sudo -n` plus a NOPASSWD rule for the specific commands.
- Keep the repo private until that audit is clean, and version the verification
  script next to the config it verifies instead of leaving it in scratch.
