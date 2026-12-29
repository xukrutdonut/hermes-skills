# amdgpu Texture Cache VM Fault → Preemption Timeout → Cold Boot

Session: 2026-09-23. Khazad-dum (192.168.0.100), RX 480 Polaris10
(01:00.0), kernel 7.0.0-31-generic. Endpoint: llama-server Vulkan
on port 1235, serving qwen3-4b for wp-translator on .105.

## Crash Chain (distinct from ring timeout, D-state, DMAR/MGAW)

This is a NEW crash mode not covered by existing references:

1. `amdgpu 0000:01:00.0: GPU fault in TC4` (Texture Cache 4)
   — VM fault, vmid 7, pasid 147
2. Second fault immediately: VM fault vmid 0, page 129
3. `amdgpu 0000:01:00.0: last message was failed ret is 65535`
   — GPU stops responding to PCIe communication
4. `CP HQD IQ timer status time out` → `CP HQD dequeue request time out`
5. `amdgpu: cp queue preemption time out.`
6. `amdgpu_job_timedout - device unplugged skipping recovery on scheduler:sdma1`
   — GPU recovery is DISABLED, so the driver gives up
7. `Failed to force to switch arbf0!`
8. `ring kiq_0.2.1.0 test failed (-110)` → `KCQ disable failed`
9. `cp is busy, skip halt cp` → `rlc is busy, skip halt rlc`
10. `amdgpu 0000:01:00.0: finishing device.` — GPU unbinds
11. `WARNING: Bad FPU state detected` — collateral damage
12. System crashes → reboot

## Post-Crash: GPU Cannot POST (atombios stuck)

After the crash and automatic reboot, the RX480 reappears in lspci
(PCIe enumerate succeeds) but amdgpu probe fails:

```
amdgpu 0000:01:00.0: PCI CONFIG reset
amdgpu 0000:01:00.0: GPU posting now...
[drm:atom_op_jump] *ERROR* atombios stuck in loop for more than 20secs aborting
[drm:amdgpu_atom_execute_table_locked] *ERROR* atombios stuck executing CF20
amdgpu 0000:01:00.0: gpu post error!
amdgpu 0000:01:00.0: Fatal error during GPU init
amdgpu 0000:01:00.0: probe with driver amdgpu failed with error -22
```

The GPU firmware (atombios/ATOM) is in a stuck state. No software
PCI reset (remove/rescan/bind) can fix this — the GPU needs a
**cold boot** (full power off + on), not just a reboot.

Attempted bind after rescan: `echo 0000:01:00.0 > /sys/bus/pci/drivers/amdgpu/bind`
→ same atombios stuck error. Only renderD129 (Intel Arc) survives.

## Root Cause Contributors

1. **Overdrive enabled**: dmesg shows `amdgpu: Overdrive is enabled,
   please disable it before reporting any bugs unrelated to overdrive.`
   Overdrive = AMD's overclocking feature. On Polaris under Vulkan
   compute load, overclocked VRAM timings can cause Texture Cache
   faults. Fix: `amdgpu.ppfeaturemask=0xffffffff` disables overdrive.

2. **GPU recovery disabled**: without `amdgpu.gpu_recovery=1`, the
   driver cannot reset the GPU when a fault occurs — it just unbinds
   and the system crashes. With recovery enabled, the driver attempts
   a GPU reset instead of giving up.

3. **VM fault stops the driver**: by default, a VM fault can halt the
   driver. `amdgpu.vm_fault_stop=0` makes the driver continue past
   VM faults instead of stopping.

## Kernel Parameter Mitigations Added to GRUB

```
GRUB_CMDLINE_LINUX_DEFAULT="quiet splash pcie_aspm=off intel_iommu=off iommu=off \
  amdgpu.lockup_timeout=10000,10000,10000,10000 amdgpu.runpm=0 \
  amdgpu.gpu_recovery=1 amdgpu.vm_fault_stop=0 amdgpu.ppfeaturemask=0xffffffff"
```

- `amdgpu.gpu_recovery=1` — enable driver-level GPU reset on fault
  (was disabled, causing crashes to escalate to system-wide hangs)
- `amdgpu.vm_fault_stop=0` — don't halt the driver on VM faults
- `amdgpu.ppfeaturemask=0xffffffff` — disable overdrive/overclock
  (the `0xffffffff` mask disables ALL power play features including
  overdrive; use a more permissive mask if you need fan control)

These are additive to the existing `amdgpu.lockup_timeout` and
`amdgpu.runpm=0` already in GRUB.

## GRUB sed Pitfall

When using `sed -i` to modify `GRUB_CMDLINE_LINUX_DEFAULT` in
`/etc/default/grub`, the replacement string must include the closing
`"`. If the closing quote is lost, `update-grub` fails with:

```
/usr/sbin/grub-mkconfig: 41: /etc/default/grub: Syntax error: EOF in backquote substitution
```

Always verify with `grep GRUB_CMDLINE_LINUX_DEFAULT /etc/default/grub`
after editing — the line must end with a closing `"` before the
newline. If the quote is missing, fix with:

```bash
sudo sed -i 's/amdgpu.ppfeaturemask=0xffffffff$/amdgpu.ppfeaturemask=0xffffffff"/' /etc/default/grub
```

Alternative: use `python3` to read/modify/write the file, which avoids
shell quoting issues entirely.

## Journal Files Corrupted After Kernel Crash

After a kernel-panic-level crash, the persistent journal files
(`/var/log/journal/<machine-id>/*.journal~`) may be empty or
corrupted. `journalctl --file <file> --force` returns 0 lines,
`strings` returns 0 lines, `dd` returns 0 bytes. The crash killed
the system before journald could flush to disk.

Recovery alternatives:
- `kern.log` and `kern.log.1` (rsyslog) survived the crash and
  contained the full crash trace — use these when journal is corrupted
- `dmesg.0` may contain the previous boot's kernel log if the system
  saved it before the crash (but in this case it was empty)
- `pstore` may have console output if the kernel was configured for it

## Historical Pattern (kern.log.1)

Same GPU fault pattern recurred on:
- 15 Sep: GPU fault in TC3 (Texture Cache 3)
- 16-18 Sep: OOM killers (shmem 74GB consuming all RAM) + 10 Call Traces
- 23 Sep: GPU fault in TC4 → full crash

The OOM events on 16-18 Sep may be related — memory pressure could
trigger the GPU to fault when VRAM allocation fails under pressure.