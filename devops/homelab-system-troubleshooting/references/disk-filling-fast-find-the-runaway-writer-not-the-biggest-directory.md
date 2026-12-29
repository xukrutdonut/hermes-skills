# Disk Filling Fast: Find the Runaway Writer, Not the Biggest Directory

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


When `df` shows a filesystem jumping tens of GB in minutes, stop guessing with
`du` on the whole tree — look for a file that is *growing right now*:

```bash
S1=$(stat -c%s "$F"); sleep 5; S2=$(stat -c%s "$F"); echo "$S1 -> $S2"
du -sh --apparent-size "$F"; du -sh "$F"   # apparent (logical) vs allocated
df -h / | tail -1
```

- **Sparse/oversized files**: `--apparent-size` reports the logical size (e.g.
  1.3 TB) while plain `du` reports real blocks (e.g. 791 GB). Report both; the
  allocated number is what `rm` frees.
- Find the writer before deleting: `docker stop <c1> <c2>` (or kill the PID),
  then re-run the two `stat` reads. Size stable = you found it. Stopping the
  container is faster and safer than chasing the process with `fuser`/`lsof`
  and works even when the process is wedged.
- Back up the adjacent state file (e.g. a sqlite DB holding the same data) to
  the home partition *before* `rm -rf` the runaway path — the directory name is
  often the only pointer to what you are about to lose.
- Root-owned data under `~/.config/<app>` needs `echo <sudopass> | sudo -S -p ''`
  for the `du`/`rm` half of the commands.
- Verify after: `df -h /` and one functional check of the service that owned the
  file (not just "it restarted").

An index/database process that is killed or overlapped mid-write is the usual
author: a second writer plus a corrupt index produces both the runaway file and
the disk-full crash. Serialize the writers (stop the timer before any manual
run) as prevention.

