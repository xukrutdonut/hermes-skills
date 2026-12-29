# GPU Enumerated But Dead: Config Space OK, BAR MMIO 0xffffffff

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Distinct from config-space 0xff: `lspci` lists the card, the **config space
reads perfectly** (correct vendor/device/revision, sane BAR sizes) and the
link trains (`8.0 GT/s x4`), but every read of BAR0/BAR1 returns `0xffffffff`
and the vendor driver refuses to probe:

```
NVRM: The NVIDIA GPU 0000:2e:00.0 ... has fallen off the bus and is not
      responding to commands.
nvidia 0000:2e:00.0: probe with driver nvidia failed with error -1
```

Read BAR0 yourself instead of trusting the driver — offset 0 is the ASIC
presence register (`PMC_BOOT_0` on NVIDIA, `RCC_CONFIG_MEMSIZE` on AMD).
Use the bundled C probe, not a one-liner written on the spot:

```bash
cp /usr/local/share/../dev/null /dev/null 2>/dev/null || true   # noop guard
sudo gcc -O2 -o /tmp/mmio <ruta-al-skill>/scripts/pci_mmio_probe.c
sudo /tmp/mmio /sys/bus/pci/devices/0000:2e:00.0/resource0 0
# +0x000: 0xffffffff  -> no TLP completion, the ASIC never answered
# +0x000: 0x136010de  -> PMC_BOOT_0 answered, the GPU core is up
```

`0xffffffff` after a `reset` that returned rc=0 means the driver is not the
problem. **In a direct slot** it means the ASIC is not powered: config space and
link training run off the slot's 3.3 V while the GPU core needs its 12 V aux (a
V100 wants 2x 8-pin). **Behind a Thunderbolt/USB4 enclosure it is not a verdict
on the card** (see "Through a Thunderbolt/USB4 enclosure" below) — a V100 read
`0xffffffff` through an ADT-Link/ASM2464 base and `PMC_BOOT_0 = 0x140000a1` on
the same host's OCuLink base, healthy all along. No software step fixes either
case:

```bash
cat /sys/bus/pci/devices/0000:2e:00.0/reset_method   # "bus" here
timeout 20 sh -c 'echo 1 > /sys/bus/pci/devices/0000:2e:00.0/reset'   # rc=0, harmless, no driver needed
# still 0xffffffff -> cut 12 V at the external PSU (10 s), reseat both aux
# connectors, then re-probe. A host reboot does NOT power-cycle an eGPU.
```

Hot-plugging the aux 8-pins while the PSU is already on does **not** retry the
sequence: an NVIDIA GPU latches its power-on init, so a cable plugged in after
the fact leaves the same dead endpoint. The instruction must be "switch the
enclosure PSU off at its switch (not at the cable), 10 s, back on with both
connectors already seated" — and if the user has already said the card is
seated and powered, do not put "reseat" back on the list: name the one test
that discriminates (another PCIe card in the same enclosure → enclosure healthy
= card dead) instead of repeating a step they have done.

When you cannot sit and wait, arm a watcher that blocks on
`/sys/bus/thunderbolt/devices/0-N` disappearing and coming back, then reruns
the whole check (`scripts/egpu-reboot-check.sh`, `rescan` + BAR write + MMIO read
+ vendor probe) and logs it. It converts a two-round-trip conversation into one
notification.

Decision tree, probe script and the post-power-cycle recovery sequence:
`references/pcie-dead-endpoint-mmio.md` and
`scripts/pcie-dead-endpoint-probe.sh`. For the routine "I just rebooted it,
haz un check" case run `scripts/egpu-reboot-check.sh [PCI_ADDR]`: one shot that
prints chain links, kernel BAR windows, config-space BAR registers, an MMIO
read per BAR, the vendor-driver verdict and whether udev is still storming the
card (exit 2 = dead endpoint).

### Through a Thunderbolt/USB4 enclosure, config space is a proxy cache

In a TB/USB4 eGPU the endpoint's configuration space can be served from the
host router's cached copy, not live from the GPU. A card can therefore read a
perfect vendor/device/revision, get real BARs assigned, accept a BAR write and
read it back — while nothing in the ASIC answers. Watch whether a hand-written
BAR survives:

```bash
sudo setpci -s 2e:00.0 10.l=FFFFFFF0                 # size probe
sudo setpci -s 2e:00.0 10.l                          # ff000000 = 16M, config block answers
sudo setpci -s 2e:00.0 10.l=8c000000                  # program BAR0 by hand
sleep 60; sudo setpci -s 2e:00.0 10.l                # 00000000 = cache; 8c000000 = write reached the card
```

A reverting value proves the cache is serving you. A **sticking** value proves
only that config writes reach the endpoint (or its cache) — it is NOT evidence
that the ASIC is alive: a card whose BARs held for minutes, and through a full
enclosure power cycle, still read `0xffffffff` from BAR0. Only the MMIO read
decides.

**And a `0xffffffff` measured through the enclosure is not a verdict on the
card.** The decisive test is the same card on a native PCIe host: out of the
USB4 base, into a direct slot or an OCuLink base (x4 too, but no router in the
path), same mmap probe, no driver needed. Two markers of the tunnel failing are
visible *before* moving anything: the endpoint's **extended** config space
(0x100+) reads all zeros while the enclosure's own bridges return their
AER/ACS caps — that is exactly what makes the vendor probe die on
`VC save buffer size does not match @0x100`, since the VC capability lives at
0x100 — and a live ASIC instead answers unimplemented PMC offsets with NVIDIA's
`0xbadf1100` / `0xbadf1301` filler. Report "tunnel not routing the endpoint"
rather than "card dead" until the native-host read says otherwise, and say out
out loud that a single card cannot separate the two.

**If the user says "it worked before", do not close on "the base is broken".**
The variable you have not tested is usually enumeration timing, not the
hardware: a cold boot with the base powered and connected lets the firmware
establish the tunnel and its BAR translation, while hot-plug often leaves the
memory routing unset. Compare the tunnel's upstream link between the two
states before judging (`lspci -vv -s <tunnel-bridge> | grep LnkSta` read
`2.5GT/s x1` right after a hot-plug and `8GT/s x4` after a re-enumeration) — a
link that flaps is evidence of transient state, and "it worked before" is
evidence to explain, not an opinion to overrule. Name the change you are going
to test (boot-time enumeration, encoder firmware, cable/port) and say which
result would clear the base.

### The endpoint's own second function is a free control card

A GPU with HDMI audio exposes a sibling function at `<addr>.1`, and that
function is an independent witness of whether the tunnel routes memory at all —
no second card needed. Its driver binds and then fails to reach the codec:

```
snd_hda_intel 0000:2e:00.1: CORB reset timeout#2, CORBRP = 65535
hdaudio: no AFG or MFG node found
snd_hda_intel: no codecs initialized
```

65535 is `0xffff`, the same all-ones the GPU's BARs return, on a **16 KB** BAR.
Read every BAR of both functions (256M / 2M / 256K / 16K): all `0xffffffff`
while a control device on the same host reads sane values means the tunnel is
passing no memory transaction at all — it is not a BAR-size or a prefetchable
problem, and no driver parameter will fix it.

**The option ROM is a separate window the base usually does not route.**
`amdgpu` then dies with `Invalid PCI ROM header signature: expecting 0xaa55, got
0xffff` -> `Unable to locate a BIOS ROM` -> `Fatal error during GPU init` (-22),
reproducible on a manual re-bind, even though BAR6 was assigned and enabled.
Confirm with `echo 1 > .../rom` + `dd if=.../rom` (`EIO` = not routed) or read
the ROM address through `/dev/mem` with a known-good control in the same run.
A card that enumerates, maps its BARs and still cannot fetch its VBIOS through
the base is another instance of the same tunnel failure, not a new fault.

### Swapping the card inside the enclosure: the kernel keeps the old identity

A USB4/TB base does **not** re-enumerate on a card swap. The new card's IDs show
up in the raw config space while everything the kernel cached stays wrong:
`lspci`, `/sys/.../vendor`, `/sys/.../device` and the assigned BAR windows still
describe the previous card, so the new one looks undetected or inherits an
aperture map it cannot use.

```bash
sudo od -An -tx1 -N4 /sys/bus/pci/devices/0000:2e:00.0/config  # truth: 02 10 df 67 = 1002:67df
cat /sys/bus/pci/devices/0000:2e:00.0/vendor                    # 0x10de = stale kernel copy
```

Force a real enumeration, in this order: move
`/lib/udev/rules.d/71-nvidia.rules` aside (the modprobe storm otherwise fights
the rescan; restore it when the card is NVIDIA again), unload the vendor
modules, `echo none > .../driver_override`, `echo 1 > .../remove`, then
`echo 1 > <parent-bridge>/rescan`. Never `remove` with a driver bound (panic,
next subsection). Verify that both functions reappeared (`<addr>.0` VGA plus
`<addr>.1` audio) and that `lspci` prints the new vendor.

**Identify the card and its host fit before promising anything.**
numbers decide it, and both are cheap: the BAR-size mask tells you the VRAM
size (PCI IDs do NOT: both the 16 GB and 32 GB Tesla V100 PCIe are `10de:1db6`)
and the root complex windows from `sudo dmesg | grep -E "root bus resource|can't
assign"` tell you whether that aperture can ever be mapped. A 32 GiB BAR1 into a
14 GiB window (`BAR 1 [mem size 0x800000000 64bit pref]: can't assign; no space`)
is a hard no — the driver cannot map the framebuffer, and no module parameter or
`pci=realloc` fixes a BAR with no Resizable BAR. On arm64 SBCs stack the usual
two extra blockers on top: the proprietary module does not support 16K-page
kernels, and a Pi5 links at Gen2 x1. Recipe, decode arithmetic and the `setpci`
false-negative pitfall: `references/pcie-dead-endpoint-mmio.md`.

**Freeing the only PCIe M.2 slot for an OCuLink adapter is a disk migration.**
Before agreeing to "mueve los datos y clona el SO al otro disco", check three
things and put them in the plan: (1) the second M.2 is often SATA, not PCIe
(`lsblk -o NAME,TRAN` says `sata`; the disk sits on the AHCI controller, so it
can boot but cannot host the adapter); (2) `df` used on the source vs real
capacity of the target — cloning 939 GiB onto 953 GiB is not a plan, trim first;
(3) what is actually ON the disk you are emptying, measured with `du -xhd2`,
because large fractions of "las bases de datos" are frequently re-downloadable
public reference data (annonars/CADD/gnomAD were 843 of 870 GiB) and should be
deleted rather than copied to a host with a flaky disk.

Then decide where the freed data actually lives, and do **not** put `$HOME` on
network storage: the sshfs identity file (`~/.ssh/id_ed25519`) is needed to
mount the very filesystem that would hold it, the keys and systemd user
services break the boot, and a 1 GbE + FUSE mount behind a single-board host
with a SATA HAT that drops off the bus makes the workstation's home directory
fail with the network. Mount specific cold directories with `nofail` +
`automount` instead, and prefer the option that keeps the data local: the NVMe
you free from the M.2 slot fits a USB4 enclosure (the box already has free
USB4/Thunderbolt root ports), giving NVMe speed with no host in the path. An
ASM2464-based enclosure is fine for storage — the chip's shortcomings only bite
GPUs with big BARs and option ROMs.

**Measure MMIO with mmap, never with `dd`.** `read()` on any memory-BAR
`resourceN` file returns `EIO` in Linux by design (only I/O-port resources are
readable; memory BARs are mmap-only), so an `Input/output error` from `dd` says
nothing at all about the card.

**And always read a control device through the same method.** An all-ones
value only means "no completion" if a device that certainly works returns sane
values with the same probe. On Khazad-dum the NVMe's `resource0`+0 is its CAP
register (non-zero, e.g. `0xff0103ff`) and the Intel iGPU reads `0x00000000` —
both are free controls. A probe that prints `0xffffffff` for the NVMe *and* the
iGPU is a broken probe, not a dead card; that is how a false "the ASIC is dead"
verdict gets written down. The bundled C tool was validated against both
controls; a Python `mmap` on the same sysfs files returned `0xffffffff` for
every device, healthy or not, so do not trust an unvalidated one-liner here.

Three conclusions to carry:

- **BAR assignment is not evidence of life.** After a reboot the kernel may
  assign real BARs (16M / 32G / 32M windows under coherent bridge windows)
  where the previous boot showed `0xffffffff`. Report it as "enumeration
  progressed", never as "the card works" — confirm with an MMIO read first.
- **`pci=noaer` in `/proc/cmdline` hides the proof.** Without AER the kernel
  drops the Unsupported Request / Completion Timeout lines that show the GPU
  never ACKs a TLP, so "no PCIe errors in dmesg" must not be read as "link
  fine". Check the cmdline before drawing that conclusion.
- **Do not recommend physical steps from an unvalidated measurement.** Ask what
  the user has already done (reseat, power cycle) before putting it on the
  list, and land on power/ASIC only after the mmap read backs it — otherwise
  the advice reads as "reseat a card that is already seated".

### SBR through a TB/USB4 bridge is not an eGPU recovery step

`setpci -s <bridge> 3e.w=0040` on the enclosure's bridge drops the endpoint
outright: its config space turns to `0xff` and it only comes back after a
rescan (`echo 1 > /sys/bus/pci/rescan`) or a replug. The bridges' own config is
proxied as well, so the reset never reaches the GPU. On a dead TB eGPU go
straight to cutting the enclosure's 12 V.

### The enclosure itself can fall off USB4

Signature: `thunderbolt 0-N: device disconnected` plus `retimer disconnected`,
then `pcieport 0000:2c:00.0: Unable to change power state from D3cold to D0,
device inaccessible`, `lspci` still listing the card while its config reads
`0xff`, and `/sys/bus/thunderbolt/devices/` reduced to the host routers. Only a
physical replug brings it back; it re-enumerates on its own within a minute, no
rescan needed. `VC save buffer size does not match @0x100` from the nvidia probe
belongs to the same picture — the proxy is returning inconsistent capability
reads. Check this before blaming the card for a "regression": the card did not
change, the link went away.

### NEVER `remove` while a driver is bound — it is a kernel panic, not an unbind

Writing `1` to `.../remove` calls the bound driver's `remove()` on the device.
On a card that is already unresponsive the probe may have left half-init state
behind (nouveau happily binds a dead card and then prints `unknown chipset
(ffffffff)`), and the remove path dereferences garbage:

```
BUG: unable to handle page fault ... supervisor write access ... not-present page
 pci_device_remove -> device_release_driver_internal -> pci_stop_and_remove_bus_device_locked -> remove_store
```

With `kernel.panic_on_oops=1` (set for lockup auto-reboot) that oops becomes an
immediate panic + reboot and the journal dies mid-line — it reads as "the GPU
killed the machine" when the sysfs write did.

- Check first: `basename $(readlink /sys/bus/pci/devices/<addr>/driver)`.
  If a driver is bound, `echo <addr> > /sys/bus/pci/drivers/<drv>/unbind` BEFORE
  removing, or do not remove at all.
- For a dead endpoint prefer `driver_override` (next subsection) over `remove`:
  the device stays on the bus and nothing probes it.
- Treat `remove`/`rescan` as a step that can panic the box: say so before
  running it, and never bury it inside a batch of unrelated commands.

### Stop the modprobe/udev storm on a dead NVIDIA card

An enumerated-but-failing card makes udev retry forever: `71-nvidia.rules` runs
`modprobe nvidia-modeset` on every driver add, the failed probe unloads
`nvidia`, the pattern repeats (~100 failed probes/minute, `udev-worker` stuck
for minutes). It burns CPU and keeps re-probing an electrically dead card:

```bash
echo none > /sys/bus/pci/devices/0000:2e:00.0/driver_override   # verified: 106/min -> 0
```

Runtime-only and reversible (`echo > .../driver_override` clears it), and it
**does not survive a reboot** — verify `cat .../driver_override` right after
every boot in a long-dead-card situation, and reapply or add a device-specific
udev rule, because the storm restarts as soon as the PCI device is probed.
Do NOT blacklist the vendor module to stop the storm — that survives reboots
and silently keeps the card off after it has been repaired.

### nouveau grabs compute cards — check the blacklist file has BYTES

`/etc/modprobe.d/blacklist-nouveau.conf` can exist as an **empty file** (left
by a package or a failed install), which leaves nouveau free to autoload by
PCI alias. On a Volta+ compute card that means a bogus bind plus `unknown
chipset (ffffffff)`. Fix and verify content, not existence:

```bash
printf 'blacklist nouveau\noptions nouveau modeset=0\n' > /etc/modprobe.d/blacklist-nouveau.conf
wc -c /etc/modprobe.d/blacklist-nouveau.conf     # must be > 0
```

