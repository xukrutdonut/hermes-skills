# amdgpu under inference load / external PCIe GPUs

Applies to a discrete AMD GPU (Polaris/Ellesmere gfx803, RX470/480/570/580) driven by
the open `amdgpu` driver + RADV (Mesa Vulkan), usually over an external link
(eGPU adapter / OCuLink / x1 Gen2 riser) and loaded by `llama-server` (Vulkan backend).

## 1. Classify the host state before doing anything else

Three states look similar from a distance and need opposite responses.

| State | ICMP | sshd | GPU API port | Action |
|---|---|---|---|---|
| Dead | 100% loss, ARP `INCOMPLETE` | no | no | power cycle |
| **Saturated after GPU fault** | replies, RTT 40-200 ms vs <2 ms normal | **times out during banner exchange** | TCP connect OK, cheap GETs (`/v1/models`) 200, real inference never completes | power cycle — the host is unusable |
| Healthy | <2 ms | OK | OK | continue |

Rules:
- `ping` alone is a lie. A saturated host answers ICMP while `sshd` cannot fork.
  Always test a real login (`ssh -o ConnectTimeout=5 host true`) and one expensive
  request, not just a cheap endpoint.
- High, jittery RTT (tens of ms on a LAN) is the cheapest saturation indicator:
  measure it before blaming the network path.
- Do not start rewriting network/DNS config on a host that pings but will not
  serve — a device-lost event leaves it spinning on a dead Vulkan dispatch.

## 2. Evidence retention comes first

`journald` is volatile on Raspberry Pi OS / DietPi by default: after a crash the
previous boot is gone and the fault is unrecoverable. Do this before reproducing
any hang:

```sh
sudo mkdir -p /var/log/journal
sudo sed -i 's/^#\?Storage=.*/Storage=persistent/' /etc/systemd/journald.conf
sudo systemd-tmpfiles --create --prefix /var/log/journal
sudo systemctl restart systemd-journald
journalctl --flush
journalctl --list-boots   # must show more than one boot after the next reboot
```

## 3. amdgpu clock control (DPM): the `low` trap

```sh
DEV=$(for d in /sys/class/drm/card*/device; do
        [ "$(cat $d/mem_info_vram_total 2>/dev/null)" = "8589934592" ] && echo $d
done | head -1)
```

- **Never use `power_dpm_force_performance_level=low` as a "safe" profile.** `low`
  pins `mclk` to its minimum too (300 MHz on Polaris), which collapses VRAM
  bandwidth and turns a compute fault investigation into a performance mystery.
- Writes to `pp_dpm_sclk` / `pp_dpm_mclk` are rejected (`Invalid argument`)
  unless the level is already `manual`. Order matters: write `manual` first, then
  the mask index, then read back and confirm the state is marked `*`.
- Keep `mclk` at its top state for inference; cap `sclk` only when the evidence
  points at power/thermal. Capping clocks does **not** clear a GPUVM fault — it
  only converts a hard SoC hang into a contained device-lost.
- Select the device by `mem_info_vram_total`, never by a fixed `cardN`; card
  numbering moves between boots.

## 4. llama.cpp Vulkan device-lost signature

Server log:

```
decode() failed: vk::Device::resetFences: ErrorUnknown
vk::DeviceLostError / device lost on Vulkan0
radv/amdgpu: Failed to query the last GPUVM fault (-13)
```

Kernel log: **no `GPU fault detected` line at all**, plus `Disabling VM faults
because of PRT request!` at device creation, then later `PCI CONFIG reset` →
`GPU posting now...` → `Initialized amdgpu ... on minor N`.

Mechanism: RADV allocates always-valid (PRT) memory, so the driver disables VM
fault reporting for that VM. An out-of-range shader access therefore becomes a
silent ring hang → device-lost, instead of a reported fault + clean reset.
**Absence of a fault line in dmesg does not mean there was no page fault.**

amdgpu does re-initialize itself on the new minor and the card returns to
`gpu_busy_percent=0`, but the userspace process that owned the lost device is
typically wedged and drags the host into the saturated state above. GPU-level
recovery is not host-level recovery.

## 5. Bisect the failing prefill size

- Run the client **from another machine**. A test hosted on the target dies with it.
- Send `cache_prompt: false` so the server really prefills, and read the real
  counters back from the response timings (`prompt_n`, `prompt_per_second`),
  never the requested token count.
- After every successful step, verify the host is still usable (login test), then
  escalate; bisect between last-good and first-fail.
- Run the sweep as ONE bounded background job (`notify=true`) that appends every
  step to a file, then read that file. A multi-minute remote test run in the
  foreground gets yielded to the background anyway, and each `sleep`+check cycle
  spent polling it is a wasted turn; the artifact file is the result.
- After a device-lost, the router respawns the child and recompiles shaders from
  scratch. The first request can exceed a multi-minute client timeout — do not
  count that as a second failure; retry once with a longer timeout first.

## 6. Mitigation order (cheapest evidence first)

1. Keep each request's prefill under the measured ceiling and let clients chunk
   long contexts with prompt cache reuse.
2. Shrink per-dispatch size (`--ubatch-size`, `--batch-size`) only as a
   hypothesis: a cumulative failure threshold (fail N tokens in, independent of
   batch) is not fixed by smaller batches — prove it by sampling
   `mem_info_vram_used` during prefill. Flat VRAM ⇒ shader/index bug, climbing
   VRAM ⇒ allocation growth/leak.
3. Never leave the inference service `enabled` at boot on a host whose GPU
   enumerates late over an external link: it races PCI enumeration and can hang
   the boot. Keep it `disabled`, gate it behind a guard unit, start it after the
   GPU is present.

## 7. External link (OCuLink/eGPU) power ritual

An eGPU adapter that does not propagate real `PERST#` cannot reset the card on a
warm reboot: the GPU comes back in its previous wedged state and the boot hangs
while enumerating it. Software reboots will never fix it.

1. Cut power to the host **and** to the adapter's PSU.
2. Wait ~60 s for the rails to discharge.
3. Energize the **adapter PSU first**, wait a few seconds.
4. Then power the host.

If enumeration still fails, drop the link one generation (`dtparam=pciex1_gen=1`
on Raspberry Pi / `pcie_aspm=off` + lower target link speed elsewhere). At
inference time the link only carries model load, so losing a generation costs
startup time, not prefill or decode.
