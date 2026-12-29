# Cloning the running Linux system to a second disk

Use case that keeps coming up: the machine has to keep running, but its only
PCIe M.2 slot is needed for an adapter (OCuLink/eGPU), so the OS has to move to
the other disk (typically a 2242 SATA M.2). The old disk comes out afterwards.

## Pre-flight — every one of these has cost a wasted run

1. **The target disk is usually the one holding the dataset.** Prove the data
   lives somewhere else *before* formatting, and compare the **whole tree**, not
   just the subdirectory you happen to have been copying:

   ```bash
   rsync -anH --itemize-changes /mnt/datos/reev/ user@nas:/mnt/raid/reev/ | grep -vE '^\.d' | head
   # 0 lines = identical. Anything else: finish that sync first.
   ```
   A destination that already holds the data turns a 2.5 h network copy into a
   2 min delta pass — check first, it is one command.

2. **Plan capacity with `du -sx`, not `df`.** Docker's overlay2 hardlinks (and
   sparse files) make `df` read ~20 % higher: 747 GiB used on disk vs 620 GiB of
   real content to copy. Against a 953 GiB target that is the difference between
   "15 GiB left, unworkable" and "330 GiB left, fine".

3. **Trim before cloning, not after.** A clone that leaves <10 % free is a
   time bomb; ask which trees can go (`~/modelos`, kernel sources, Steam, VM
   images) and remember what must NOT go: the model store symlinked into a
   running service (`.openvino-ir` → OVMS), and a VM that is currently booted.

4. **Identify the target by MODEL, not by the name the user uses.** "nvme1tb"
   was `lsblk` `TRAN=sata` (a 2242 SATA M.2 on the AHCI controller). Bootable
yes, cannot host an M.2 PCIe adapter. `lsblk -dno NAME,MODEL,SIZE,TRAN /dev/sdX`
   and abort unless the model matches.

## Script shape (order matters)

```bash
# 0. guards
die(){ echo "ABORTO: $*"; exit 1; }
MODEL=$(lsblk -dno MODEL "$TGT" | tr -s ' '); case "$MODEL" in *NT-1TB*|*P3-1TB*) :;; *) die "modelo $MODEL";; esac

# 1. stop writers, THEN unmount, THEN check  <-- the guard goes here, not at the top
systemctl stop docker.socket docker; sleep 4
umount /mnt/datos-1tb
findmnt -no TARGET /mnt/datos-1tb >/dev/null && die "sigue montado"   # -l lazy umount is NOT enough
lsblk -no MOUNTPOINT "$TGT" | grep -q . && die "quedan particiones montadas"
swapoff -a

# 2. partition/format
wipefs -a "$TGT"; sgdisk -Z "$TGT"
sgdisk -n1:0:+1G -t1:ef00 -c1:EFI "$TGT"
sgdisk -n2:0:0   -t2:8300 -c2:root "$TGT"
partprobe "$TGT"; sleep 2
mkfs.vfat -F32 -n EFI "${TGT}1"; mkfs.ext4 -F -L ubuntu-root -m 1 "${TGT}2"

# 3. copy
rsync -aHAXS --numeric-ids --info=stats2 \
  --exclude=/proc/* --exclude=/sys/* --exclude=/dev/* --exclude=/run/* --exclude=/tmp/* \
  --exclude=/mnt/* --exclude=/media/* --exclude=/lost+found \
  --exclude=/srv/* --exclude=/var/cache/apt/archives/* / "$MNT/"
rsync -aHAX --numeric-ids /boot/efi/ "$MNT/boot/efi/"
```

Pitfalls encoded above:

- The mounted-partition guard belongs **after** the unmount. Put it first and the
  script aborts on the disk it was supposed to empty (`ABORTO: hay particiones
  montadas`).
- Unmount *after* stopping docker: containers hold the mount and `fuser`-killing
  them is worse than stopping the daemon.
- Any big data directory you keep on the root fs must be excluded (`/srv`, a
  scratch dataset). Forgetting it means the clone tries to write 870 GiB of
  reference data into the new 953 GiB disk and the rsync "succeeds" into a
  system that no longer fits.
- `S` (sparse) + `H` (hardlinks) + `X` (xattrs) + `A` (ACLs) + `--numeric-ids`:
  docker and systemd units depend on all of them.

## fstab and boot — new UUIDs, never the old ones

```bash
UUID_ROOT=$(blkid -s UUID -o value "${TGT}2"); UUID_EFI=$(blkid -s UUID -o value "${TGT}1")
cat > "$MNT/etc/fstab" <<EOF
UUID=$UUID_ROOT /          ext4  defaults 0 1
UUID=$UUID_EFI  /boot/efi  vfat  defaults 0 1
/swap.img       none       swap  sw       0 0
EOF
mkdir -p "$MNT/mnt/datos"
for d in dev proc sys run; do mount --bind /$d "$MNT/$d"; done
chroot "$MNT" /bin/bash -c \
  'update-initramfs -u -k all && grub-install --target=x86_64-efi \
   --efi-directory=/boot/efi --bootloader-id=ubuntu --no-nvram && update-grub'
```

- **New UUIDs on purpose.** Cloning the old ones leaves two disks with the same
  root UUID / ESP PARTUUID while both are still installed; initramfs and grub
  then pick whichever enumerates first. Give the clone its own, and let
  `update-grub` inside the chroot write them (it reads the chroot's fstab).
- `--no-nvram` + `efibootmgr -c -d /dev/sdX -p 1 -L "Ubuntu-1TB" -l
  '\EFI\ubuntu\shimx64.efi'` adds the entry explicitly. Point it at `shimx64`
  only if `shim-signed` is installed; otherwise `grubx64.efi`.
- Put the new entry **first** in `BootOrder` and leave the old disk's entry
  second: that is the rollback. Verify the entry's target file exists on the new
  ESP (`ls $MNT/boot/efi/EFI`) before rebooting.
- The ESP of an already-cloned box may use a custom `--bootloader-id`
  (`EFI/ubuntu-nvme2tb/`). Check `efibootmgr -v` for the path actually in use
  before assuming `EFI/ubuntu/`.

## Verify before telling the user it is done

```bash
du -sx --exclude=/proc --exclude=/sys --exclude=/dev --exclude=/run \
   --exclude=/mnt --exclude=/srv / | awk '{print "origen  KB:", $1}'
du -sx "$MNT"                      | awk '{print "destino KB:", $1}'   # must match
df -h "$MNT"; ls "$MNT/boot/efi/EFI"; ls -l "$MNT"/boot/vmlinuz-* "$MNT"/boot/initrd.img-*
```

The honest close is "cloned and boot entry prepared; it still has to be booted
to be proven". The agent cannot reboot (`shutdown`/`reboot` are blocklisted), so
hand the user the reboot plus what to check afterwards (`findmnt /`, `uname -r`,
`docker ps`, and whether the fstab entries for the old disk's paths were
repointed to the network copy).

## While it runs

Docker is stopped, so every container on the box is down for the duration —
say it before starting, not after. Expect ~400 MB/s to a SATA M.2 (620 GiB ≈
30 min) versus ~1.5-3 GB/s to NVMe; the source read is never the limit.
