# Vendor BIOS/EC Update from a Linux-Only Host

Use when a hard freeze with no kernel trace has been narrowed to the platform
layer and the only remaining lever is a vendor BIOS/EC update, on a machine
with no Windows install (so the vendor's Windows flasher is not an option and
the UEFI-shell USB route is).

## 0. Decide which artifact you actually need

Read BOTH versions independently — vendors ship BIOS and EC as separate
artifacts with separate version numbers:

```bash
sudo dmidecode -s bios-version
sudo dmidecode -s bios-release-date
sudo -S dmidecode -t 0 | grep -iE 'version|Embedded Controller'
```

Vendors typically publish three zips: BIOS-only, BIOS+EC combo, EC-only. Pick
by the *gap*, not by "newest": if the EC already matches the combo's EC
version, take the BIOS-only zip — smaller, fewer moving parts, and an EC
reflash has its own brick window while buying nothing.

Package remark lines ("supports BIOS upgrade to version 0.11") state the
version you must be coming FROM. Check it against `dmidecode` before flashing;
a package meant for a different starting version is a no-go.

## 1. Get the files (vendor download centers are jQuery + admin-ajax)

Download tables live in nested sub-tabs that render empty until clicked, so
plain page extraction returns nothing useful. Drive it with a real browser and
read the sub-tab div by id:

```python
js("""[...document.querySelectorAll('button.subtablinks')]
      .find(b => /bios/i.test(b.dataset.subtab)).click()""")
# then read innerText of the sub-tab div (e.g. '#bios_firmware'), not body.innerText
```

Download hrefs look like `/vfm-admin/vfm-downloader.php?q=<base64 path>&h=<hash>`.
Plain curl works with no cookies or referer, and the byte count must match the
size the table advertises:

```bash
curl -sSL -o bios.zip "<url>" -w 'http=%{http_code} size=%{size_download}\n'
file bios.zip            # must say Zip archive data
```

These hashed links go stale (vendor-side `link_expired`). Re-derive them from
the page each time instead of keeping one in notes; keep the downloaded zip
and `sha256sum` of the ROM instead, so a re-flash never depends on a live link.

## 2. Lay out the USB (this is where machines get bricked)

Vendor packages extract to ONE folder containing `startup.nsh`,
`EFI/BOOT/BOOTX64.efi`, and a `BIOS/` dir holding `afuefix64.efi`, `Afu64.nsh`
and the ROM `*.bin`.

- Copy the **contents** of that folder to the FAT32 root, keeping `EFI/` and
  `BIOS/` as subdirectories. `<FOLDER>/EFI/BOOT/BOOTX64.efi` (folder wrapped)
  is not found by the firmware and you get a silent no-op boot.
- `startup.nsh` loops `fs0..fsd` looking for itself, then `cd BIOS` and runs
  `Afu64.nsh`, whose body is
  `afuefix64.efi <rom>.bin /p /b /n /r /l /x`. Nothing to type: it flashes the
  moment the USB is booted.
- Read those two `.nsh` files before trusting the package — `/n` rewrites the
  NVRAM region, so BIOS setup comes back at defaults, and any `/EC`-style flag
  means the EC is being written too.

Stage and verify the tree in the workspace first (`find usb-root -type f
-printf '%10s  %P\n'`), then write the stick — a 0-byte `lsblk` device is a card
reader with no media, not a stick.

## 3. Preconditions on the host

- `mokutil --sb-state` → SecureBoot must be **disabled**; a shim-less AFU is
  refused otherwise. Check before touching anything: it is often already off.
- BitLocker: `lsblk -f` shows no `bitlk` volume on a Linux-only box, which is
  the whole check — TPM reset during a flash is what loses the recovery key.
- Snapshot the boot entries: `sudo efibootmgr -v`. If the only entry points at
  `\EFI\<distro>\shimx64.efi`, confirm a fallback to `\EFI\BOOT\BOOTX64.EFI`
  exists on the internal ESP (that path is the firmware default and survives an
  NVRAM wipe). That is the difference between "needs `efibootmgr -c` later" and
  "unbootable until a live USB".
- Original AC adapter, not behind a switchable strip; never cut power during
  the flash.

## 4. Flash and verify

F7 at power-on for the boot menu (Del/F7 for setup) → select `UEFI: <usb label>`
→ AFU runs 1–2 min and resets on its own. Do not pull the stick before the
reboot.

```bash
sudo dmidecode -s bios-version && sudo dmidecode -s bios-release-date
```

An unchanged version means the USB was never read (wrong layout, not FAT32, or
wrong entry point) — not that the flash silently succeeded.

## 5. A BIOS update is a falsification, not a fix

The user's freezes continuing after the flash is a *result*: it retires the
firmware hypothesis and points at memory topology (2DPC dual-rank DIMMs at an
aggressive XMP speed), ME/firmware power management, or a failing component.
Cheap discriminators in increasing cost, before concluding "it's the board":
run one DIMM pair at JEDEC speed; `memtest86+` as a one-shot GRUB entry;
instrument the next hang (pstore/ramoops on disk, netconsole to another host)
so the hang leaves evidence instead of an empty journal.
