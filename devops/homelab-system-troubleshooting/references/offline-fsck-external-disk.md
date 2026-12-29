# Offline fsck of a mounted data disk — and handing root work to the user

Use when a data disk that is normally mounted (external NVMe enclosure over
USB4/Thunderbolt, eGPU box, NAS bridge) shows filesystem damage after the bus
dropped: an `EXT4-fs ... error -EIO reading directory block` storm, `jbd2` in
state `D`, "Volume was not properly unmounted. Some data may be corrupt",
`Volume was not properly unmounted`. `e2fsck` cannot touch a mounted fs, so the
whole job is a controlled teardown → check → bring everything back.

## 1. Date the damage before touching anything

An EIO storm has a start time, and that start time is the incident:

```bash
journalctl -b -1 -k --no-pager | grep "EXT4-fs" | cut -c1-15 | sort | uniq -c   # per-minute EIO histogram
journalctl -b -1 -k --no-pager | grep -E "USB disconnect|not accepting|reset (SuperSpeed|high-speed)"
lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT,MODEL     # MODEL reveals the bridge (e.g. ASM246X)
blkid /dev/sdX1 /dev/sdX2
tune2fs -l /dev/sdX2 | grep -E "Filesystem state|Last checked|Mount count|Errors behavior"
```

The histogram shows whether the fs damage is one burst (bus drop, ~1 min of
EIO while the device re-enumerates) or ongoing. A one-minute burst that ends
is a re-enumeration, not a dying disk — say which, because it decides whether
the user needs a replacement enclosure or just a check.

Do not confuse this with the freeze itself: check whether any USB/DRAC event
happened in the minutes before the freeze instant. If none did, this is a
separate (still real) defect and must be reported as collateral, not as cause.

## 2. Inventory every consumer

```bash
fuser -vm /mnt/data
for p in $(ls /proc | grep -E '^[0-9]+$'); do
  ls -l /proc/$p/cwd /proc/$p/fd 2>/dev/null | grep -q "/mnt/data" && echo "$p $(tr '\0' ' ' < /proc/$p/cmdline | cut -c1-120)"
done
for c in $(docker ps -q); do
  m=$(docker inspect -f '{{range .Mounts}}{{.Source}}:{{.Destination}} {{end}}' $c)
  case "$m" in *"/mnt/data"*) echo "$(docker inspect -f '{{.Name}}' $c) :: $m";; esac
done
cat /proc/<pid>/cgroup | head -1     # tells you the systemd unit to stop/start, system or --user
```

Record which units/containers were UP so you restore exactly those. Containers
that merely have the volume are easy to miss; the bind-mount loop finds them.

## 3. Teardown order (each step matters)

1. `docker stop` the containers with bind mounts, then `systemctl stop` the
   system services, then user units as the user:
   `sudo -u <user> XDG_RUNTIME_DIR=/run/user/<uid> systemctl --user stop <unit>`.
2. `sync`, wait a second, re-run `fuser -vm` and print who is left. Do not
   SIGKILL your way to an unmount — a killed writer on a damaged fs is how you
turn EIO into corruption. If someone is still there, stop and report.
3. **Stop the automount BEFORE umount**: `systemctl stop mnt-data.automount`
   then `umount /mnt/data`. With the automount still active systemd remounts it
   under your feet and the next `e2fsck` is on a mounted (i.e. corrupting) fs.
4. Verify with `mountpoint -q /mnt/data` and **abort before e2fsck** if it is
   still mounted. Aborting clean of an unmounted fs is always cheaper than
   repairing what you broke.

## 4. Check, then interpret the exit code

```bash
e2fsck -f -y -C0 /dev/sdX2
echo rc=$?
```

`0` clean · `1` errors fixed · `2` fixed + reboot advised · `4` errors left
unfixed · `8` operational failure. On `4`/`8` do **not** remount rw: mount
read-only (`mount -o ro`) so the degraded data stays inspectable and nothing
new is written. Always pass `-f` on a suspect fs: without it, a clean-looking
journal skips the full pass and reports nothing.
The sibling ESP-ish FAT partition of the same enclosure is usually flagged
dirty too: `fsck.fat -a -v /dev/sdX1` (non-fatal, it is not the boot disk —
verify that first with `lsblk`/`efibootmgr`).

## 5. Restore and verify

Remount the same way it was mounted (`systemctl start mnt-data.mount`, then
`start mnt-data.automount`), restart the containers and services you recorded,
`df -h` the mount, and check the service that actually read from it (the whole
point was that a service was hitting EIO). A `df` is not proof the consumer is
healthy.

## 6. When sudo needs an interactive password, hand over a script

Measure the capability first (`sudo -n true`, `sudo -l`); do not assume and do
not try to smuggle credentials into `sudo -S`. When it prompts:

- Write the whole procedure to `~/workspace/<task>.sh`, `chmod +x`, and verify
  with `bash -n` before handing it over. One command for the user to paste
  beats five steps they must do in order.
- The script must: log to `/var/log/<task>-<date>.log` (`exec > >(tee -a ...)`),
  be idempotent, abort cleanly before the destructive step if a precondition is
  unmet, restore what it stopped on success and on failure, and **never reboot
  by itself**. Print the exact undo/skip command at the end (`grub-editenv ...
  unset next_entry`, `systemctl start ...`).
- Say up front what goes DOWN and for how long, so the user can pick the
  window, then ask for the log tail when it finishes — do not claim the result
  yourself.
- Same rule for `/etc`, grub and kernel parameters: on a host whose sudo is
  gated, the agent prepares and verifies, the user executes. Do not leave the
  change half-applied or describe it as done.
