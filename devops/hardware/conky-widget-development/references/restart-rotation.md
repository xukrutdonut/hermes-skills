# Restarting the whole conky fleet ("detén conky y rearrancalo")

Hard-won recipe (belongs in SKILL.md → `## Restarting / verifying a running
fleet`; fold it in when the read-before-write guard allows).

A plain "stop and restart conky" request means re-rotate the FULL fleet — the
orchestrator `~/.config/conky/start_all_conky.sh` owns 8 instances
(khazaddum, rpi1, rpi2, rpi4, rpi3b, openrouter, lmstudio, containers). There is
a helper `~/.config/conky/stop_conky.sh` that kills only `conky -c conky_*`.

## The trap: flock fd 200 is inherited by everything

`start_all_conky.sh` does `exec 200>"$LOCKFILE"; flock -n 200` on
`/tmp/start_all_conky.lock`. Every child it spawns — the watchdog subshell, the
`fetch_*` daemons, and each `setsid conky -c …` — INHERITS fd 200. So the lock
stays held while ANY of those live, and the next run exits immediately with
`Another start_all_conky script is already running.` (seen verbatim, and a naive
relaunch on top of a running fleet hits exactly this).

## Correct order

1. Kill the watchdog FIRST — `pkill -f '[s]tart_all_conky'`. The bracket is
   MANDATORY: `pkill -f "start_all_conky.sh"` matches the invoking shell's own
   cmdline (and any Hermes wrapper echoing it) and SIGTERMs your own command
   mid-script (exit -15, rest of the script never runs). Same for every
   `pkill -f`/`pgrep -f` here.
2. `bash ~/.config/conky/stop_conky.sh` → "Conky detenido."  (kills the 8
   `conky -c conky_*`).
3. Kill the orchestrator-owned fetch daemons, which also hold fd 200:
   `pkill -f '[f]etch_(hailo|lmstudio|openrouter|containers)'`.
4. Confirm the lock is actually free before relaunching:
   `fuser -v /tmp/start_all_conky.lock` → nothing left but your own caller PID.
   If holders remain, identify them with
   `fuser /tmp/start_all_conky.lock` then `ps -o pid,ppid,cmd -p <pids>`.
5. Relaunch via `terminal(background=true)`, cmd
   `bash ~/.config/conky/start_all_conky.sh >> ~/.local/share/conky/conky_start.log 2>&1`.
   Never prefix with `setsid`/`nohup`/`&` (Hermes terminal guard rejects the
   wrapper outright) and never pipe stdout (orphan watchdog inherits the pipe).

## Trap: your own command line contains the patterns

`stop_conky.sh` runs `pgrep -f "conky -c.*conky_"`, so ANY shell whose cmdline
contains that literal string gets SIGTERM'd — including the Hermes terminal
wrapper, which echoes the whole command into its own argv (and appends a
`__hermes_*` trailer containing it). Symptom: one combined command returns
`exit_code: -15` mid-script and the later steps silently never ran. Keep
`conky -c` / `conky_*` out of the command text: drive steps in separate calls and
match instances with `ps -eo cmd | grep '[c]onky -c '` only in a call that does
no killing, or kill by explicit PID.

Also: `start_all_conky.sh` does NOT respawn `fetch_openrouter_stats.py` /
`fetch_containers_stats.py` on its own before relaunch, but the killed watchdog
leaves them reparented to `systemd --user` (PPID 1) still holding fd 200 — kill
those PIDs explicitly or the lock stays busy. `fetch_rpi_stats.sh` IS a systemd
unit (`fetch-rpi-stats.service`): leave it alone, don't pkill it.

## Daemons NOT to touch (systemd user units, not orchestrator children)

`arc-gpu-daemon`, `npu-daemon`, `fetch-rpi-stats` (`fetch_rpi_stats.sh`),
`khazad-diskio-daemon`. Check with
`systemctl --user list-units | grep -i conky`. Leave them running; start_all does
not manage/restart them, and killing them just adds breakage to a chore that
should be a no-op for them.

## Verify (GUI-free, no screenshot)

- Instances back: `pgrep -af '[c]onky -c'` → 8 lines.
- Watchdog alive: `pgrep -af '[s]tart_all_conky'` → exactly 1.
- Windows actually mapped — a stronger check than pgrep, and it needs the
  session env explicitly:

      export XAUTHORITY=/run/user/1000/.mutter-Xwaylandauth.<newest> DISPLAY=:0
      wmctrl -l | grep -ci conky     # → 8

  `wmctrl` requires XAUTHORITY to point at the current mutter auth file
  (`ls -t /run/user/1000/.mutter-Xwaylandauth.* | head -1`); without it you get
  no output at all, which looks like failure but is just auth.
- Startup log should end with `All Conky instances initialized.` and the 8
  `Started conky_<name>` lines: `tail -20 ~/.local/share/conky/conky_start.log`.

## Note on the script's variable

The orchestrator's instance map is a bash associative array named
`CONKY_INSTANCES` (not `WORKSPACES` as the SKILL.md migration section calls it).
Grep for `CONKY_INSTANCES` when wiring a widget.
