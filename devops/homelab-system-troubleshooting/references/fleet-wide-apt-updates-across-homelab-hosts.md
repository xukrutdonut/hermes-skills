# Fleet-Wide apt Updates Across Homelab Hosts

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


When maintaining a multi-host update script (e.g. update-all.sh):

- Use **apt-fast** on every apt host that has it — probe per host over SSH
  (`command -v apt-fast`), not once locally. Fall back to apt-get where
  missing. Update/upgrade/autoremove must ALL go through the same detected
  binary.
- On **DietPi hosts use `/boot/dietpi/dietpi-update 1`** (non-interactive
  apply), never plain apt upgrade — that is the user's standing preference
  for the rpi3b nodes. The binary lives at /boot/dietpi/dietpi-update, not
  on PATH as `dietpi-update`.
- DietPi-update can fail with exit 1 when a run overlaps an apt lock left by
  a previous or concurrent run. **Retry once over SSH before diagnosing** —
  a clean rerun that exits 0 means transient lock, not breakage.
- SSH failures ("No route to host", exit 255) mean the host is down — report
  it, do not chase script bugs.
- A third-party repo failing `apt update` on a suite bump: **rename its
  .list to .disabled-<reason> rather than deleting**. Typical breakage:
  packagecloud repos publish no Release file for a new Debian suite, and
  NodeSource legacy keys use SHA1 which modern signature verification
  rejects. Leave the file for the user to re-enable or migrate.

