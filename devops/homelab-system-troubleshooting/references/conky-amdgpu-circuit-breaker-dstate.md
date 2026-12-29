# Conky Circuit Breaker — amdgpu D-State Protection

## Problem

When the AMD RX 480 driver enters a bad state (GPU reset, container killed
by watchdog, D-state processes), Conky's `get_amdgpu_val.sh` script can
hang on `cat /sys/class/drm/card1/device/gpu_busy_percent` — the read
blocks indefinitely in kernel space (process enters state D). This hangs
the entire Conky widget and can cascade to other Conky instances.

## Circuit Breaker Mechanism

The `get_amdgpu_val.sh` script (on Khazad-dum, 192.168.0.100) has a
`safe_read()` function that:

1. Checks for D-state processes related to amdgpu/card1/ttm before
   reading sysfs.
2. If a D-state process is found, creates `/tmp/conky_amdgpu_hung` (flag
   file) and runs `pkill -9 -f 'conky.*conky_khazaddum.conf'` to kill the
   Conky instance before it hangs.
3. Logs to `/tmp/conky_amdgpu_hung.log`:
   ```
   [timestamp] ALERTA CRITICA: Driver amdgpu bloqueado en el kernel
   (detectado proceso previo en estado D). Interrumpiendo repregunta
   de conky_khazaddum.
   ```

## start_all_conky.sh Integration

The `start_all_conky.sh` launcher checks for the flag file in two places:

1. **Initial launch** (line ~108): if `/tmp/conky_amdgpu_hung` exists,
   it skips starting conky_khazaddum entirely with:
   ```
   OMITIENDO conky_khazaddum: Driver AMD colgado en estado D
   ```

2. **Watchdog loop** (line ~151): the per-instance watchdog also skips
   restarting conky_khazaddum if the flag file exists, even if the
   process died.

## Auto-Recovery (added 2026-09-16)

Originally the circuit breaker was a **one-way trip**: once the flag file
was created, conky_khazaddum would never restart automatically — even
after the GPU fully recovered. This caused the user to lose the Conky
widget indefinitely after a transient GPU hiccup.

The fix adds auto-recovery to `get_amdgpu_val.sh`:

1. When the flag file exists, the script now re-checks for D-state
   processes before short-circuiting.
2. If NO D-state processes are found, the flag file is auto-removed
   (logged as "Auto-reset del disyuntor") and the script proceeds
   normally — Conky's watchdog then restarts conky_khazaddum on its
   next cycle.
3. If D-state processes ARE still found, the breaker stays tripped
   (original behavior preserved for actual hangs).

### False-positive in D-state detection (fixed 2026-09-16)

The original pre-check grep was:
```bash
ps -eo stat,args | grep -E '^[[:space:]]*D.*(card1|amdgpu|ttm)'
```

This matched kernel kworker threads like `[kworker/R-amdgpu-reset-dev]`
and `[kworker/R-ttm]` which appear in state `I<` (idle), not `D`. The
grep pattern `D.*` was too broad — it matched any line containing `D`
anywhere in the stat+args concatenation, not just processes in D state.

The fix tightens detection in two ways:
- Excludes kworkers: `grep -v '\[kworker'`
- Requires D as the stat column: `grep -E '^[[:space:]]*D[[:space:]]'`
  followed by a separate `grep -iE '(card1|amdgpu|ttm)'` for the keyword

This prevents the circuit breaker from tripping on normal kernel
idle-thread housekeeping during GPU initialization at boot.

## Recovery Procedure (if auto-recovery didn't fire)

After the GPU has recovered and the auto-recovery hasn't cleared the
flag (rare — only if the script hasn't been called since recovery):

```bash
# 1. Verify no D-state processes remain (excluding kworkers)
ps -eo stat,args | grep -E '^[[:space:]]*D[[:space:]]' | grep -iE '(card1|amdgpu|ttm)' | grep -v '\[kworker'
# Should return empty

# 2. Verify sysfs reads work
cat /sys/class/drm/card1/device/gpu_busy_percent  # should return a number
cat /sys/class/drm/card1/device/mem_info_vram_used  # should return a number

# 3. Remove the circuit breaker flag file
rm -f /tmp/conky_amdgpu_hung

# 4. Remove stale lockfile if present (start_all_conky.sh uses flock)
rm -f /tmp/start_all_conky.lock

# 5. Restart conky_khazaddum directly (or restart all via script)
export DISPLAY=:0
export XAUTHORITY=$(ls -t /run/user/$(id -u)/.mutter-Xwaylandauth.* 2>/dev/null | head -1)
conky -c ~/.config/conky/conky_khazaddum.conf &
# Or restart all instances:
~/.config/conky/start_all_conky.sh
```

### Pitfall: Conky cannot start via SSH without display detection

Running `conky -c config.conf -d` via SSH fails with:
```
Authorization required, but no authorization protocol specified
conky: can't open display: :0
```

The `start_all_conky.sh` script handles this by probing displays (:0, :1,
:2) with `xset q` and detecting the Mutter Xwayland auth file at
`/run/user/<uid>/.mutter-Xwaylandauth.*`. Always use the script, not
direct `conky` invocations via SSH.

### Pitfall: Stale lockfile blocks restart

`start_all_conky.sh` uses `flock -n` on `/tmp/start_all_conky.lock`. If
a previous run was killed (e.g. SSH disconnect), the lockfile remains
and the next run exits immediately with:
```
Another start_all_conky script is already running. Exiting.
```

Remove `/tmp/start_all_conky.lock` before re-running the script.

## Residual gpu_busy_percent = 100%

After the watchdog kills the `lms-amd-rx480` container and the GPU
recovers, `gpu_busy_percent` may read 100% even though:
- VRAM is only 6 MB (idle)
- Temperature is 49°C (normal)
- No processes hold the render node

This is a **sysfs residual value** — the amdgpu driver does not reset
the busy counter when the last process releases the GPU. It will
update on the next actual GPU operation. Do not interpret this as
"GPU still under load" — check VRAM used and process list to confirm
the GPU is actually idle.

## Key Lesson

The circuit breaker was originally a **one-way trip**: it killed Conky
to protect the system but never auto-recovered. As of 2026-09-16 it now
auto-recovers: the script checks whether D-state processes still exist
before honoring the flag, and clears it if the GPU is healthy. Manual
recovery is still documented above for edge cases.

## Files

- `~/.config/conky/get_amdgpu_val.sh` — circuit breaker logic in
  `safe_read()` function + auto-recovery + kworker-excluded D-state check
- `~/.config/conky/start_all_conky.sh` — launcher with flag-file check
  and watchdog loop (Storage1TB mount check removed)
- `~/.config/conky/conky_khazaddum.conf` — Khazad-dum widget config
  (Storage1TB fs section removed; NVMe 1TB on `/` only)
- `/tmp/conky_amdgpu_hung` — flag file (presence = breaker tripped)
- `/tmp/conky_amdgpu_hung.log` — breaker activation + auto-reset log
- `/tmp/start_all_conky.lock` — flock lockfile (can go stale)