# Silent halt: the box stopped and left no kernel trace

Use when the session froze / the box was power-cycled but `journalctl` shows no
panic, no hung_task, no OOM near the stop, pstore has no new record and
`/var/crash` has no vmcore. Run this BEFORE theorising about hardware and
before re-running the IO-deadlock analysis of `kernel-panic-postmortem.md`: a
halt with a healthy snapshot 15 s before the stop is a different class, and
re-blaming swap/xe wastes the session.

The method: prove the kernel never panicked, prove the OS was not stalled at the
instant of death, then attack the platform top-down.

## 1. Classify how each boot ENDED

```bash
journalctl -b -N -o cat | tail -40 | grep -E "systemd-shutdown|Journal stopped|Reached target (Power-Off|Reboot)"
```

Presence = orderly user reboot. Absence = that boot died. Sweep the history:
`for b in $(journalctl --list-boots --no-pager | awk '{print $1}' | tail -20); do ...; done`.

Pitfall: do not classify by `tail -3`. The last lines of a dead boot are usually
a failing service (`nut-driver@...`, `zotero-native.service`) or whatever the
journald flush caught, and a clean boot shows the same lines right before
`systemd-shutdown` takes over. Only the shutdown signature decides.

## 2. Prove the capture path was armed and did not fire

```bash
cat /sys/kernel/kexec_crash_loaded              # 1 = kdump kernel reserved
sysctl kernel.panic_on_oops kernel.hardlockup_panic kernel.softlockup_panic
ls -la /var/crash/*/vmcore 2>/dev/null          # kdump panics land here
journalctl -k --no-pager | grep -ci "Kernel panic"
journalctl -k --no-pager | grep -ic "Machine Check\|mce: \[Hardware Error\]"
```

Crash kernel loaded + `panic_on_oops=1` + `hardlockup_panic=1` + no vmcore and
no panic line = the kernel never panicked; the NMI watchdog did not even fire.
Pitfall: a naive `grep -i mce` also counts EDAC driver-probe lines (`EDAC MC:`,
`caller igen6_probe`), which are init chatter, not errors — only
`mce: [Hardware Error]` is a real machine-check.
That negative is the most informative result of the whole workflow (an OS-level
hang panics or at least writes pstore). It is only meaningful once you have
confirmed kdump/kexec is armed and the panic flags are on — check first, then
report it.

## 3. Read the last freeze-watch block (state ~15 s before death)

`/usr/local/sbin/freeze-watch.sh` snapshots every 15 s with fsync into
`/var/log/freeze-watch.log`, archives the previous boot's tail to
`freeze-watch.prevboot.log` and `freeze-watch.<boot_id>.log`, and dumps trimmed
blocks to `freeze-watch.old.log`. The LAST block of the per-boot file is the
pre-mortem snapshot.

```bash
grep -n '^=====' /var/log/freeze-watch.<boot_id>.log | tail -3   # block offsets
sed -n '<offset>,+35p' /var/log/freeze-watch.<boot_id>.log | cut -c1-260
```

Read four lines: `load`, `psi` (io `full`), `mem` (avail), `dstate` (task names
after each pid), plus `disk`, `temps`, `top-rss`. `dstate: 0` + no io `full`
growth + disk near 0 iops + normal temps means the OS was not stalled — nothing
in the kernel was waiting on anything, and it died anyway. Say that explicitly
instead of re-deriving an IO theory. A block that ends with a completed
`kmsg-tail:` and a blank line is finished; the gap to the next expected block is
the width of the death window.

## 4. Check the hardware watchdog before blaming the OS

```bash
wdctl | head -8                                 # armed? "Tiempo restante" counts down
sysctl kernel.watchdog; grep -rn RuntimeWatchdogSec /etc/systemd/system.conf /etc/systemd/system.conf.d/
```

An armed iTCO/systemd watchdog (e.g. RuntimeWatchdogSec=60s) must reset the box
within a minute of a full hang. If the user had to press the button, either the
firmware does not route TCO to reset (common on GEEKOM/mini-PC AMI builds) or
the failure took the PCH/power path with it. Report it as a discriminator to
confirm on the next event ("did it come back by itself?"), not as proof.

## 5. Do not accept EDAC=0 as exoneration of the RAM

```bash
for f in /sys/devices/system/edac/mc/mc*/{ce,ue}_count /sys/devices/system/edac/mc/mc*/dimm*/dimm_{ce,ue}_count; do [ -e "$f" ] && echo "$f=$(cat $f)"; done
```

On a consumer platform (igen6_edac on Core Ultra, no ECC) these counters only
show what the memory controller can flag; single-bit flips in the DIMMs go
unnoticed. Zero means "no detectable errors logged", never "the memory is fine".
State the caveat, or the user strikes RAM off the list unjustifiably.

## 6. Rank platform causes by the shape of the event

| observation | first suspect |
|---|---|
| dies while idle (load < 3, nothing in D, long/random uptime) | package C-states / SoC-IMC voltage; RAM timings at XMP |
| dies under load or when the dGPU works | PSU/VRM budget (mini-PC brick + eGPU is a real ceiling) |
| periodic-service or USB-hotplug churn visible right at the cut | xHCI/USB stack or the driver bound to the disappearing device |
| `perf: interrupt took too long` ratcheting `perf_event_max_sample_rate` down across the boot, plus a Bluetooth/USB reconnect loop minutes before the cut | IRQ storm from the USB/SoC stack (measured marker, not noise) |
| MCE / `[Hardware Error]` present | CPU/PCIe — hardware, read the bank |

Discriminators, cheapest first:

1. C-states: add `intel_idle.max_cstate=2` to `GRUB_CMDLINE_LINUX_DEFAULT`,
   `update-grub`, observe 48 h. Release C-states as suspect only after a whole
   day at C2-ish survives. A tunable under test is a hypothesis: a freeze that
   recurs WITH it active disproves it — release the suspect AND restore the
   tunable (no point keeping a performance-taxing flag that failed).
   Discriminate classes by the per-boot blocked-state dump count first: the
   I/O-deadlock class leaves tens of dumps (blocked-task sets repeating),
   the silent class leaves ZERO the day of the death — one box can alternate
   between both classes in the same week, and only the dump count separates
   them.
   PITFALL (Khazad-dum): `freeze-watch-extra.py` (the `freeze-watch.service`
   extension) fires `sysrq-w` on purpose (`echo w > /proc/sysrq-trigger`, line
   ~119) whenever it measures io-full, so the `sysrq: Show Blocked State`
   blocks in the journal are snapshots the monitor REQUESTED, not organic
   stalls. Do not read a D-state stack in them (e.g. a model file in
   `filemap_fault`) as the cause of the halt — check whether `freeze-watch`
   caused it before building any IO theory. The same monitor writes the real
   signature in the freeze-watch.log premortem (step 3).
2. RAM: `apt install memtest86+` (it ships as a boot entry, not a CLI), run a
   full pass at the current XMP/EXPO rate and a second with the profile off
   (JEDEC). Failing only at the tuned rate = timings, not hardware; 2x48 GB DDR5
   on a mobile SoC is already above comfortable.
3. Capture path: `echo c > /proc/sysrq-trigger` (root; interactive here) to prove
   a vmcore really lands in `/var/crash`; if it does not, raise `crashkernel=`
   (1 GB reserved with 96 GB RAM is thin) so the next hang yields data.
4. BIOS: compare the `DMI:` line's BIOS version/date with the vendor's latest;
   unresolved ACPI symbols in `journalctl -k -b 0 | grep -i "ACPI BIOS Error"`
   (e.g. `_SB.UBTC.*` on USB4/TB paths) argue for a flash.

## 7. Fix the noise that masks the signal

```bash
journalctl -b -N --no-pager | grep -c "<unit>.service: Failed to start"
journalctl -b -N --no-pager | grep -c "<unit>.service: Main process exited"
```

Tens of thousands of lines for one unit in one boot = `Restart=always` against a
missing binary or a vanishing device, i.e. a restart every few seconds for
hours. Disable or fix them (`systemctl disable --now`, correct `ExecStart`) and
do not present them as the cause of a halt: they raise CPU/udev churn, not a
hard stop.

Same for OOM kills during the run: `Memory cgroup out of memory: Killed process
... (llama-cli) ... file-rss:19 GB` is a mmap'd model file counted against a
memory-cgroup limit, not a reason for the box to halt minutes later. Name it,
size the limit, move on.

## 8. Reporting

Same shape as the panic post-mortem: what the logs do NOT contain (with the
positive checks that make the negative meaningful), the last healthy snapshot
with its numbers and seconds-to-death, the cross-boot table (clean vs abrupt
end), then the ranked plan with one command per step, then the single question
whose answer reorders the plan (e.g. "did the RAM change come before or after
these halts?"). No adjectives, no recap of infrastructure the user knows.
