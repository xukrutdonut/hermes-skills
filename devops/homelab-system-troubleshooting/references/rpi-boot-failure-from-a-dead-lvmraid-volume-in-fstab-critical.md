# RPi Boot Failure From a Dead LVM/RAID Volume in fstab (CRITICAL)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


A Raspberry Pi (or any systemd host) can hang indefinitely at boot when
the RAID/LVM volume backing a data mount disappears — **even if the HDDs
are fine**. Verified 2026-10-02 on the RPi5 NAS node (192.168.0.193,
raspberrypi5-1-nas, Debian 13 trixie).

The fatal entry is an LVM logical-volume mount with no `nofail`:

```
# /etc/fstab on the NAS
/dev/vg1/Espacio-Servidor /mnt/raid-hdd-pi-nas ext4 defaults 0 2
```

Why this is worse than a missing UUID/device:
- The mount unit for an **absolute path** device (`/dev/vg1/...`) gets
  only an implicit `After=`-style hint, NOT `Requires=`/`Wants=` on a
  LVM activation unit. systemd therefore cannot see *why* it is blocked.
- With the HDD RAID0 gone, `vg1` never activates, `/dev/vg1/Espacio-Servidor`
  never appears, and `local-fs.target` (an ordering barrier that
  `sysinit.target` requires) waits **forever**. The box answers ping but
  sshd is never reached — looks like a dead/corrupt SD, is not one.
- The parallel SSD entry in the same fstab HAD `nofail` and was fine.
  Only the `defaults`-only LVM entry was fatal.

**Diagnosis from another machine** (mount the NAS rootfs read-only):

```bash
lsblk -o NAME,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINT,MODEL   # find the SD
sudo mkdir -p /mnt/_sd && sudo mount -o ro /dev/sdX2 /mnt/_sd
cat /mnt/_sd/etc/fstab          # look for mounts WITHOUT nofail
cat /mnt/_sd/etc/mdadm/mdadm.conf
sudo cat /mnt/_sd/etc/lvm/backup/vg1   # VG/LV geometry + PV device hint
```

Use `/etc/lvm/backup/<vg>` as the source of truth for what the volume
group contained (it records `device = "/dev/md127"` and the LV layout).
`/boot/firmware/*` on the ext4 rootfs is EMPTY — on RPi/DietPi the
bootloader only reads the vfat partition, so never look for cmdline.txt
there.

**Fix**: comment out / add `nofail` to the LVM entry, then repair the fs.

```bash
sudo cp -a /mnt/_sd/etc/fstab /mnt/_sd/etc/fstab.bak-$(date +%Y%m%d-%H%M%S)
# comment the LVM line, add a note for re-enabling later
sudo umount /mnt/_sd
sudo e2fsck -fy /dev/sdX2     # MUST be unmounted
```

**Preventive rule**: every data-disk entry in fstab gets
`nofail,x-systemd.device-timeout=10`. Never leave a bare `defaults` on a
mount whose device is assembled (mdadm/LVM/network). This single
miss turns "one disk died" into "the whole node won't boot".

Pitfall: a power-loss/crash on that node also leaves the rootfs dirty.
Expect `e2fsck` to take 1–2 minutes on a 119GB rootfs (was ~58s) and to
need several passes — run `-f -y` twice, then verify with `-fn`.

Pitfall: `e2fsck` cannot fix directories with a corrupt `.` inode
(`Número inválido del nodo-i para '.'`). It reports `-y` success but
`-fn` immediately re-errors with "pasa las comprobaciones pero falla el
checksum" plus wrong refcounts on the parent. After 3 passes the set
stops shrinking. Fix: **move the offending directories out of the tree**
(e.g. into `/mnt/root/_corrupto-fsck-<date>/`), unmount, then `e2fsck -fy`
again — the orphaned inodes get reaped and the wrong refcounts resolve.
Verified offender paths were all inside npm packages (`@immich/cli/...`)
and jdownloader cache dirs; nothing system-critical. A handful of
remaining refcount-only warnings on npm/jdownloader paths is cosmetically
dirty but boot-safe.

