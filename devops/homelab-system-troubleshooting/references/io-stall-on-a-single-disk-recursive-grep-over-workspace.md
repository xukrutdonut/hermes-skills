# IO stall on a single disk: recursive grep over `~/workspace`

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Khazad-dum has ONE SATA M.2 holding /, /home, docker and `~/workspace` (107 GB,
including several 27 GB GGUF files). A plain `grep -r` over `~/workspace` (or
any `find`/`du`/`baobab` sweep of it) saturates that disk: `/proc/pressure/io`
`full avg10` reached 70 %, 17 tasks sat in D-state (dockerd, jbd2/sda2,
systemd-journald all blocked on `filemap_fault`), and the desktop stopped
responding. Killing the grep dropped `full avg10` to 11 % in seconds. Verified
live 2026-11-07; the same signature (PSI io full 86-91 % + gnome-shell
"unresponsive" every 3 min) preceded the silent reboot at 10:01 that day.

Rules:

- Enforcement is now automatic (2026-11-07). `sda` runs **BFQ**
  (`/etc/udev/rules.d/60-iosched-bfq.rules` + `/etc/modules-load.d/bfq.conf`)
  because `mq-deadline` ignores `ionice`. `io-stall-guard.service`
  (`/usr/local/sbin/io-stall-guard.py`, log `/var/log/io-stall-guard.log`)
  polls PSI every 5 s: at `full >= 40 %` for 15 s it puts the top readers and
  writers into IO class idle; if the stall persists 60 s at `>= 50 %` it
  SIGSTOPs them and SIGCONTs once PSI drops below 15 % (max 10 min; paused
  PIDs are persisted in `/run/io-stall-guard.paused` so a guard restart resumes
  them). Desktop-critical comms are never touched (systemd, journald, dockerd,
  containerd, jbd2, Xorg, gnome-shell, dbus, postgres).
- Measured A/B with 3 `grep` readers over a 27 GB GGUF: an 8 MB O_DIRECT read
  from the "desktop" side went from 188 ms worst case (readers best-effort) to
  33 ms worst case (readers in idle class); medians 35 vs 29 ms.
- Never `grep -r`, `find -exec`, `du -sh` or a disk-usage GUI over
  `~/workspace`. Use `search_files` (ripgrep, skips binaries, bounded) and
  exclude `*.gguf *.tar *.zip *.img`. One runaway grep read 4 GB in 53 s.
- Diagnose with `cat /proc/pressure/io` first: `full avg10 > 40` means a
  system-wide stall, not a busy app. Attribute it with per-PID
  `/proc/PID/io` deltas (`/usr/local/sbin/freeze-watch-extra.py`). Do not
  hand-roll the delta by joining two `/proc/PID/io` snapshots with `join` —
  the column offsets shift with the comm field and the arithmetic prints
  negative rates that look like a broken probe; use `pidstat -d 3 2` (top
  `kB_rd/s` per process) or the bundled script.

- Network filesystems on the box are part of the same failure: an sshfs
  mount into a Pi that is saturating its own array puts every process that
  touches it in D-state and can hard-freeze the session. If such mounts
  exist, remove them before blaming the local disk (see the GlusterFS
  reference for the autofs-safe removal).
- `kernel.hung_task_panic=1` with `hung_task_timeout_secs=120` converts a
  2-minute disk stall into a panic, and because journald cannot fsync during
  the stall the panic leaves NO trace in the journal — it just looks like a
  silent reboot ~75 s after the last log line. Keep `hung_task_panic=0` and
  the 300 s warning (`/etc/sysctl.d/99-khazad-io-stall.conf`).
- Cap writeback: `vm.dirty_bytes=1G`, `vm.dirty_background_bytes=256M`.
  With 94 GB RAM the default `dirty_ratio=20 %` allows ~19 GB dirty pages and
  the resulting flush storm blocks every task for minutes.
- `freeze-watch.sh` now also logs `disk:` (per-device IOPS/MB/s),
  `dstate:` (blocked tasks) and `io-top:` (writers >1 MB), and fires
  `sysrq-w` (blocked-task stacks into the journal) when io full avg10 > 40 %,
  rate-limited to once per 5 min. `temps:` no longer carries the
  `(high/crit)` suffix, so parsing it cannot mistake the 105 °C limit for a
  reading.
- Depth (PSI threshold table, iostat signature of a directory walk vs a big
  sequential read, silent-reboot vs manual power-off discrimination):
  `references/io-stall-attribution.md`. Re-runnable sampler:
  `scripts/freeze-watch-extra.py` — install to `/usr/local/sbin` and call it
  from `snapshot()`.
- A silent reboot is NOT evidence that "nothing happened", and not evidence of
  a manual power cycle either: compare the last journal line of the previous
  boot with the new boot's real kernel start (`dmesg -T | head -1`). A gap of
  roughly the watchdog timeout plus POST means the hardware reset itself, i.e.
  a genuine hang. `hung_task_panic=1` belongs to the hard-lockup playbook, but
  it also turns a two-minute disk stall into that silent reboot — keep it at 0
  on a box that sees IO storms and let the iTCO watchdog cover true lockups.

