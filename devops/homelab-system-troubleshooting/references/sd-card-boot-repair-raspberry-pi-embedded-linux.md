# SD Card Boot Repair (Raspberry Pi / Embedded Linux)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


When an RPi SD card won't boot after power loss or interrupted update,
the card typically has corruption in both partitions. Work through these
steps in order — each addresses a distinct failure layer.

### 1. Identify the card and partitions

```bash
lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT,MODEL
sudo blkid /dev/sdX1 /dev/sdX2
```

RPi layout: p1 = vfat (boot, ~256MB), p2 = ext4 (rootfs, rest).
On DietPi/Debian trixie the vfat mounts at /boot/firmware (fstab).
The ext4 /boot/ directory is NOT read by the RPi bootloader — only
the vfat partition is. This is a critical distinction.

### 2. Repair vfat boot partition first

```bash
sudo fsck.fat -v /dev/sdX1     # check only (dry run)
sudo fsck.fat -a /dev/sdX1     # repair (use -a, not -p)
```

Pitfall: `fsck.fat -p` can fail with exit 1 on dirty boot sectors.
Use `-a` which handles the dirty bit and boot sector/backup mismatch.

### 3. Repair ext4 rootfs

```bash
sudo e2fsck -fn /dev/sdX2      # read-only check first
sudo umount /dev/sdX2          # MUST be unmounted for repair
sudo e2fsck -fy /dev/sdX2      # full repair
```

Pitfall: e2fsck refuses to run on a mounted filesystem. Always unmount
first. If the filesystem has metadata_csum, directory checksum errors
in firmware subdirs (/usr/lib/firmware/) may resist multiple e2fsck
passes. The directories have cross-linked parent pointers ('..' pointing
to wrong inodes) that e2fsck fixes but the checksums don't update.

Resolution that worked: remove metadata_csum with `tune2fs -O ^metadata_csum`,
run e2fsck -fy, then mount and manually `rm -rf` the corrupted firmware
subdirectories (they're firmware blobs for WiFi/BT, not needed if
disable-wifi/disable-bt are in config.txt), unmount, re-add metadata_csum
with `tune2fs -O metadata_csum`, run final e2fsck -fy.

### 4. Verify boot files on vfat

All must be present and non-zero size:

```bash
ls -la /mnt/boot/{bootcode.bin,start.elf,fixup.dat,kernel8.img,config.txt,cmdline.txt}
ls /mnt/boot/overlays/ | wc -l   # should be 300+ files
```

### 5. Sync config.txt from ext4 to vfat if needed

On DietPi, the bootloader reads vfat /config.txt. The ext4 /boot/config.txt
is a stale copy the bootloader never sees. If overclock or optimization
settings exist only in ext4 /boot/config.txt, copy them to the vfat
config.txt manually.

### 6. Verify cmdline.txt PARTUUID matches rootfs

```bash
grep PARTUUID /mnt/boot/cmdline.txt
sudo blkid /dev/sdX2 | grep PARTUUID
```

These must match. Mismatch = kernel panic on boot (unable to mount root).

### 7. Check for interrupted apt/dpkg

If the crash happened during an update, dpkg may be in a half-configured
state. After repair and before booting:

```bash
sudo mount /dev/sdX2 /mnt/root
sudo chroot /mnt/root dpkg --configure -a
sudo chroot /mnt/root apt-get -f install -y
```

### 8. Final verification before removing card

```bash
sudo e2fsck -fn /dev/sdX2       # must report clean
sudo fsck.fat -v /dev/sdX1      # must report clean
sudo sync
```

### 9. DietPi-specific: /var/log is tmpfs — no crash forensics

DietPi mounts /var/log as tmpfs (fstab: `tmpfs /var/log tmpfs size=50M,...`),
so all logs are lost on poweroff. You cannot inspect dmesg/journal/dpkg logs
from the SD card after a crash — the filesystem corruption is the only
evidence. DietPi does NOT sync the tmpfs back to disk (no cron entry, no
log2ram), so a "crash with no logs" on DietPi means: fix persistence FIRST,
then wait for the next incident.

Enable persistent journaling (needs one reboot; takes the node's containers
down ~1 min — say so):

```bash
# Comment out the tmpfs /var/log line in /etc/fstab
sudo cp -a /var/log/. /root/varlog-restore/   # dirs like /var/log/apt must survive reboot
sudo sed -i 's|^tmpfs /var/log tmpfs|# tmpfs /var/log tmpfs|' /etc/fstab
sudo mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nStorage=persistent\nSystemMaxUse=20M\n' > /etc/systemd/journald.conf.d/persistent.conf
sudo systemctl reboot
```

Verify after reboot (must show `/var/log/journal/...`, not `/run/log/journal/...`,
and files > 0 bytes):

```bash
sudo journalctl --header | grep "File path"
ls -la /var/log/journal/*/
```

Cap SystemMaxUse — a fat journal on a small SD card recreates the corruption
problem the tmpfs exists to prevent.

DietPi quirks when reading logs:

- Default user is not in adm/systemd-journal: prefix every journalctl with
  `echo <sudopass> | sudo -S` via SSH; without sudo you get "No journal files
  were opened due to insufficient permissions" and `journalctl -b -1` reports
  "no persistent journal was found" even when files exist.
- A stale zero-byte `user-1001.journal` from the broken-tmpfs era triggers a
  harmless "Journal file ... is truncated, ignoring file" warning; delete it.
- `vcgencmd` fails with "Can't open device file: /dev/vcio_gencmd" when run as
  non-root (node is 0600 root:root) — cosmetic, not a GPU problem; run it
  under sudo to check throttling/undervoltage flags.

Unclean-shutdown signature (when the journal is gone or the crash pre-dates
persistence): at the next boot, `dmesg` showing `EXT4-fs (mmcblk0p2): INFO:
recovery required` plus `FAT-fs (mmcblk0p1): Volume was not properly
unmounted` = power was cut or the machine hung hard — NOT a graceful
OOM-panic or watchdog reboot. Treat PSU/SD as suspects and let persistent
journald prove it on the next occurrence.

See `references/rpi-sd-card-boot-repair.md` for a full session transcript
including the e2fsck directory checksum loop, debugfs block_dump
inspection, and the metadata_csum removal workaround.

