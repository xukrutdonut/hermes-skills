# PCIe GPU enumerated but electrically dead (config space OK, BAR MMIO 0xffffffff)

Second dead-endpoint signature, distinct from the classic `config space all
0xff` case. Use this when the card shows up in `lspci`, answers configuration
cycles, but no driver can initialize it.

## Symptom matrix

| Signal | config-space 0xff (old case) | this case |
|---|---|---|
| `lspci -s <addr>` | listed | listed |
| `hexdump .../config` | all ff | correct: `10de b6 1d`, revision, BAR sizes |
| `resource0` / BAR MMIO | unreadable | reads, but `0xffffffff` |
| Link state | often down/1x 2.5 GT/s | trained, e.g. 8.0 GT/s x4 |
| Driver probe | never called / hangs | fails: `-1`, "fallen off the bus" |
| Real cause | endpoint logic hung (needs PERST#/cold boot) | **no 12 V aux to the ASIC**, card fault, **or a USB4/TB tunnel that never routes the endpoint's memory window** (see "Tunnel vs card") |

Key discrimination: config space and link training are handled by the
endpoint's PCIe block, which is fed from the slot's 3.3 V. The GPU core, VRMs
and register file need the 12 V aux connectors. A V100 PCIe needs 2x 8-pin; an
unpowered aux (PSU switched off, no green/black jumper on an ATX supply used
standalone, cable not seated) gives exactly this matrix: perfect enumeration,
dead MMIO.

## Probe (no driver needed, safe on a live box)

```bash
D=/sys/bus/pci/devices/0000:2e:00.0
basename "$(readlink $D/driver)" 2>/dev/null || echo "no driver bound"
cat $D/current_link_speed $D/current_link_width $D/reset_method
```

Read BAR0 with mmap rather than trusting `nvidia-smi`:

```bash
sudo gcc -O2 -o /tmp/mmio <skill>/scripts/pci_mmio_probe.c
sudo /tmp/mmio /sys/bus/pci/devices/0000:2e:00.0/resource0 0    # PMC_BOOT_0
sudo /tmp/mmio /sys/bus/pci/devices/0000:01:00.0/resource0 0    # control: NVMe CAP
```

Do **not** write a Python `mmap` one-liner for this. On the same sysfs files a
Python mapper returned `0xffffffff` for the NVMe and the iGPU as well, i.e. it
manufactured a "dead card" verdict on healthy hardware. A probe that prints
all-ones for a device you know works is a broken probe, not a finding.

- `PMC_BOOT_0 != 0xffffffff` -> ASIC alive, the problem is driver/bind level.
- `PMC_BOOT_0 == 0xffffffff` after a successful bus reset -> dead **only if a
  control device read with the same tool returns sane data and the card sits in
  a direct slot**. Behind a USB4/TB base this value says nothing about the card
  (next section).
- Read the BAR **only** through mmap. `read()`/`dd` on a memory-BAR `resourceN`
  returns `EIO` for every device in Linux (memory BARs are mmap-only), so an
  `Input/output error` there is not a finding and must never be reported as one.
- A BAR value that sticks after a hand write — even one that survives a power
  cycle — only shows that config writes reach the endpoint (or the TB router's
  cache). It is not evidence of a live ASIC; the mmap read is.

Bus reset first, because it is cheap and cannot hang a box with no driver
bound:

```bash
timeout 20 sh -c "echo 1 > $D/reset"; echo rc=$?
```

rc=0 with MMIO still 0xffffffff = conclusion is hardware/power, stop poking
the kernel.

## Tunnel vs card: the read that settles it

Behind a Thunderbolt/USB4 base (ASM2464PD in the ADT-Link UT3G/UT4G, JHL in TB3
enclosures) a `0xffffffff` on BAR0 proves only that *the path* is not working.
The router serves the endpoint's config space from its own cache, so the card
looks enumerated while its memory window is never routed through. Do not write
the card off until it has been read on a native PCIe host:

1. Out of the USB4 base, into a direct x16 slot or an OCuLink base (SFF-8611,
x4, **no router in the path**). The user's own OCuLink base on another machine is
enough, and no driver is needed — the mmap read is the whole test.
2. Run the same probe there. A live V100 answers `PMC_BOOT_0 = 0x140000a1`
(0x14 = Volta) at BAR0+0, and unimplemented PMC offsets return `0xbadf1100` /
`0xbadf1301`. Those `0xbadf` words are NVIDIA's filler and mean the opposite of
silence: an ASIC is answering.
3. Compare extended config space (0x100+): live card = real capabilities (VC at
0x100, AER, device serial number). All zeros while the enclosure's own bridges
do show their caps = the tunnel is truncating the endpoint, which is also why
the vendor probe fails on `VC save buffer size does not match @0x100` (VC lives
at 0x100).

Expect a downgraded link on the test host (a Pi5 gives Gen2 x1) and do not read
that as a fault. On a Pi5 the V100's 32 GB BAR1 will not fit the BCM2712 window,
so the driver can never come up there even with a healthy card — that is fine,
the BAR0 read is all that is needed. A 16K-page kernel (Raspberry Pi 5 builds)
requires the mmap offset to be page-aligned: read offset 0 or 0x4000, never
0x1000, or you get `mmap: Invalid argument` and think the card died.

Symptom summary that came out of that test: header config perfect + extended
config all zeros + BAR MMIO `0xffffffff` through the base, and the same card
reporting real PMC/`0xbadf` values on native PCIe = **base at fault, card
healthy**. Recommend a native host (or a different enclosure) for the card, and
say that one card alone cannot separate the two until that read exists.

## Card identity and host fit without a driver

Two questions come up right after a liveness test, and both are answered from
config space + the kernel log, with no driver:

**1. How much VRAM does it have?** Probe the BAR size mask. Disable memory
decode first so nothing walks a half-written BAR, then write all-ones into the
64-bit BAR (0x14 low, 0x18 high) and read back:

```bash
D=0000:2e:00.0
sudo setpci -s $D 4.w=0000                                  # decode off
sudo setpci -s $D 14.l=ffffffff; sudo setpci -s $D 18.l=ffffffff
sudo setpci -s $D 14.l; sudo setpci -s $D 18.l              # mask
sudo setpci -s $D 10.l=ffffffff                             # BAR0 too (cheap sanity)
sudo setpci -s $D 4.w=0006                                  # decode back on
```

Decode: the readback keeps the hard-wired high bits, so `(~mask & 0xffffffffffffffff) + 1` is the window size.
`0000000c` / `fffffff8` = 2^35 = 32 GiB; `0000000c` / `fffffffc` would be 16 GiB.
BAR3 `fe00000c` = 32 MiB and BAR0 `ff000000` = 16 MiB are the usual controls for
the same card.

Why it matters: **PCI IDs do not distinguish VRAM variants.** A Tesla V100 PCIe
16 GB and 32 GB are both `10de:1db6` (pci.ids prints the 32 GB name either way;
both use subsystem `10de:124a`). The card has no Resizable BAR, so BAR1 *is* the
framebuffer aperture — the size probe is the only driverless way to tell which
variant you are holding.

**2. Can this host ever run it?** Compare that size against the root complex'
windows, which the kernel prints at boot:

```bash
sudo dmesg | grep -E "root bus resource|can't assign"
```

```
pci_bus 0001:00: root bus resource [mem 0x1b80000000-0x1bffffffff]      (2 GiB)
pci_bus 0001:00: root bus resource [mem 0x1800000000-0x1b7fffffff pref] (14 GiB)
pci 0001:01:00.0: BAR 1 [mem size 0x800000000 64bit pref]: can't assign; no space
```

A 32 GiB prefetchable BAR into a 14 GiB window is a hard no: the driver cannot
map the framebuffer, so CUDA/`nvidia-smi` never come up, and **no driver build,
module parameter or `pci=realloc` fixes it** (there is no RBAR to shrink). Say
this before the user starts compiling a kernel.

On arm64 SBCs there are usually two more blockers stacked underneath: the
proprietary NVIDIA module does not support 16K-page kernels (Raspberry Pi 5
distro builds run 16K), and the BCM2712 link is Gen2 x1 (~500 MB/s). A Pi with an
OCuLink base is therefore a **diagnostic bench, not an inference host** — say it
in one sentence instead of letting the user discover it after the driver install.

**`setpci` config reads can lie on these hosts.** On that same Pi5 a completely
healthy RX480 returned `ffff` from `setpci -s 0001:01:00.0 4.w` while `lspci -vv`
showed sane BARs (from sysfs) and RP1's BARs read real values through the mmap
probe. So: never conclude "dead" from a config read alone on arm64 — use the
mmap probe and always print a control device in the same run.

## What NOT to do

`echo 1 > $D/remove` while a driver is bound is the single most dangerous
operation here. Trace from a real incident on a GV100 with nouveau bound:

```
BUG: unable to handle page fault for address: ffffd337a6e5d0d4
#PF: supervisor write access in kernel mode
#PF: error_code(0x0002) - not-present page
... pci_device_remove -> device_release_driver_internal
    -> pci_stop_and_remove_bus_device_locked -> remove_store
```

`kernel.panic_on_oops=1` turns it into a panic + reboot (panic=30) and the
journal is truncated mid-line, so the post-mortem looks like a hardware
freeze. `pstore` (`/var/lib/systemd/pstore/<ts>/`, chunks named
`Panic#2 PartNN`) is the only place the first bytes of the oops survive — read
those when the journal stops abruptly.

Preconditions, in order:

1. `readlink $D/driver` — empty -> `remove` is benign; any driver -> unbind
   first (`echo 0000:2e:00.0 > /sys/bus/pci/drivers/<drv>/unbind`).
2. Or skip removal entirely and use `driver_override`.
3. Never bundle `remove`/`rescan` with other commands; a panic loses the rest.

## Stop the udev/modprobe storm (verified fix)

A failing NVIDIA probe makes udev loop: `71-nvidia.rules` runs
`modprobe nvidia-modeset`/`-drm`/`-uvm` on each driver add, the probe fails, the
module unloads, and the cycle restarts. Symptom: `udev-worker` with minutes of
CPU time and ~100 `probe with driver nvidia failed` journal lines per minute.

```bash
echo none > /sys/bus/pci/devices/0000:2e:00.0/driver_override
journalctl -b --since "-10s" -o cat | grep -c 'probe with driver nvidia failed'   # -> 0
```

Reversible at runtime with `echo > .../driver_override` (and never survives a
reboot, which is what you want). Killing the udev worker alone does NOT stop
it — the worker respawns and the trigger survives.

## Recovery after the hardware fix

1. Cut the enclosure PSU's 12 V (switch off) for ~10 s. A host reboot does not
   reset an eGPU's power state.
2. Verify both aux connectors are seated and that the standalone PSU actually
   starts (jumper on the 24-pin, or a relay triggered by the host).
3. Then, from a device with no driver bound:

```bash
echo > /sys/bus/pci/devices/0000:2e:00.0/driver_override     # clear the block
sh -c 'echo 1 > /sys/bus/pci/devices/0000:2e:00.0/reset'     # bus reset, rc must be 0
# read PMC_BOOT_0 again; then:
modprobe nvidia && nvidia-smi
```

Use `scripts/pcie-dead-endpoint-probe.sh <pci-addr>` which does all of the
above in that order and reports which branch applies.

## Swapping the card inside the base

A USB4/TB base does not re-enumerate when the card changes. The raw config space
returns the new IDs while the kernel's `pci_dev` keeps the previous card's
vendor/device and BAR assignment, so `lspci` names the old card and the resource
tree maps the old apertures:

```bash
sudo od -An -tx1 -N4 /sys/bus/pci/devices/0000:2e:00.0/config  # 02 10 df 67 = AMD 1002:67df
cat /sys/bus/pci/devices/0000:2e:00.0/vendor                    # 0x10de = stale struct
```

Sequence that produced a clean enumeration (both functions back, `1002:67df`):

```bash
sudo mv /lib/udev/rules.d/71-nvidia.rules /root/71-nvidia.rules.disabled
sudo udevadm control --reload-rules
sudo modprobe -r nvidia_drm nvidia_modeset nvidia_uvm nvidia   # only if bound/loaded
sudo sh -c 'echo none > /sys/bus/pci/devices/0000:2e:00.0/driver_override'
sudo sh -c 'echo 1 > /sys/bus/pci/devices/0000:2e:00.0/remove'; sleep 3
sudo sh -c 'echo 1 > /sys/bus/pci/devices/0000:2d:00.0/rescan'; sleep 2
sudo sh -c 'echo 1 > /sys/bus/pci/devices/0000:2c:00.0/rescan'
```

The `remove` is safe only because no driver is bound (checked with
`readlink .../driver`); the udev rule is moved aside first because its
`modprobe` storm otherwise re-probes during the rescan. Remember to restore the
rule if the card in the base is NVIDIA again.

## The sibling function is the control you already have

A GPU with HDMI audio exposes `<addr>.1`. That function is an independent proof
of whether the tunnel routes memory, and needs no second card:

```
snd_hda_intel 0000:2e:00.1: CORB reset timeout#2, CORBRP = 65535
hdaudio hdaudioC1D0: no AFG or MFG node found
snd_hda_intel 0000:2e:00.1: no codecs initialized
```

`65535` = `0xffff` on a 16 KB BAR. Read every BAR of both functions:

```bash
for r in 0 2 5; do sudo /tmp/mmio /sys/bus/pci/devices/0000:2e:00.0/resource$r 0; done
sudo /tmp/mmio /sys/bus/pci/devices/0000:2e:00.1/resource0 0
```

All-ones on 256M, 2M, 256K **and** 16K while the same host reads `/dev/mem` at
the NVMe's BAR0 correctly means no memory transaction is being tunnelled. It is
not a size, prefetchable or ASPM issue.

## Option ROM is a window the tunnel may not route

AMD needs the PCI expansion ROM (VBIOS) to initialise; NVIDIA needs it too plus
the VC capability. Through the base the ROM BAR can be assigned and enabled and
still read all-ones, and the probe dies deterministically:

```
amdgpu 0000:2e:00.0: Invalid PCI ROM header signature: expecting 0xaa55, got 0xffff
amdgpu 0000:2e:00.0: Unable to locate a BIOS ROM
amdgpu 0000:2e:00.0: Fatal error during GPU init
amdgpu 0000:2e:00.0: probe with driver amdgpu failed with error -22
```

Checks, in order: `cat /sys/bus/pci/devices/<addr>/resource` line 7 shows the
ROM window; `echo 1 > .../rom` then `dd if=.../rom bs=1 count=2` (EIO with no
driver bound, or a `0xffff` header with the driver bound); and `/dev/mem` at the
ROM address compared against a control device in the same run. A re-bind
(`echo <addr> > /sys/bus/pci/drivers/amdgpu/bind`) that fails identically rules
out a one-off timing artefact.

## Before blaming the base: enumeration timing and link flap

If the user says the base worked before, the untested discriminator is usually
**boot-time enumeration vs hot-plug**: with the base powered and connected at
boot, firmware walks the hierarchy and the encoder sets up its BAR translation;
hot-plugged, it frequently does not. Test it at the next reboot rather than
asking for a new enclosure.

Second signal, cheap and often overlooked: the tunnel's own link state changes
between states — `lspci -vv -s <tunnel-downstream-bridge>` read `2.5GT/s x1`
right after a hot-plug and `8GT/s x4` after a re-enumeration of the same card.
A flapping link means transient state, so re-test before condemning hardware.

Still worth trying in order: cold 12 V cycle of the base with the USB4 cable
disconnected (the encoder keeps state across a host reboot), a different USB4
port and a certified 40 Gbps cable, and the encoder's firmware/nvm version
(`cat /sys/bus/thunderbolt/devices/<n>/nvm_version`, `rx_speed`, `tx_speed`).

## Driver-side traps seen here

- `blacklist-nouveau.conf` present but 0 bytes -> nouveau autoloads by alias
  and binds the dead card, printing `nouveau: unknown chipset (ffffffff)`.
  Always `wc -c` the file; write both lines (`blacklist nouveau` and
  `options nouveau modeset=0`).
- NVIDIA 580.x still covers Volta (V100 / GV100, `10de:1db6`); the DKMS module
  already built for the running kernel (`dkms status`) does not mean the card
  is supported or alive — probe error `-1` is reported before any version
  check matters.
- `nvidia-smi` failing with "couldn't communicate with the NVIDIA driver" is
  the generic message for every case above; use the `dmesg` NVRM lines and the
  MMIO read to tell them apart.
