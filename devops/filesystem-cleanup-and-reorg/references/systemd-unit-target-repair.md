# Repairing a systemd unit whose target dir/script vanished

Symptom: after a reorg (or a prior one), a unit's `ExecStart`/`WorkingDirectory`
point at a path that no longer exists. The dependency scan flags it.

## Recipe
1. Find the real location and whether the referenced script still exists:
   ```
   find ~ -maxdepth 4 \( -name '<project>*' -o -name '<script>.py' \) 2>/dev/null
   systemctl cat <unit>                       # read ExecStart + WorkingDirectory verbatim
   systemctl is-enabled <unit>; systemctl is-active <unit>
   sudo journalctl -u <unit> -n 15 --no-pager # "No entries" => never actually ran
   ```
   `disabled` + `inactive` + no journal = a staged leftover, safe to repoint or drop.
2. If the script itself is gone, recover from upstream. The skill/reference that
   documents the project often names the repo. Check the archive first:
   ```
   curl -sL 'https://api.github.com/repos/<owner>/<repo>/git/trees/HEAD?recursive=1' \
     | python3 -c "import sys,json;[print(t['path']) for t in json.load(sys.stdin)['tree']]"
   ```
   Then fetch it and confirm the flags match the unit before trusting it:
   ```
   curl -sL -o /tmp/x.py https://raw.githubusercontent.com/<owner>/<repo>/HEAD/<file>
   grep -nE 'add_argument' /tmp/x.py   # must expose --ha-url/--ha-token/--voltage/--debug etc.
   ```
   Install to the new dir and `chmod +x`.
3. Rewrite the unit mutating only the paths (preserve secrets like tokens untouched).
   Do NOT use `echo pw | sudo -S python3 - <<'EOF' … EOF` — the heredoc eats stdin and
   sudo never sees the password. Write the mutator to a file, then:
   ```
   echo <pw> | sudo -S python3 /tmp/fix.py
   echo <pw> | sudo -S systemctl daemon-reload
   ```
   Mutator must cover both `…/dir/` and `…/dir` (no trailing slash) forms.
4. Verify: `systemctl cat <unit> | grep -E 'ExecStart|WorkingDirectory'` shows the new
   path and zero occurrences of the old one. Smoke-test the script itself
   (`timeout 6 python3 <script> --port /dev/nonexistent --debug`) to prove imports/argparse
   are sound even when the device/endpoint is absent.
5. Say plainly if you could not do a live test (device unplugged, endpoint down) and ask
   whether to `enable --now` — never enable a previously-disabled unit on your own.

## Worked case (2026-10-04)
`efergy-e2-ha.service` had `ExecStart=/home/arkantu/workspace/efergy/efergy_e2_ha.py`
but the project lived at `workspace/hardware/efergy/` and the daemon script was absent
from the tree entirely. Recovered `efergy_e2_ha.py` from github.com/xukrutdonut/efergy
(same `--ha-url/--ha-token/--voltage/--debug` surface), repointed ExecStart +
WorkingDirectory, daemon-reload. Not started: FTDI reader unplugged (`/dev/efergy-e2`
absent, udev rule `99-efergy-ftdi.rules` present) and HA `192.168.0.193:8123` unreachable.
