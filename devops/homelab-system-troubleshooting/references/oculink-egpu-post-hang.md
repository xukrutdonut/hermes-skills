# OCuLink/M.2 eGPU POST Hang — PCIe Gen Mismatch on Geekom GT2 Mega

## Problem

User migrated an AMD RX 480 (PCIe Gen3) from a Thunderbolt/USB4 enclosure to
an OCuLink enclosure connected via an M.2-to-OCuLink adapter in the primary
M.2 NVMe slot (PCIe Gen4 x4) of a Geekom GT2 Mega (Arrow Lake-H, AMI BIOS
0.11, 08/08/2025). The system was migrated to USB storage to free the M.2
slot for the eGPU.

With the eGPU connected, the system **does not POST** — black screen, no
boot. With the eGPU disconnected, the system boots normally but the eGPU
does not appear on the PCI bus (root port 00:1c.0 shows link width 0,
speed 2.5 GT/s baseline, no device behind it).

## Root Cause

The AMI BIOS attempts PCIe Gen4 link training on the M.2 slot during POST.
The OCuLink adapter + Gen3 RX 480 cannot complete Gen4 link training, and
the BIOS **hangs at POST** instead of falling back to Gen3. This is a
firmware-level failure — the OS never boots, so no Linux-side rescan can
help.

This is a well-documented pattern on egpu.io for modern Intel PCH systems
(ASUS ROG G18, HP ProBook, GPD Win Max 2, etc.) with M.2/OCuLink eGPUs.
The BIOS enforces Gen4 link training on M.2 ports, which fails with OCuLink
signal degradation or Gen3 GPUs, and freezes the system.

## Diagnosis

### Confirm the eGPU is NOT on the PCI bus after boot without it

```bash
lspci -nn | grep -iE '0300|amd|radeon|vga'
# Only Intel Arc Pro 130T (00:02.0) appears — no AMD GPU

# Check the root port that should host the M.2 eGPU
# On the GT2 Mega, M.2 NVMe is on PCIe Root Port #3 = 00:1c.0 (bus a9)
cat /sys/bus/pci/devices/0000:00:1c.0/current_link_speed  # 2.5 GT/s (baseline)
cat /sys/bus/pci/devices/0000:00:1c.0/current_link_width  # 0 (no link)
```

### Rescan attempts fail (root port is gated by firmware)

```bash
# Global rescan — no effect, root port stays dead
sudo sh -c 'echo 1 > /sys/bus/pci/rescan && sleep 3 && lspci -nn'
# Still only the Intel iGPU, no AMD GPU appears

# Directed rescan on the root port — also no effect
echo 1 > /sys/bus/pci/devices/0000:00:1c.0/rescan  # Permission denied (needs root)
sudo sh -c 'echo 1 > /sys/bus/pci/devices/0000:00:1c.0/rescan'
# Root port link stays width 0 — BIOS never trained the link
```

### dmesg shows nothing GPU-related

No AMD, radeon, amdgpu, AER, or PCIe link errors in dmesg. The BIOS killed
the port before Linux started — there is nothing for the kernel to report.

## Two Solution Paths

### Path A — Adapter with PERST#/CLKRUN# switches (easier)

Some M.2-OCuLink adapters (ADT-Link R43SG, K43SG) have physical switches
or jumpers to:

- **Delay PERST#**: The eGPU's PCIe reset signal is delayed so the GPU is
  not present during POST. The BIOS trains the M.2 link as empty (no
  device), boots normally, and Linux can then rescan the bus to detect the
  eGPU after it asserts PERST#.
- **Cut CLKREQ#**: Prevents the BIOS from attempting link training at all.

If the adapter has these switches, configure to hide the eGPU during POST,
boot Linux, then rescan:

```bash
# After boot, with eGPU powered on and adapter PERST# released
sudo sh -c 'echo 1 > /sys/bus/pci/devices/0000:00:1c.0/rescan'
sleep 3
lspci -nn | grep -iE 'amd|radeon|0300'
```

### Path B — Modify hidden UEFI NVRAM variables (more technical)

Force the M.2 root port to Gen3 and enable HotPlug via hidden BIOS variables,
identical to the ASUS ROG G18 solution documented on egpu.io.

**Steps:**

1. Download the BIOS image for the Geekom GT2 Mega from Geekom's support
   site (or dump with Intel FPT / CH341A hardware programmer).
2. Open with [UEFITool](https://github.com/LongSoft/UEFITool), find the
   `Setup` EFI module (GUID `899407D7-99FE-43D8-9A21-79EC328CAC21` for AMI).
3. Extract the PE32 image body and run through
   [IFRExtractor](https://github.com/LongSoft/Universal-IFR-Extractor) to
   find the VarOffset and VarStoreId for:
   - PCIe Link Speed for Root Port #3 (the M.2 slot)
   - HotPlug Enable for Root Port #3
4. Create a bootable FAT32 USB with:
   - `EFI/BOOT/bootx64.efi` — UEFI Shell
     ([pbatard/UEFI-Shell](https://github.com/pbatard/UEFI-Shell))
   - `setup_var.efi`
     ([DEREFERENC3D/setup_var.efi](https://github.com/DEREFERENC3D/setup_var.efi))
5. Boot from USB into UEFI Shell and modify the variables:
   ```
   # Example (offsets are HYPOTHETICAL — must be extracted from the BIOS image):
   setup_var.efi Setup:0x<speed_offset>=0x03   # Gen3
   setup_var.efi Setup:0x<hotplug_offset>=0x01  # Enable
   ```
6. Reboot with the eGPU connected.

**Geekom also has a "BIOS menu block V1.0.exe" tool** that temporarily
unlocks hidden BIOS options (Ctrl+H + Del on reboot). It is a Windows-only
.exe and the effect lasts only one reboot. If Windows is available, this
may expose PCIe speed and hotplug settings without needing setup_var.efi.

## Key References

- egpu.io ASUS ROG G18 catch-22 solution: the definitive write-up on
  solving M.2 OCuLink POST hang via UEFI NVRAM variable modification
  with setup_var.efi (PchSetup variable, Gen4→Gen3 + HotPlug enable).
- Geekom BIOS unlock tool PDF:
  https://support.geekompc.com/uploads/Technical-Support/SOP/English-Version/Instructions-for-opening-advanced-options-in-BIOS_V2.pdf
- setup_var.efi: https://github.com/DEREFERENC3D/setup_var.efi
- UEFITool: https://github.com/LongSoft/UEFITool/releases/

## Hardware Context

- Host: Geekom GT2 Mega (Intel Core Ultra 9 285H, Arrow Lake-H)
- BIOS: AMI 0.11 (08/08/2025)
- M.2 slot: PCIe Gen4 x4, mapped to root port 00:1c.0 (Root Port #3, bus a9)
- eGPU: AMD RX 480 (PCIe Gen3, device ID 1002:67df)
- Adapter: M.2-to-OCuLink (model TBD — check for PERST/CLKRUN switches)
- Previous setup: Thunderbolt/USB4 enclosure (worked, ~3x perf via Vulkan
  on port 8081, container lms-amd-node-isolated on port 8080)

## Session Status

UNRESOLVED — The POST hang was diagnosed but neither solution path has been
executed yet. The session ended with the user confirming the POST hang and
identifying it as a UEFI issue. Next step depends on the adapter model
(Path A) or BIOS extraction (Path B).