# RX 480 on a Pi 5 through an ATG-4 / OCuLink eGPU adapter

Stability, failure taxonomy and triage for the external-card Vulkan node.

## Link topology dictates what recovery is possible

- The card is **external**: eGPU ATG-4 → OCuLink, enumerated as x1 Gen2 (5 GT/s). No hot-plug, and **PERST# is not propagated to the card**.
- Consequence: `reboot`, driver unbind, or a PCI rescan does **not** reset the card. It re-enumerates with the previous hung state, or not at all.
- Power-cycle ritual (order matters): cut power to the Pi 5 **and** to the ATG-4 supply → wait 60 s → energize the **ATG-4 first** → 5 s → power the Pi 5. The card must be up before PCI enumeration.
- Check `dtparam=pciex1_gen=2` in `/boot/firmware/config.txt` before blaming the adapter; drop to `gen=1` if the link never trains.
- **Read `LnkSta` on the bridge above the card, never on the card.** `lspci -vv -s <card BDF>` prints `LnkSta: Speed 2.5GT/s (downgraded), Width x1 (downgraded)` on a link that is perfectly healthy. The bridge/root port (`LnkCap: 5GT/s, Width x4`, `LnkSta: 5GT/s, Width x4`) is the authoritative side; on `gen=2` that is the expected state. Confusing the two produces a "link degraded → power cycle" conclusion on a working card.

## Two failure modes — identify which one before doing anything

**A) Recoverable device lost.** dmesg shows `PCI CONFIG reset` → `GPU posting now...` → `Initialized amdgpu ... on minor N`; the host stays up; VRAM falls to ~5 MiB; the card serves again.

**B) Card leaves the bus.** `/sys/class/drm/card*/device` is empty, `pp_dpm_sclk` / `gpu_busy_percent` read blank, VRAM frozen at its last value, `lspci -nn | grep 1002:67df` returns nothing, and there is **no second `PCI CONFIG reset`**. Software cannot recover this. Power cycle only — stop spending turns on `/models/unload`, service restarts, or PCI rescan.

Notes that save a debugging dead end:

- **A card index that changed is not a lost card.** amdgpu's DRM minor is not stable across boots: the VC4 (`axi:gpu`) can hold `card1` with amdgpu on `card2` on one boot and the reverse on the next, and `ls /sys/class/drm/` also lists connector entries like `card1-HDMI-A-1` that read like cards. Resolve the real device before concluding anything: `for c in /sys/class/drm/card*; do echo "$c -> $(readlink -f $c/device)"; done` and pick the one resolving under the PCIe path. Hardcoding `card1/device/mem_info_vram_used` yields empty reads that look exactly like failure mode B.

- `radv/amdgpu: Failed to query the last GPUVM fault (-13)` together with `Disabling VM faults because of PRT request!` means the real fault is never logged: the reset arrives with **no** preceding `ring gfx timeout` or `PROTECTION_FAULT`. Do not wait for a fault message the driver is suppressing.
- Persist kernel evidence across a hard hang with a `dmesg --follow --time-format iso` capturer that filters GPU keywords and calls `os.fsync` per line (a hang loses the page cache; this retained ~80 lines of a real failure). It is also a **suspect** when the host later looks starved — see triage below.

## One measurement per boot

The card degrades silently after the first device lost in a boot; anything measured afterwards describes a crippled GPU. Tell-tale of contaminated data: a "failure" that takes 3–5x longer than the healthy one (a prompt that fails at 45 s when healthy failing at 208 s) — that is a slow card, not a threshold.

- Protocol: fresh boot → one control run at a known-good size → **one** escalation step → reboot. Never chain two escalations, never trust a number taken after a 500 earlier in the same boot.
- Log `prompt_n` and `timings.prompt_per_second` from a real `/completion` on every run so the control is comparable across boots.

## The router is not the model

A multi-model `llama-server` driven by presets (`models.ini`) runs as a router: `/props` reports `role: router`. `/health` and `/v1/models` keep answering 200 for minutes after the Vulkan child has died, and `POST /models/unload` returns `{"success":true}` without restoring anything.

- Only valid liveness probe: a real generation returning JSON — `/completion` or `/v1/chat/completions` with small `n_predict`, `temperature: 0`, `cache_prompt: false`. Everything else is a false positive.
- Confirmed baseline on this node: ~3814-token prefill at ~160 tok/s, VRAM flat at ~3.7 GiB (no per-batch leak); with a genuine 300 MHz sclk cap it drops to ~86 tok/s. Current usable prefill ceiling: **~3800 tokens per request**.

## Clock knobs: what the SMU actually honours

- `power_dpm_force_performance_level` must be `manual` before writing `pp_dpm_sclk` / `pp_dpm_mclk`; in `low` the write is rejected.
- On Polaris the SMU reverts an sclk mask back to the top state (`4: 1184Mhz *`) within seconds. "I capped the clock" is therefore not a fact you can build a power-consumption theory on — read the file back after the test.
- Leave sclk `auto` and pin **mclk** (state 1, 2000 MHz) as the experimental knob. A mid-prefill memory-clock change is a plausible hang trigger, but that experiment is **unverified** — never present it as a fix.
- `flash-attn = off` is already the preset default here; rule it out before theorising about FA on gfx803.

### The guard that holds the cap on this node

A `gpu-guard.sh` (config `/etc/default/llama-gpu-guard`: `DPM_LEVEL`, `SCLK_MASK`, `MCLK_MASK`, `GUARD_INTERVAL`) applies `manual` + `SCLK_MASK=0` (300 MHz core) + `MCLK_MASK=1` (2000 MHz VRAM) **before** `llama-server` starts, and a second unit (`--watch`, 10 s interval) re-applies it. It exists because a sustained prefill spikes power, the reset fails, amdgpu unbinds (`-19 ENODEV`) and the SoC hangs — the low core clock is a deliberate anti-freeze trade, not a misconfiguration.

- The watch is the load-bearing part: every GPU reset re-enumerates the PCI device and amdgpu returns to `power_dpm_force_performance_level=auto`, so a one-shot write is lost and the card climbs back to ~1114 MHz where the next prefill kills it again.
- Read the active level, not the mask: `grep '\*' /sys/class/drm/<card>/device/pp_dpm_sclk` (level `0` = 300 MHz).
- Cost of the cap, measured on a fresh boot with the guard active: **47 tok/s prefill / 13.4 tok/s decode** on Qwen3-4B-Instruct-2507 Q4_K_M. Uncapped prefill for the same class of card/node is ~160 tok/s, so anything near 45-90 pp means "cap is holding", not "GPU or link broken". Short prompts under-report pp — compare like-for-like prompt sizes.
- Raising the level (e.g. to 910 MHz) is the only experiment that recovers prefill speed, and it is exactly the configuration that historically hangs the SoC: escalate one level, keep the watch enabled, and reboot after a single measurement.

## Triaging a host that answers but does not work

Signature of a CPU-starved SoC (not a dead host): ping replies, but LAN RTT is tens to hundreds of ms (a healthy LAN is <1 ms); TCP 22 **accepts**, sshd never completes the banner, and compound `ssh` commands return empty output with exit 0.

1. Confirm `curl -m 8 http://<node>:<port>/health` — it will answer, because that is the router.
2. Suspect the diagnostic machinery you installed first: a per-line-`fsync` dmesg capturer turns a kernel message storm into constant SD writes and eats a core. Stop it, then re-measure RTT before blaming anything else.
3. Empty output with exit 0 does not mean "the command did not run"; it usually means sshd never got scheduled.
4. `100% packet loss` or `No route to host` right after a reset means the Pi itself went down with the card — power cycle, do not keep polling.
5. Distinguish that from an **intentional reboot**: while the Pi 5 boots, ping answers in seconds and port 22 refuses or has no route until sshd is up. Poll with a bounded loop (`for i in $(seq 1 20); do ssh -o ConnectTimeout=8 ... uptime && break; sleep 10; done`) and treat a reply with `up 0 min` as "still booting, services not yet settled" — re-read service state and the DRM card index afterwards instead of trusting paths captured before the reboot.
