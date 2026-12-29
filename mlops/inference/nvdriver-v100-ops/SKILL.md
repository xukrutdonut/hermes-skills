---
name: nvdriver-v100-ops
description: Use when debugging or rolling back nvdriver on V100.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [nvdriver, v100, gpu-driver, bringup, cuda]
    related_skills: [homelab-system-troubleshooting, ninfer-inference-ops]
---

# nvdriver (open NVIDIA driver, nvidia_rs.ko) on a Tesla V100 host

## When to Use

Load this skill whenever the task touches the open `nvdriver` driver on the Tesla V100 host (Khazad-dum):
installing or rebuilding it, a cold-boot bring-up that fails ("No devices were found", `cuInit` 0 devices,
`nvidia-smi` blind), decoding `bringup note` traces, deciding whether the GPU is wedged, or rolling the host
back to the stock 580 driver. Not for serving models on a healthy V100 (use `ninfer-inference-ops`,
`rustingstrata-v100-ops`, `lapilli-v100-ops`).

nvdriver = the free Rust reimplementation of the NVIDIA kernel driver (`nvdriver/nvdriver`, module `nvidia_rs.ko`)
used on Khazad-dum to replace the proprietary 580 driver for the Tesla V100 PCIe 32GB. The driver fakes the
userspace ABI, so the SAME proprietary userspace (`libcuda`, `nvidia-smi`, CUDA containers, CDI) drives it —
keep the pinned stock userspace version.

## Ground rules

- Work from a pinned commit in `~/workspace/nvdriver` (shallow clone is fine). Never guess register offsets or
  bitmasks: derive them from the opened 580 source drop or the repo's `docs/` (its AGENTS.md §1).
- Build with the repo's Docker toolchain (`nvdriver-build:local`) over the host kernel headers; userspace tests
  in `nvdriver-test:local`. The Rust host toolchain lives in `~/.cargo/bin` — `sudo env PATH=...` or the build
  fails with `rustc not found`.
- Staging is mandatory per repo rule (`make modules_install INSTALL_MOD_PATH=...`): never overwrite a working
  driver's modules unless installing on purpose (`install.sh` is the sanctioned path).
- **Never hot-swap while the desktop session or any service holds `/dev/nvidia0`** (Xwayland/Wayland,
  `hermes-gateway`, inference serve). `rmmod` fails with `Module ... is in use` and the machine can hang. Install
  into the kernel (`AUTOLOAD=1`) and reboot instead. Stop consumers (`ninfer-volta`, `ninfer-serve`) first — they
  pin ~32 GiB of VRAM.
- The assistant cannot reboot. Hand the user the exact reboot/poweroff command and wait.
- `sudo` password inside a pipe: never put it on the command line; use stdin only (`echo ... | sudo -S -v`), and
  remember `echo pass | sudo -S dd ...` does NOT work: sudo consumes the password line, then `dd` reads EOF.
  Wrap the payload: `echo pass | sudo -S sh -c 'dd if=... bs=4 count=1'`.
- The `sudo` timestamp is per-tty and every terminal call gets a fresh tty, so a bare `sudo -n script` after an
  earlier `sudo -S -v` fails again with an interactive-auth error. Feed the password and run the script in ONE
  command: `printf '%s\n' "$PASS" | sudo -S -v >/dev/null 2>&1; sudo -n bash script.sh`. A sudo command left
  waiting for the approval card expires without running (the user never consented) — re-ask before retrying.

## Install / reinstall (kernel-installed path)

```bash
cd ~/workspace/nvdriver
PATH=/home/arkantu/.cargo/bin:$PATH AUTOLOAD=1 LOAD_DESKTOP_KMS=0 \
  SKIP_VOLTA_FOREVER=1 \
  MODPROBE_ARGS="pci_target=* runtime_engines=1 v100_hbm_ndiv=0" \
  ./install.sh 2>&1 | tee ~/workspace/nvdriver-docker/install-boot.log
```

- Firmware comes from the stock kernel object (`target/stock-580.178.04/nv-kernel.o_binary` → `gv100.fw` via
  `tools/fetch_580_kernel_object.sh`); it lands in `/lib/firmware/nvidia-rs/<ver>/`.
- The modprobe drop-in carries `alias char-major-195-* nvidia_rs`, blacklists the stock `nvidia*` modules, and
  pins `driver_version=<userspace version>` so the ABI version matches the installed libcuda. A mismatch gives
  "No devices were found" even when the GPU is healthy — but check the device first (see below); do not chase a
  version pin when the bring-up itself aborted.
- After any userspace/driver version change, regenerate CDI: `nvidia-ctk cdi generate` (a stale
  `/etc/cdi/nvidia.yaml` points at a `libcuda.so.<ver>` that no longer exists).
- `v100_hbm_ndiv`: `0` = 877.5 MHz (conservative default), 78/80/82 → 1053/1080/1107 MHz. Change only after the
  bring-up is stable.

## Rebuild loop for a patched module

```bash
cd ~/workspace/nvdriver-docker && ./build.sh modules   # host kernel headers inside nvdriver-build:local
# -> ~/workspace/nvdriver/kernel-open/nvidia_rs.ko; tools/check_kernel_module.py must print passed:true
```

After a build, swap the module in without re-running `install.sh`: `sudo bash ~/.hermes/cache/scratch/enable-nvdriver.sh`
(reverses the `.disabled` renames, installs the fresh `nvidia_rs.ko` over the installed one, `depmod`, enables
`nvdriver-tune`/`nvdriver-devnodes`, `update-initramfs`). Then the user reboots — or does a poweroff + power
on if the card is wedged. `restore-stock-nvidia.sh` is its inverse; keep both scripts in the scratch dir.

## Reading the bring-up: the `bringup note` trace

nvdriver emits `bringup note <tag_hex> <value_hex>` kernel lines at fixed checkpoints. This trace is the primary
bring-up telemetry. Recipe:

```bash
journalctl -k -b -1 -o short-precise | grep 'bringup note' > /tmp/notes-bootN.txt
```

- Keep `-o short-precise`: the millisecond timestamps are half the diagnosis (a gap = an expired deadline).

- The tags are constants `NOTE_*` in `src/nvidia/kernel/acr_bringup.rs` (e.g. `NOTE_HS_IMAGE`, `NOTE_INSTANCE`,
  `NOTE_LOAD_STATUS`, `NOTE_PMU_CPUCTL_BEFORE`, `NOTE_FLUSH_SAVED`, `NOTE_FLUSH_PAGE`). `grep -n 'pub const NOTE_\|NOTE_.*=>'`
  on that file maps every emitted tag to its meaning; do it before interpreting values.
- Compare the sequence against a **passing** trace of the same GPU from an upstream issue (search
  `gh api 'search/issues?q=repo%3Anvdriver%2Fnvdriver+...'`, then `gh api repos/nvdriver/nvdriver/issues/N{,/comments}`, NOT `gh issue view --comments` whose piped output is
  trimmed to a single line — dump to JSON and parse with python3).
  Align on a shared tag (not by index: our cold boot may emit extra early notes the other trace lacks) and diff
  in Python, never by eye.
- Read the **timestamps**, not just values: a gap of exactly the driver's default wait deadline means a poll loop
  expired. `AcrIo::timeout(0)` uses the default (seconds-long) deadline regardless of the `Wait` variant, and
  `bar2_setup::flush_register` writes `FLUSH` (0x700000) and polls `&3` until zero — with a dead card returning
  0xffffffff it spins the whole deadline (20 s on this host). A `LOAD_STATUS` ending in `...65` is that timeout.
- Cross-check the raw notes against the code path in `src/nvidia/kernel/acr_bringup.rs` (`impl acr_load::Services for AcrIo`),
  `src/nvidia/src/gpu/acr_load.rs` (`run_hs`) and `src/nvidia/src/mmu/bar2_setup.rs`. Many methods in the plain
  `AcrIo` path return `unavailable(SERVICE_MEMORY)` because the real transfer runs through `Bar2Services` once
  BAR2 is bound — do not jump to "the memory service is missing" as the root cause.

See `references/acr-bringup-notes.md` for the tag table, the timeout semantics and the cold-boot vs
POSTed-boot note-sequence difference on this V100.

## Cold power-on vs reboot after stock init (the failure that is not the driver's)

Observed on Khazad-dum (2026-12-27), same `2304de0` tree, same firmware:

- After `install.sh` + **full poweroff/power-on** the bring-up aborted while mapping the HS image:
  `41430030 = 0x90000065` (LOAD_STATUS timeout), 20.000 s between `41430024` and `41430025` (the default
  `AcrIo` deadline), then every read returns `0xffffffff` and the card stays wedged until the next poweroff.
- After rolling back to stock 580.196.07, letting it run the card (ninfer serving ~32 GiB), and reinstalling a
  freshly built `nvidia_rs.ko`, a plain `reboot` brought nvdriver up in **0.44 s**: `41430030 = 0x00000000`,
  `41430027 = 0x10` (PMU halted at entry, same as the failing boots), zero `0xffffffff` reads, zero timeout
  hits. `nvidia-smi` OK, `cuda_probe` 1 device (cuMemAlloc only fails because ninfer already holds 32 GiB),
  `ninfer-volta` :8090 serves qwen4-35b-a3b.
- So the HS-load hang is **intermittent / boot-dependent**, not a deterministic cold-state bug: one healthy boot
  with stock is enough to make the next reboot succeed. If a boot aborts at the HS mapping, the quickest retry
  is to restore stock, reboot, then reinstall nvdriver and reboot again — instead of another poweroff.
- First-boot benchmark (nvdriver, `v100_hbm_ndiv=0`, qwen4-35b-a3b): decode short 147.9/143.7/145.7 t/s
  (stock 144.4/142.0/141.0), prefill ~3.8–4.2k t/s (stock ~4.0–4.5k), decode at 8.6k ctx 100.3/101.1 t/s
  (stock 115.6/116.5).
- With `v100_hbm_ndiv=82` (HBM 1107 MHz, `clocks.max.memory` still reports 877 — ignore it, trust
  `clocks.current.memory`): clean run gives decode short 131.3/134.1/145.0, decode at 8.6k ctx 110.8/109.6,
  prefill 8.6k 3.87–3.99k t/s, prefill 35k 3.87k (9.08 s). Run-to-run spread is ±10 % (mostly the MTP
  accept rate, 0.29–0.35), so ndiv=82 is roughly neutral overall: better on context decode (+9 %), noisier
  on short decode. Bench after `systemctl restart ninfer-volta` to avoid prompt-cache hits on the 35k prompt.
- Real memory bandwidth on the PCIe card (own 512 MiB D2D copy microbench, GPU idle): 877.5 MHz = 816.6 GB/s,
  1107 MHz (`ndiv=82`) = 1016.4 GB/s (+24.5 %). The unlock is real, but LLM throughput does not follow while the
  thermal guard caps the board at 140 W (SM stuck ~1100-1275 of 1380 MHz, `sw_power_cap Active`).
- `nvdriver-tune calibrate`: the always-on `nvdriver-tune watch` daemon holds `/dev/nvidia0`, so `calibrate`
  reports `skipped 1 busy` — `systemctl stop nvdriver-tune.service` first (restart after). Also stop
  `ninfer-volta` and drop explicit `v100_hbm_ndiv=NN` from `/etc/modprobe.d/nvdriver.conf` (explicit non-default
  values make the tune tool leave the card alone); do `nvdriver-tune reset` if a stale profile exists.
  Live writes to `v100_hbm_ndiv` / `_map` only land on a strictly quiescent 1 Hz tick — with `ninfer-volta`
  running they sit queued and `hwmon mem_clock_mhz` stays put. Calibrate certifies HBM at 82 (1107 MHz) on this
  card, but the GPC stage requests 190 (1425 MHz) and hwmon only shows 1275 MHz because of the 140 W cap, so it
  aborts with `calibrated 0 GPU(s)` and the profile stays `unprofiled` (only `hbm_ndiv=82` saved).
- DECISIVE: the earlier "no gain" result was the 140 W `v100-thermal-guard` cap, not the driver. With the guard
  stopped and `nvidia-smi -i 0 -pl 250` (needs `-i 0`, plain `-pl` after `-pm 1` returns Insufficient Permissions),
  HBM 1107 MHz, qwen4-35b-a3b: decode short 148-168 t/s, ctx 8.6k 123-141 t/s, prefill 8.6k 5.5k t/s, prefill
  35k 5.4-5.6k t/s (6.3-6.5 s) vs stock 4.0k (8.7 s) at 140 W. Peak during bench: 86 C, 199.6 W, SM 1290 MHz,
  no hw_thermal_slowdown. Guard since 2026-12-27: /opt/v100-fan/thermal-guard.py PL_NORMAL=250, PL_HOT=180,
  TEMP_HOT=85, TEMP_COOL=78 (backup: thermal-guard.py.bak-20261227); under long load it flaps 250->180 W when
  the 85 C slowdown bit (0x20) fires, then back at <=78 C. Idle is 74-75 C at 50 W because the Pi fan runs low.
  Bench prefill 35k only counts a fresh `systemctl restart ninfer-volta` (cache_n=0), otherwise prefill reports
  ~430 t/s from the prompt cache.

### Diagnostic notes added to `acr_bringup.rs` (tags `0x4143_0078..007c`)

- `0078 NOTE_ACCESS_BEFORE`: last access before the first failure, `(kind << 30) | offset`, kind 0 reg read,
  1 reg write, 2 BAR2 read, 3 BAR2 write.
- `0079 NOTE_ACCESS_FFFF`: first read that returned `0xffffffff` (same encoding); `007a NOTE_ACCESS_ERR` first
  access returning an error. One note per kind (atomic bitmask) so polling loops never flood the log.
- `007b NOTE_WAIT_START`: a timed wait starts — `Wait::line()` on the BAR2 side (`0x2a3` flush, `0x15d8` bind),
  `microseconds | 0x4000_0000` on the Falcon side. `007c NOTE_WAIT_HIT`: deadline reached
  (`line | 0x2000_0000` for Falcon).
- The instrumented module is an ordinary `./build.sh modules` build + `enable-nvdriver.sh`; it changes no
  behaviour and can stay while diagnosing.

## Is the card wedged? (decide before touching config)

Register reads of `0xffffffff` on BAR0/BAR1 mean the GPU has dropped off the bus, even though `lspci -vv` still
shows a plausible config space (Region 1 = 32G, Resizable BAR caps). The laptop-world remedies do not exist here:

- `echo 1 > /sys/bus/pci/devices/0000:01:00.0/reset` → **I/O error** (V100 has no FLR). Not available.
- VFIO unbind/rebind is not an option with IOMMU off.
- A warm `reboot` keeps the broken device state; recovery is a **full poweroff** (`sudo poweroff`) then power on,
  so the BIOS POST re-initialises the card. Tell the user explicitly: poweroff, not reboot.
- A failed bring-up leaves the driver holding a DMA context: `rmmod nvidia_rs` then fails with "Module in use"
  until the next cold boot. Retired modules refuse to unload by design (do not fight it; plan a reboot).
- After a full power cycle, verify the card is really back on stock (`nvidia-smi`, `/proc/driver/nvidia/version`)
  before starting the next diagnostic or editing any config. Never change parameters while the GPU state is
  unconfirmed — a successful bring-up requires a healthy card at boot.

## Rollback to stock (reversible)

Keep the nvdriver install reversible: rename, don't delete. Drop-in and unit names come from the install:

```bash
# permanent script lives in ~/.hermes/cache/scratch/restore-stock-nvidia.sh
# (renames configs/udev/systemd modules to *.disabled, regenerates initramfs)
sudo bash ~/.hermes/cache/scratch/restore-stock-nvidia.sh
sudo reboot   # or poweroff + power on if the card is wedged
```

Verify before rebooting: `lsinitramfs /boot/initrd.img-$(uname -r) | grep -c nvidia_rs` must be **0** and
`ls /etc/modprobe.d/nvdriver.conf.disabled /lib/modules/$(uname -r)/updates/nvdriver*.disabled` present. A
non-zero count means the initramfs was not regenerated (`update-initramfs -u -k $(uname -r)`).

After the machine is back on stock: `nvidia-smi` and `cat /proc/driver/nvidia/version` must show the pinned
580 version; `ninfer-volta` (:8090, CDI) is the benchmark target, driven from `~/workspace/nvdriver-docker/bench.py <tag>`
(baseline `benchmarks/bench-stock-580.196.07.json`).

## Verification gates (in order, before claiming success)

1. `modinfo nvidia_rs` shows the module with the intended params; `ls /dev/nvidia0` exists.
2. `cat /proc/driver/nvidia/version` matches the pinned userspace version.
3. `nvidia-smi` lists GPU `01:00.0`, then `cuda_probe` in `nvdriver-test:local` reports 1 device and runs a
   kernel (UVM loads on first unified-memory use).
4. Only then benchmark: `python3 ~/workspace/nvdriver-docker/bench.py <tag>` against the stock baseline, and
   record prefill + decode at a fixed prompt length.

If step 3 fails with "No devices were found", do NOT tweak `driver_version` or CDI — read the bring-up notes
and check whether the card is returning `0xffffffff` first.

## Pitfalls

- `rustc not found` in `install.sh` → put `~/.cargo/bin` in `PATH` for the sudo call.
- `gendwarfksyms: libdw.so.1` → install `libdw1`/`libelf1` on the build host.
- `kernel object not found: .../nvidia/nv-kernel.o_binary` → run `tools/fetch_580_kernel_object.sh`.
- Do not run the budget CUDA containers while the driver is not healthy — the first `open("/dev/nvidia0")`
  returns ENODEV and upstream tools report misleading firmware/ABI errors.
- A diagnostic that contradicts the user ("it worked before") needs measurements inline: show the tag values and
  timestamps, not a conclusion.
