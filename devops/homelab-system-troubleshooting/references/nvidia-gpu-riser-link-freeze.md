# NVIDIA GPU on a PCIe x4 Riser: Intermittent Link-Fail Freeze

Class pattern: a NVIDIA datacenter GPU (V100/A100/etc.) mounted on a PCIe
riser (x4/x8, often x4->m.2/OCuLink) that intermittently loses electrical
communication. The system freezes and needs rebooting, but it is NOT thermal.

## Identify — the signature is a driver that can't talk to a present GPU

- `lspci` STILL shows the GPU (it is enumerated), but the driver cannot
  communicate: `NVRM: No NVIDIA GPU found` in `journalctl -k`, and
  `nvidia-smi` fails with "couldn't communicate with the NVIDIA driver".
- The GPU goes down in SOME boots and works in others: correlate per-boot,
  `journalctl -k -b $N | grep -c 'No NVIDIA GPU found'`. A boot with thousands
  of hits = the link was dead the whole time. A later boot with `nvidia-smi`
  healthy = intermittent link, not a dead card.
- Check the link width: `cat /sys/bus/pci/devices/0000:01:00.0/current_link_width`.
  A riser that only delivers x4/x8 is fragile and the top suspect.
- Rule out thermal, RAM and disk before concluding the GPU link: read
  `nvidia-smi` temperature (a working GPU idles ~30-40C; cooling is irrelevant),
  EDAC `ce_count`/`ue_count` (should be 0), and check there are NO storage
  `I/O error`/`blk_update` lines in any recent boot. If all clean and the GPU
  probe fails intermittently, it is the electrical link.
- Establish the GPU's OWN PCIe path before blaming any co-occurring device.
  The V100 lived at `0000:01:00.0` on a direct root riser (x4), while the NVMe
  that failed to mount that same boot lived behind the USB4 dock
  (`2e:00.0`, `ASM2464`). "GPU froze AND NVMe didn't mount" is NOT one fault
  — it is two independent hardware failures in the same boot:
  `lspci -nn`, then read `current_link_width`/`current_link_speed` for the
  device you are interrogating, and note whether it is on a root riser or
  behind a dock/USB4/Thunderbolt switch. A GPU on its own riser is never
going to be caused by (or fixed by) the USB4 storage problem.

## Two variants: link dead the whole boot vs link that drops WHILE running

The "can't talk to a present GPU" signature above is the link-dead-all-boot
variant. The other one is harder to see because the GPU was healthy and in use
when it happened:

```
NVRM: Xid (PCI:0000:01:00): 79, GPU has fallen off the bus.
NVRM: GPU 0000:01:00.0: GPU has fallen off the bus.
NVRM: Xid (PCI:0000:01:00): 154, GPU recovery action changed from 0x0 (None) to 0x1 (GPU Reset Required)
```

After that `lspci` still lists the card, `nvidia-smi` answers `No devices were
found` on every poll, and **the box can wedge minutes later at idle, with nothing
using the GPU** — 3 min 48 s measured between the Xid and a total, traceless
halt. So when a silent halt looks like it has no cause, grep the whole preceding
boot (`journalctl -b -1 | grep -iE 'NVRM|Xid|fallen off|AER'`), not just the last
seconds. AER counters (`aer_dev_correctable` / `aer_dev_uncorrectable` in the
device's sysfs dir) usually read all-zero even so — the drop is not
AER-reportable, so zero counters are NOT evidence against the link.

Do not promote it to a verdict off one event: the same Xid 79 has appeared in
boots that then ran a full day and shut down cleanly. Report it as "the
strongest lead for this halt", keep the other suspects ranked, and say which
observation would confirm it. Recovery: once Xid 79 is on a fallen-off link, the only reliable move is a cold
reboot / power cycle. Stop CUDA clients and any `nvidia-smi` poller so they do
not keep the usage count nonzero, but DO NOT try to hot-detach a dead endpoint:
with the link down (`current_link_width=63`/`0x3f`, `current_link_speed=Unknown`,
config header `0x7f`, or `No devices found`), writes to
`/sys/bus/pci/devices/<bdf>/unbind`, `/remove`, `/reset` and root-port SBR all
block in D-state (unbind warns `nvidia_dev_put ... non-zero usage count`); they
cannot be killed without a reboot and drag the load average up. `nvidia-smi -r`
also cannot reach a card that is off the bus. For a live/enumerated endpoint
(BAR/firmware recovery, link intact) unbind before `remove`, per the parent
skill's `pci_device_remove` warning; that sequence is not a recovery for Xid 79.

## Not thermal: confirm it was a hard lockup, not load

A GPU-link freeze is a hard lockup with NO resource preamble. Before assuming
load/thermal/OOM, confirm the freeze-watch forensics show a clean last snapshot
(load~0.5, swap empty, disk idle, PSI low) with the journal stopping abruptly
right after — that is a kernel wedged waiting on a link, not CPU/RAM/IO
pressure. The freeze-watch snapshots rotate per-boot
(`/var/log/freeze-watch.<bootid>.log`, `prevboot.log` = the crash boot); the
last snapshot before a clean-cut journal is the strongest "hard lockup" evidence.

## The amplifier: nvidia-cdi-refresh.service infinite restart loop

The NVIDIA CDI unit (`/usr/lib/systemd/system/nvidia-cdi-refresh.service`,
`Restart=always`) retries the failed GPU probe every ~1 second. Each cycle
runs nvlink init/teardown in the kernel and probes a half-dead endpoint. Over
minutes this is thousands of heavy kernel/PCIe operations reading an endpoint
that does not answer, which stalls the whole system (desktop unresponsive) even
when the GPU failure alone would not. It is the difference between "GPU down"
and "machine freezes". Its restart counter (`restart counter is at N`) and the
`nvidia-nvlink` init/unregister spam are the fingerprint.

Fix loop: once the link is repaired the unit succeeds once and stops. To stop
it thrashing a dead GPU before the physical fix, rate-limit/`systemctl mask` it
(needs root). Do not read the loop as a driver bug.

## Diagnostic blind spot: `pci=noaer` mutes PCIe link errors

If the kernel command line includes `pci=noaer` (or `pcie_aspm=off`), PCIe
recoverable link/uncorrectable errors are NOT logged — the AER/XID evidence for
a dropping riser link is gone. To diagnose a riser link fault, remove
`pci=noaer` from GRUB so the next failure writes AER/XID and confirms it.

## Reconciliation: clean shutdown logs are not a hard crash

A freeze the user "forces" a restart from often ends in a CLEAN systemd
shutdown (`Reached target reboot.target`, `Journal stopped`, no oops/panic in
pstore). That is the ACPI power-button path (`systemd-shutdown`), not a kernel
panic. Before chasing a panic post-mortem, confirm: pstore empty AND clean
shutdowns → it is a user/ACPI reboot of a wedged-but-alive kernel; look at what
thrashed the kernel (GPU CDI loop, half-dead endpoint) instead of the journal
stop itself. A short boot that cleanly reboots seconds after start is the same
story repeating.

## sysrq-w "Show Blocked State" is a snapshot, not a hang verdict

The D-state task dump from `sysrq: Show Blocked State` shows whatever processes
happened to be doing I/O at that instant (filemap/ext4 reads, autofs `df`), and
most re-run `wait_for_completion_timeout` (they recover). Do not read a handful
of I/O-waiting tasks as a disk hang. Use it to see WHICH driver is waiting, not
as proof the disk is frozen — check the backtrace functions for the real waiter.

## Fix

- Physical (durable): re-seat the GPU and its riser and the power cable.
  Disturbing the card (e.g. re-working cooling) can loosen the fragile x4 riser.
- Software (root, diagnostic): drop `pci=noaer`; rate-limit/mask the CDI refresh
  loop. Re-enabling AER is what turns the next intermittent failure into a log.
