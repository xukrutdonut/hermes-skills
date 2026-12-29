# Disk / SSD health check (suspect drive)

Use when a drive "goes slow", throws SMART warnings, or you must decide
usable-vs-failing. Read-only checks first; never write to a disk you have not
confirmed empty (see Pitfalls).

## Inventory / topology (non-destructive)
- `lsblk -o NAME,SIZE,FSTYPE,TYPE,MOUNTPOINT,SERIAL,MODEL`
- `cat /proc/mdstat` and `sudo vgs`/`sudo pvs` if LVM is in play
- `sudo blkid`, and grep `/etc/fstab` for the disk's UUID/label
- Goal: know which disks are in RAID, which are mounted, and which are
  orphaned/unassociated before touching anything.

## SMART
- `sudo smartctl -a /dev/sdX` for the attribute table; `sudo smartctl -l error`
  for the ATA error log (each entry's registers: `ER=40` means UNC,
  uncorrectable read).
- Attributes that matter: Reallocated_Sector_Ct, Reallocated_Event_Count,
  Current_Pending_Sector, Offline_Uncorrectable, UDMA_CRC_Error_Count,
  Available_Reservd_Space / Percent_Life, Power_On_Hours, and the headline
  "ATA Error Count".
- A single absolute number is hard to judge: compare against a known-good
  SIBLING of the same model/firmware on the same or a similar host. The sibling
  is the baseline.
- Self-tests: `sudo smartctl -t short`, then `-t long`; abort a stuck one with
  `sudo smartctl -X`. Results: `sudo smartctl -l selftest`.

## Link / mount state
- `cat /sys/block/sdX/device/queue_depth` — a value of 1 means NCQ is off.
- `cat /sys/block/sdX/queue/scheduler`, `.../queue/rotational`
- `sudo hdparm -I /dev/sdX | grep -iE "Trim|NCQ|Speed|DMA"`; `lsblk -D` for
  discard/TRIM capability.
- Check `/etc/udev/rules.d/*ncq*` — a udev rule that disables NCQ sets
  queue_depth=1 on EVERY matching disk and caps concurrent/mixed throughput.
  Do not blame the drive for "reduced speed" before ruling this out.

## Filesystem metadata (ext4)
- `sudo e2fsck -fn /dev/sdXn` — read-only, non-destructive metadata check.
- Inspect what is actually on it before any write test:
  `sudo mount -o ro /dev/sdXn /mnt/_chk && sudo du -sh /mnt/_chk; ls -la /mnt/_chk`.

## Speed
- Read: `sudo hdparm -tT /dev/sdX` (buffered + cached), plus fio sequential and
  random reads for IOPS.
- Write: fio or `dd ... oflag=direct`. Use `--ioengine=psync` for writes (see
  pitfalls about libaio). A SHORT write burst measures only the SLC cache; to
  see real sustained throughput you must write hundreds of GB (see the QLC
  collapse pitfall).

## Surface + stress
- Full read scan: `sudo badblocks -sv /dev/sdX` — read-only, ~340 MB/s so about
  one hour per TB. Zero bad blocks plus no `I/O error`/`medium error` in dmesg
  means the surface is currently intact.
- To truly scrub a suspect disk, a destructive write+verify pass forces
  reallocation; it takes hours and erases the disk — offer it, do not run it
  unprompted. `badblocks -w` defaults to FOUR patterns (0xaa, 0x55, 0xff, 0x00),
  each a full write pass followed by a full read+compare pass — roughly 2-4 h
  PER pattern on a 1 TB SATA SSD. One pattern usually validates a suspect drive;
  gate the rest with `-t 0xaa` so you are not committed to a 6-8 h run.
- badblocks progress `%` counts only the CURRENT pattern's WRITE phase; the
  read+compare phase that follows shows no percentage. A `%` that 'looks like it
  is reading' may still be writing — confirm direction with
  `iostat -dky 3 2` (compare kB_read/s vs kB_wrtn/s) instead of guessing.
- Launch long scans detached so they survive the SSH call:
  `sudo nohup badblocks -wsv -t 0xaa /dev/sdX > /tmp/bb.log 2>&1 &`. Monitor with
  `tail -c 200 /tmp/bb.log | tr '\b' ' ' | tr -s ' '` — never `grep` the raw
  log; its thousands of backspace bytes flood the output buffer.
- AFTER any stress pass, re-read the critical SMART counters. Unchanged
  counters = the damage is historical; counters climbing = actively failing.

## Pitfalls
- NEVER point a raw-device write at a disk you have not confirmed blank:
  `dd if=/dev/zero of=/dev/sdX` or `fio --filename=/dev/sdX --rw=write` writes
  at offset 0 and destroys the partition table AND the ext4 superblock. Test on
  the PARTITION (`/dev/sdXn`) or a temp file inside a mounted fs; only target the
  whole disk once it is known empty.
- fio with `--ioengine=libaio --iodepth>1` on a device whose queue_depth is 1
  reports 0.0 MB/s — a false "writes are broken" reading, not a disk fault.
  Use `--ioengine=psync`, or confirm with `dd ... oflag=direct`. Same trap on
  reads when iodepth exceeds queue_depth.
- Cheap SATA SSD controllers report non-standard/duplicated raw SMART values —
  the SAME raw figure can appear for Reported_Uncorrect, UDMA_CRC_Error_Count and
  Program_Fail_Count_Chip. Treat those as unreliable; trust
  Reallocated_Sector_Ct, Reallocated_Event_Count, Available_Reservd_Space, and
  the LIVE behaviour (surface scan, speed, self-test, clean dmesg).
- ATA error-log entries carry a "lifetime" power-on-hour stamp. Errors clustered
  at one lifetime value = a single past incident (often a bus/power event, e.g. a
  flaky SATA HAT), not ongoing decay.
- A read-only badblocks pass finds currently-unreadable sectors but does NOT
  force remapping; it can come back clean on a disk with real historical wear.
- Cheap DRAM-less QLC/TLC SATA SSDs (e.g. Kingston P3/NV 1 TB) burst at
  ~250-400 MB/s while their SLC cache holds (the first ~100-200 GB) then COLLAPSE
  to ~60-130 MB/s for the rest of a large sustained write. This is normal drive
  behaviour, NOT degradation — the same-model sibling does it too. When a user
  reports 'the speed dropped', check whether the workload was one long sustained
  write before blaming the drive: the fix is expectation, not the disk.
- Watch `Temperature_Celsius` during a multi-hour stress run (`smartctl -A`): a
  bare SATA SSD can sit at 63-67 C, near its ~70 C limit, and throttle. Rising
  temperature is a plausible contributor to falling throughput on a long run.

## Verdict framing
Report two axes: current functional state (speed, surface, self-test, live
errors) versus historical wear (SMART). A disk can be "functional today with
significant past damage" — usable for non-critical/scratch, not for unique data.
