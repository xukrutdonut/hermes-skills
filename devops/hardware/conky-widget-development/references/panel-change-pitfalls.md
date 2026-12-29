# Panel change pitfalls (folded into SKILL.md — kept for depth)

## 0-bis. Check whether the migration is ALREADY done before re-implementing

This repo (`~/.config/conky`, remote `xukrutdonut/conky-khazaddum`) is edited
across many sessions; a migration request may arrive after a previous session
already implemented and pushed it — `git log` is the truth. Before touching
anything:

    git log --oneline -8
    git status --short
    pgrep -af 'conky -c'          # one line per running widget
    cat /tmp/<name>_stats.json    # live data => the panel is already working

If the new panel exists and is refreshing, VERIFY it and report the live
numbers (plus what remains: stale comments, `.pyc` leftovers, unrelated dirty
files) — do not rewrite it. When the user asks to push "el proyecto", stage the
leftover unrelated files separately with their own descriptive message after a
syntax check (`python3 -m py_compile`, `bash -n`) and push.

## Cosmetic conky reads can KILL the amdgpu

Never add a conky metric that reads `power1_average`/`power1_input` from the
amdgpu hwmon directory: the read pokes the SMU, which on Polaris behind a riser
fails intermittently (`amdgpu: last message was failed ret is 0`). The error is
benign, but gpu-watchdog misclassifies it as a GPU fault and after 3 hits fires
an SBR that zombifies the card until a cold boot. `get_amdgpu_val.sh GPU_POWER`
returns 0 without touching the kernel (documented inline as DESACTIVADO).
Prefer busy/VRAM metrics over power draw; if a panel "needs" power, that is a
reason to say no, not to re-enable the read.
