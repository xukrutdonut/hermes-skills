# Kernel panic post-mortem

Procedure for answering "why did the last kernel panic happen". Works for any
panic, and is the required first step before theorising about hardware.

## 1. Anchor the boot and the exact crash moment

```bash
journalctl --list-boots | tail -15
```

A boot whose END timestamp has no clean shutdown and is followed ~1-2 min later
by the next boot start is the crashed one. The gap is the reboot.

`journalctl -b -1` **will usually end BEFORE the crash** and look innocuous
(sshd/logind churn, no trace). Journald stops writing when the I/O that the
crash is made of stalls; the kernel dies silently. Do not conclude "no crash
there" from a clean journal tail — go to pstore.

Two things worth checking in the journal itself before pstore:

- Treat `sysrq: Show Blocked State` as a point-in-time snapshot of tasks in
  D state, not proof that a particular wait was permanent or caused the crash.
  Compare its timestamp with the incident, check whether it was deliberately
  generated, and seek repeated stacks or an actual timeout before inferring a
  prolonged stall. An old `drm_atomic_helper_wait_for_flip_done` frame alone
  does not establish a graphics hang or a later crash's cause.
- Do not infer that the kernel, PID 1 or SSH stayed alive just because the
  hardware watchdog did not reset: verify the watchdog's effective setup and
  independently test responsiveness; a platform-level failure is also possible.
- `dmesg` as a normal user answers `fallo al leer el buffer del núcleo` where
  `kernel.dmesg_restrict=1`; `journalctl -k` reads the same ring for the current
  boot without sudo, and `journalctl -b -1 -k` for the crashed one.

## 2. Read the pstore record (the only source for the final minutes)

`systemd-pstore` harvests the EFI pstore on boot, so `/sys/fs/pstore/` is empty
and the record lives in `/var/lib/systemd/pstore/<epoch>/<id>/dmesg.txt`.

```bash
sudo -s ls -1dt /var/lib/systemd/pstore/*/ | head -6
date -d @<epoch>            # the dir name IS the epoch of the crash
sudo grep -nE "Kernel panic|Oops|BUG:|RIP:|Machine Check|hard LOCKUP" \
     /var/lib/systemd/pstore/<epoch>/<id>/dmesg.txt | head -40
```

The file is the EFI record split into parts and rejoined **out of order**
(`Panic#1 Part17` is line 1, `Part1` holds the panic). Grep for the panic line,
then `sed -n 'A,Bp'` around it — never read it top-to-bottom and assume the
chronology.

Root is required (`/var/lib/systemd/pstore` is 0700 and `sudo -S` cannot expand
globs before the privilege change — pass the pattern to `sudo` or use `find`).

## 3. Classify before explaining

`Kernel panic - not syncing: <reason>` is the whole classification:

| reason | meaning |
|---|---|
| `hung_task: blocked tasks` | watchdog fired, not a hardware fault. Config killed the box. |
| `Fatal exception` | real oops in kernel context (read the RIP/Call Trace above it). |
| MCE / `Machine Check` | hardware. Rare — absent here even in genuine GPU hangs. |

For `hung_task`, always print the two lines that name victim and culprit:

```bash
grep -E "INFO: task .* blocked for|is blocked on a mutex|^task:" dmesg.txt
```

`task: X is blocked on a mutex likely owned by task Y` is the single most
informative line in the dump. **The task that trips the watchdog is usually not
the culprit** — it is an innocent synchronous reader that happened to cross the
120 s line. Report both roles explicitly, or the answer will blame the wrong
component.

Also: `Show Blocked State` dumps can come from a deliberate test unit
(`systemctl cat hang_test*.service`) rather than the detector — check before
treating them as organic.

## 4. Get the config that converted a stall into a reboot

```bash
sysctl kernel.hung_task_panic kernel.hung_task_timeout_secs vm.min_free_kbytes
```

`hung_task_panic=1` + `timeout=120` means one 2-minute I/O stall = reboot.
That is a config choice, not a fault: say so, and offer `=0` first.
Do not promise that enabling `hung_task_panic=1` or kdump will capture every
freeze: the detector needs a detectable blocked task, and a hard lockup may
prevent detection or dumping. Enabling it can also reboot the machine for a
prolonged recoverable wait; check effective values and validate the kdump
path before proposing that trade-off.

`sysctl <key>` shows the **effective** value and is the only trustworthy read:
a pile of `99-*.conf` files from earlier debugging sessions apply in
alphabetical order and the last one wins, so a fix documented in
`99-...-io-stall.conf` is silently undone by a later `99-lockup-panic.conf`
that re-arms `hung_task_panic=1`. Diagnose with
`grep -rnE "hung_task|min_free|swappiness|dirty" /etc/sysctl.d/ /usr/lib/sysctl.d/`
plus `sysctl --system | grep <file>`, consolidate into ONE file, and move the
old ones to a subdirectory (systemd-sysctl does not recurse). Same trap for
`/etc/udev/rules.d/`: two rules writing `queue/scheduler` coexist and the
higher filename wins — check both with `udevadm test /sys/block/sdX`.
After applying, prove the live values changed (`sysctl`, `/sys/block/*/queue/scheduler`,
`swapon --show`, `systemctl is-enabled zram-swap.service`); never report the
fix from the fact that the file was written.

## 5. Establish whether it is chronic, and whether it is a class

```bash
journalctl -b -1 -k | grep -c "Show Blocked State"      # dumps in that boot
journalctl -b -1 -k --no-pager -o short-precise | grep "Show Blocked State"
# same signature in earlier crashes?
for d in /var/lib/systemd/pstore/*/; do
  n=$(sudo find "$d" -name dmesg.txt | head -1)
  echo "$(basename $d) $(date -d @$(basename $d) '+%F %T') $(sudo grep -m1 -oE 'Kernel panic - not syncing: .*' $n)"
done
```

A boot with many dumps spread over hours had the stall all session: the panic
was only the moment a task crossed the threshold. Compare the blocked-task
sets of several dumps — the intersection is the real blocker. Present the
cross-crash table; a 4-of-5-same-signature table is what convinces this user.

Build the per-boot signature mechanically, never by eyeballing one dump:

```bash
for b in -3 -2 -1; do echo "--- boot $b ---";
  journalctl -b $b -k --no-pager -o cat | awk '/^task:/{n=$0; sub(/^task:/,"",n); sub(/ .*/,"",n); print n}' \
  | sort | uniq -c | sort -rn | head -6
done
```

The awk catches the `task:<name>  state:D` format that a plain grep misses
(the `task:` label and name are one token). The frequency list is the boot's
signature: same top names across boots = same class (e.g. llama-cli/rustingstrata
= GPU+swap I/O deadlock), top names that vanish and a boot with ZERO dumps =
different class entirely (silent halt — see `silent-halt-no-panic.md`).

## 6. Rule hardware in or out with measurements, not vibes

```bash
sudo smartctl -A /dev/sdX | head -30                  # Reallocated=0, wear=100
journalctl -k | grep -icE "ata[0-9]+\.[0-9]+: (hard resetting|failed command)|SError|I/O error"
```

Zero ATA/SError/I-O-error across all retained boots + clean SMART = the link and
the media are fine; the disk is merely saturated. Never hand this user a
"the disk may be failing" without those two numbers.

## 7. Measure the saturation (IOPS vs bandwidth)

`iostat -d -x 2 2 /dev/sda` (or `/proc/diskstats` deltas) and read four numbers:
`r/s`, `rareq-sz`, `%util`, `aqu-sz`.

Thousands of requests at ~4 KB with `%util>90` and `aqu-sz`≈1 is **IOPS
saturation with small random reads** — a completely different failure from
bandwidth saturation, and the fix is to remove the small-read generator, not to
add disk. Long `r_await` would be the failing-disk signal instead.

Then name the generators by syscall/byte delta (`/proc/<pid>/io`), because
`iotop` returns nothing through a sudo pipe here:

```python
# syscr/syscw/read_bytes snapshots 3 s apart, print >500 syscalls/s
```

## 8. The recurring deadlock on this box (recognise the shape)

```
kworker/..:N  Workqueue: xe-ordered-wq preempt_rebind_work_func [xe]
  xe_gpuvm_validate -> ttm_bo_validate -> ttm_tt_restore
  -> ttm_backup_copy_page -> shmem_swapin_folio -> io_schedule
```

The GPU driver parked BOs in the TTM backup pool (shmem), the kernel swapped
those folios to `/swap.img`, and the driver now waits for swap-in. If the swap
file lives on the same saturated ext4 root, that wait is minutes. Everything
synchronous on that filesystem joins in: `jbd2/sdXn` in `__wait_on_buffer`,
writeback kworkers in `blk_mq_get_tag`, app fsyncs in `folio_wait_writeback`.

The watchdog victim is typically a passive monitor reading
`/proc/<pid>/fdinfo` of a DRM client, because that path takes `xe_bo_lock`:
`xe_drm_client_fdinfo -> show_meminfo -> xe_bo_lock`. Same shape with
`amdgpu-reset-dev`/`gt-tbl-inval-job-wq` when the GPU resets instead.

Amplifiers to check and name: swapfile on the root SSD, `BFQ` on SSDs
(`cat /sys/block/sda/queue/scheduler`), `vm.min_free_kbytes` ~1 GB, and
chatty sync clients (a Google-Drive style scanner can be 90 % of the 4 K reads).

## 9. Remediation order

1. `kernel.hung_task_panic=0` — stop converting stalls into reboots.
2. Move swap off the busy root filesystem (zram or another disk); lower
   `vm.min_free_kbytes` to 256-384 MB.
3. `mq-deadline` (not BFQ) on SSDs.
4. Remove the small-read generators; collapse redundant periodic pollers.
5. Make the fdinfo reader non-blocking/timeout-bounded so it cannot be the
   task that crosses the line.
6. Restart interrupted long-running transfers by resuming them from the bytes
   already on disk (see the `resumable-data-downloads` skill), never from
   scratch: a panic leaves `.part` files intact and `-C -` continues from EOF.

## 10. Reporting shape for this user

Panic line verbatim with CPU/PID/uptime, then the dependency chain as an
ordered list of who waits on whom, then the measured numbers, then the
cross-boot signature table, then the ordered fixes, then one question about
what to apply. No adjectives, no hedging, no recap of infrastructure he already
knows. If a suggestion would change a tunable he may be testing on purpose
(he keeps deliberate hang-test units), ask before applying it.
