# Offline diagnosis of a down Swarm node / SBC (SD card forensics)

Use when a node reports `Down` with message `heartbeat failure`, is unreachable over the
network ("No route to host", ARP incomplete), and the only access is physically reading its
boot medium in a USB reader on another machine. The goal is to answer ONE question with
evidence: **did the node fail to boot (disk/boot problem) or did its OS keep running fine and
only its network/overlay die?** Those two have completely different fixes.

## 0. Ground rules

- Look for a physical write-protect switch first. A hard WP switch cannot be overridden by
  `blockdev --setrw`. If the card is writable, still assume inspection may write (see gotcha).
- Locate the device: `lsblk -o NAME,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS`. Identify by partition
  layout (e.g. 128M vfat boot + large ext4 root) and by a stable UUID/mount point, not by
  /dev/sdX letter — letters change with every re-plug.
- Keep mount points per node (`/mnt/<node>-root`, `/mnt/<node>-boot`) so you never confuse two
  cards.

## 1. Confirm which node this card actually is

- `cat <root>/etc/hostname` and `<root>/etc/machine-id`.
- A `dd` clone of a live card carries hostname, machine-id, and even mtimes — so identity alone
  does not prove "this is the original card". Cross-check against logs written inside it.

## 2. Bootability check — can this card boot at all?

- `blkid` PARTUUID of the root partition vs `root=PARTUUID=...` in `boot/cmdline.txt` (on
  Raspberry Pi it lives in the firmware partition, `/boot/firmware`). Mismatch = boot fails.
- Files that must exist in the boot partition: `kernel8.img` (or kernel.img for 32-bit),
  `start.elf`, `bootcode.bin`, `bcm27xx-rpi-*.dtb`, `overlays/`, `cmdline.txt`, `config.txt`.
- `config.txt` timestamps + `arm_freq`/`over_voltage` lines (aggressive overclock is a known
  cause of instability) and `temp_limit`.
- Rootfs sanity: `/sbin/init`, `/usr/lib/systemd/systemd`, and
  `/etc/systemd/system/default.target` as a symlink.
- `fsck.vfat -n -v /dev/sdX1` (read-only): a single dirty bit is expected after a hard
  power-off and is benign; compare BPB geometry against a known-good backup before believing
  any "corruption" alarm.
- `dumpe2fs -h /dev/sdX2` for `Last mount time`, `Last write time`, `Filesystem state`, and
  `e2fsck -fn` for a non-mutating consistency check.

## 3. Reconstruct the node's own timeline (this is the decisive evidence)

Logs are the problem: on DietPi/Raspbian `/var/log` is often tmpfs, so boot logs vanish on
power loss. Workarounds, best first:

- `docker node ps <node>` on the manager: tasks show `Orphaned N days ago` / `Shutdown N days
  ago`. That timestamp = when the manager LOST CONTACT. If the node's local container logs
  (below) continue PAST that moment, the OS was alive and only the network died.
- Node-local container logs: `<root>/var/lib/docker/containers/*/*-json.log` plus
  `config.v2.json` next to them — they survive and often show activity right up to the freeze,
  with per-message timestamps.
- `<root>/etc/fake-hwclock.data` mtime: DietPi/Raspbian (fake-hwclock) rewrites it hourly, so
  its mtime pins the last hour the OS was running.
- `find <root> -xdev -newermt <when>` (or sort by mtime) for the newest real file — pinpoints
  the last write. A common false positive is `/var/log` on tmpfs; check mounts first.
- DietPi keeps a persisted copy of its ramlog at
  `<root>/var/lib/dietpi/logs/dietpi-ramlog_store/` (`journal/`, `syslog/`). Verify its dates
  before trusting it — it is frequently months stale.
- `journalctl -D <root>/var/log/journal` works only if journald storage is persistent; if the
  journal dir is empty, say so instead of guessing.

## 4. Rule out physical media wear

`sudo dd if=/dev/sdX of=/dev/null bs=8M status=progress` in the background (a 60 GB card on a
USB2 reader runs ~16-17 MB/s, so budget ~1 h) and watch dmesg for `I/O error` / `medium error`
/ device resets. No read errors across the whole device + clean ext4 = the medium is not the
culprit.

## 5. Turning it into a fix

- If the rootfs was written minutes before you put the card in the reader, "it doesn't boot" is
  impossible — it booted and ran. Say so plainly and stop hunting the card.
- Then ask for on-site observables: red PWR LED only? green ACT LED blinking (SD activity)?
  ethernet link/activity LED? anything on HDMI? Which card was pulled and from a running or
  powered-off unit?
- Gotcha: `cmdline.txt` typically has `quiet loglevel=1` + `disable_splash=1`, so a perfectly
  healthy Pi shows a BLANK HDMI screen. Raise to `loglevel=7` (or attach a serial console,
  `enable_uart=1` + `console=serial0,115200`) to actually see boot output.

## Pitfalls

- **ext4 `-o ro` is not read-only.** It replays the journal and writes to the device (dmesg:
  `EXT4-fs (sdX2): INFO: recovery required on readonly filesystem` / `write access will be
  enabled during recovery` / `N orphan inodes deleted`). Use `-o ro,noload` for inspection.
  If you already mounted it, disclose the write instead of claiming untouched read-only work.
- FAT dirty bit (`fsck.vfat`) and ext4 `recovery required` are the *normal* signature of pulling
  a live card — not evidence of filesystem corruption.
- Quoting: `sshpass ssh host "sudo -S cmd"` fed by a heredoc works, but nesting double quotes
  inside `sh -c "$1"` blows up with a bare `exit 2` and near-empty output. Push a script to a
  temp file on the remote and execute that, or single-quote the whole remote command.
- `sudo -S` needs the password on stdin; it hangs/cries without a heredoc or pipe.
- A terminal call returning a suspiciously tiny output ("1 lines output") amid a long script
  usually means a quoting/subshell error killed the run early — re-run the failing part alone
  rather than assuming the tooling is broken.