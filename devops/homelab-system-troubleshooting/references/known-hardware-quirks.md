# Known Hardware Quirks

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


### AMD Polaris (RX 470/480/570/580) VRAM 0xffffffff on warm boot

On warm boot (reboot without power cycle), the Polaris GPU may report
`VRAM size: 0xffffffff` (65535M) to the kernel. amdgpu then fails init with
error -110 (timeout). A cold boot (full power off + on) usually fixes it.

Symptom in logs:
```
amdgpu 0000:2e:00.0: [drm] Probably bad vram size: 0xffffffff
amdgpu 0000:2e:00.0: Wait for MC idle timedout !
amdgpu 0000:2e:00.0: ring gfx test failed (-110)
amdgpu 0000:2e:00.0: Fatal error during GPU init
amdgpu 0000:2e:00.0: probe with driver amdgpu failed with error -110
```

The GPU is NOT dead, but on a card sitting behind a USB4/Thunderbolt bridge
(RX 480 at `2e:00.0` on Khazad-dum) **the rescan is what freezes the box**:
the probe reaches `Wait for MC idle timedout` and the CPU wedges on the
non-posted MMIO read — last kernel line, no trace, manual reset. Measured
2026-11-07 23:11:22: `echo 1 > /sys/bus/pci/devices/0000:2d:00.0/rescan`
from a root shell hung the machine 226 ms into the probe. Rules:

- **Never rescan when this same boot already logged `Detected VRAM RAM=65535M`.**
  A failed probe always repeats with -110 and buys nothing but risk.
- Only a **cold power cycle** (shut down and cut power, or power cycle the
  enclosure) brings VRAM back to 8192M. Warm reboots keep the bug.
- `/usr/local/sbin/gpu-recovery.sh` enforces this: it reads the current
  boot's verdict and refuses on `65535M`; one directed rescan only with
  `--force-directed-rescan`.
- `/usr/local/sbin/gpu-powercycle.sh` + `gpu-powercycle.service` (ordered
  `Before=shutdown.target`) detach the endpoint before reboot so the next
  start enumerates it fresh. Locate the card by **vendor:device**
  (1002:67df), never by a hardcoded BDF — the old `0000:01:00.0` is now
  the Tesla V100, so a stale script would yank the NVIDIA at shutdown.

### AMD Polaris hot-plug: config space 0xff

When a Polaris GPU is connected while the system is running (hot-plug), it
may appear in `lspci` but have config space all 0xff — the device enumerates
on the bus but does not respond to PCIe reads. Unlike the warm-boot VRAM
bug, this is an electrical state issue: the GPU firmware did not
re-initialize. A directed bridge rescan will NOT fix it. The GPU must be
power-cycled (cold boot). Remove it from the bus to prevent amdgpu probe
timeouts from freezing the session until a cold boot can be done.

### Dual-GPU systems (Intel iGPU + AMD dGPU)

When the system has both an Intel iGPU and a discrete AMD GPU:
- The Intel iGPU (`i915`/`xe` driver) typically drives the display.
- The AMD dGPU may be used for compute only (Docker containers, Vulkan).
- `boot_vga` = 1 identifies which GPU is the display GPU.
- If the dGPU fails init, the display continues working on the iGPU, but
  compute containers that depend on it will break.
- **Multiple host processes opening the dGPU simultaneously is a major
  crash trigger.** Isolate the dGPU to one container only via Vulkan ICD
  separation (Layer 0, see above) — restrict the host to the iGPU via
  VK_ICD_FILENAMES and give the dGPU exclusively to one Docker container.

