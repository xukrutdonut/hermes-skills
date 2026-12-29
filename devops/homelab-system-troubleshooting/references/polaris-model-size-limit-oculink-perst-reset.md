# Polaris Model Size Limit + OCuLink PERST# Hardware Reset

## System

Khazad-dum: Intel Arc Pro 130T (iGPU, 00:02.0) + AMD RX 480 (dGPU,
01:00.0, amdgpu, card1/renderD128). eGPU via OCuLink/M.2 adapter on
root port 00:06.0 (Arrow Lake-H PCIe Root Port #9). Kernel
7.0.0-31-generic. `intel_iommu=off iommu=off pcie_aspm=off
amdgpu.lockup_timeout=10000 amdgpu.runpm=0`.

## Crash: Qwen2.5-Coder-7B Inference on Polaris

### Failure chain

1. LM Studio container (`lms-amd-rx480`, port 1235) loads
   Qwen2.5-Coder-7B-Instruct Q4_K_M (4.4GB) with n-gpu-layers=999999
   (all layers in 8GB VRAM).
2. Inference triggers heavy Vulkan compute shader load on the Polaris
   compute ring (comp_1.1.0).
3. dmesg: `amdgpu 0000:01:00.0: ring comp_1.1.0 timeout, signaled
   seq=4779, emitted seq=4781`
4. `amdgpu 0000:01:00.0: GPU recovery disabled.` (kernel param
   `amdgpu.gpu_recovery` not set to 1)
5. `amdgpu 0000:01:00.0: finishing device.` → driver does unbind.
6. renderD128 and card1 disappear from /dev/dri and /sys/class/drm.
7. Container exits (code 137). Models on port 1235 become unreachable.
8. dmesg enters infinite loop: `amdgpu 0000:01:00.0: last message
   was failed ret is 0` every ~6 seconds.

### Root cause

Polaris (gfx803, Ellesmere, device 1002:67df) has a fragile Vulkan
compute implementation in the amdgpu driver. Large models (7B+) with
n-gpu-layers=999999 generate Vulkan shader batches that exceed the
compute ring's timeout window. The `GGML_VK_MAX_NODES_PER_SUBMIT=1`
and `GGML_VK_DISABLE_ASYNC=1` mitigations in the container env help
with smaller models but are insufficient for 7B — the individual
shader kernels themselves are too heavy, not just the batch size.

### Fix: model size limit 3B max

Move all 7B/8B GGUF models out of the RX480 model directory. Keep
only 1B and 3B models:

```bash
mkdir -p /home/arkantu/modelos/rx480-disabled
mv /home/arkantu/modelos/rx480/Qwen2.5-Coder-7B-Instruct /home/arkantu/modelos/rx480-disabled/
mv /home/arkantu/modelos/rx480/Meta-Llama-3.1-8B-Instruct /home/arkantu/modelos/rx480-disabled/
mv /home/arkantu/modelos/rx480/Ministral-8B-Instruct-2410 /home/arkantu/modelos/rx480-disabled/
# Remaining: Llama-3.2-1B, Llama-3.2-3B, Qwen2.5-3B — all stable
```

Safe models for Polaris RX480 with Vulkan (verified stable):
- Llama-3.2-1B-Instruct Q4_K_M (771M)
- Llama-3.2-3B-Instruct Q4_K_M (1.9G)
- Qwen2.5-3B-Instruct Q4_K_M (1.8G)

Models that crash Polaris (DO NOT USE on RX480):
- Qwen2.5-Coder-7B-Instruct Q4_K_M (4.4G) — confirmed crash
- Meta-Llama-3.1-8B-Instruct Q4_K_M (4.6G) — high risk
- Ministral-8B-Instruct-2410 Q4_K_M (4.6G) — high risk

The 4GB VRAM usage threshold is the practical limit for Polaris
Vulkan compute. Models under 2GB GGUF are safe; 4GB+ triggers ring
timeouts.

## Recovery: OCuLink PERST# Hardware Reset

### Why PSU power cycle alone doesn't work

After the ring timeout crash, the GPU enters a hung state where:
- `lspci` still shows the GPU at 01:00.0
- Config space reads return 0xFF (`!!! Unknown header type 7f`)
- `setpci -s 01:00.0 0.b` returns `ff`
- No PCI operation works: bind hangs, rescan hangs,
  reset_subordinate returns I/O error, secondary bus reset via
  Bridge Control register (setpci 3E.w=0040) has no effect
- Link stays at 2.5 GT/s x4 (degraded/baseline)

The 24-pin ATX power cycle cuts the GPU's main 12V/3.3V/5V rails,
discharging capacitors. But the OCuLink cable carries 3.3Vaux from
the motherboard and maintains the PCIe reference clock. The GPU's
PCIe logic retains its hung state across the power cycle because
PERST# (PCIe Reset) is never asserted — the reset signal that
re-initializes the GPU's PCIe endpoint logic.

### Software resets that DO NOT work on hung Polaris

All of these were tested and fail when config space is 0xFF:

| Method | Command | Result |
|--------|---------|--------|
| Driver bind | `echo 0000:01:00.0 > /sys/bus/pci/drivers/amdgpu/bind` | hangs (timeout) |
| Bus rescan | `echo 1 > /sys/bus/pci/rescan` | hangs (timeout) |
| reset_subordinate | `echo 1 > .../0000:00:06.0/reset_subordinate` | I/O error |
| Secondary bus reset | `setpci -s 00:06.0 3E.w=0040; sleep 1; setpci -s 00:06.0 3E.w=0000` | no effect, config still 0xFF |
| Link retrain | `setpci -s 00:06.0 50.w=2040` | no effect, link stays 2.5 GT/s |
| Device remove | `echo 1 > /sys/bus/pci/devices/0000:01:00.0/remove` | hangs (timeout) |
| gpu-recovery.sh | `/usr/local/sbin/gpu-recovery.sh` | hangs (timeout 60s) |

### Hardware solution: PERST# interrupt on OCuLink

The OCuLink connector has a PERST# pin (PCIe Reset, active low).
Cutting this signal forces a full PCIe endpoint reset at the hardware
level — the GPU's PCIe logic re-initializes from scratch, clearing
any hung state.

**OCuLink pinout (SFF-8611/8612, 8-lane):**
- Pin A1: PERST# (PCIe Reset, active low, 3.3V)
- Pin A2: REFCLK+ (100 MHz differential clock+)
- Pin A3: REFCLK- (100 MHz differential clock-)
- ... (lanes and ground)

**Option 1 — Momentary switch on PERST# (recommended):**
Install a momentary push-button (NC, normally closed) on the PERST#
wire. Recovery procedure:
1. Press button (PERST# → 0V) for 2 seconds
2. Release button (PERST# → 3.3V)
3. Wait 5 seconds
4. Run: `echo 1 > /sys/bus/pci/devices/0000:00:06.0/rescan`
5. Verify: `lspci -s 01:00.0`, `ls /dev/dri/renderD128`
6. Bind: `echo 0000:01:00.0 > /sys/bus/pci/drivers/amdgpu/bind`

**Option 2 — Switch on PERST# + 24-pin (belt and suspenders):**
Cut both the 24-pin main power and PERST#. This ensures a full
power-on reset sequence. The PSU power cycle discharges capacitors
while PERST# reset clears the PCIe endpoint state.

**Option 3 — GPIO-controlled relay on PERST#:**
A relay on the PERST# line controlled by a Raspberry Pi GPIO or
USB relay. The watchdog script can trigger automatic recovery:
```bash
# Trigger hardware reset via GPIO
echo 0 > /sys/class/gpio/gpioN/value  # PERST# low
sleep 2
echo 1 > /sys/class/gpio/gpioN/value  # PERST# high
sleep 5
echo 1 > /sys/bus/pci/devices/0000:00:06.0/rescan
```

### Why config space 0xFF needs PERST#, not just power cycle

Config space 0xFF means the GPU's PCIe endpoint controller is not
processing any Transaction Layer Packets (TLPs). The link is
physically up (root port sees a device) but the endpoint's config
space state machine is stuck. Only PERST# (or a full cold boot with
power disconnected) resets the endpoint controller. A PSU power
cycle without PERST# interruption leaves the 3.3Vaux rail and
reference clock active, so the endpoint state survives.

## Hermes Multi-Agent Configuration for RX480

### Delegation config

The Hermes `delegation` section in `~/.hermes/config.yaml` controls
which model the subagent uses. To point delegation to the RX480:

```yaml
delegation:
  model: qwen2.5-3b-instruct        # 3B max for Polaris stability
  provider: lmstudio
  base_url: http://127.0.0.1:1235/v1 # RX480 LM Studio port
  api_key: lm-studio
  context_length: 32768
  max_concurrent_children: 2
```

### Model aliases

Keep only safe-model aliases for the RX480. Remove all 7B/8B aliases:

```bash
# Remove unsafe aliases
hermes config unset model.aliases.amd8
hermes config unset model.aliases.amdcoder
hermes config unset model.aliases.amdgemma
hermes config unset model.aliases.amdministral

# Add safe 3B alias
hermes config set model.aliases.amdqwen3.base_url http://127.0.0.1:1235/v1
hermes config set model.aliases.amdqwen3.model qwen2.5-3b-instruct
hermes config set model.aliases.amdqwen3.provider lmstudio
hermes config set model.aliases.amdqwen3.context_length 32768
```

### No automatic fallback in Hermes delegation

Hermes delegation uses a single model+base_url with no built-in
fallback mechanism. If the RX480 (port 1235) is down, delegation
calls will fail. The user must manually switch the delegation
base_url back to the Intel Arc (port 1234) if the RX480 is
unavailable. There is no `delegation.fallback` config key.

### Port mapping

- Port 1234: Intel Arc (LM Studio host, renderD129) — always available
- Port 1235: RX480 (LM Studio container, renderD128) — fragile
- Port 8006: Intel Arc OpenVINO GenAI (intel-gemma4-optimum container)
- Port 8080: Intel Arc SYCL (llama-sycl container, ministral-8b)

## Session Context (2026-09-17)

This session diagnosed why Qwen2.5-Coder-7B crashes the RX480 and
why models disappear from the RX480 after the crash. The crash chain
was traced from ring timeout → GPU recovery disabled → finishing
device → unbind → renderD128 disappears → container exits → port
1235 dead. The root cause (7B model too heavy for Polaris Vulkan
compute ring) was addressed by removing all 7B/8B models. Hermes
delegation was reconfigured to use qwen2.5-3b on the RX480.

The GPU remained in config-space-0xFF hung state after PSU power
cycle. All software PCI reset methods failed. The user proposed
installing a physical interruptor on the 24-pin cable; analysis
showed that PERST# on the OCuLink is the correct signal to interrupt,
not the 24-pin. The session ended with the user considering the
PERST# hardware modification.

UNRESOLVED: The PERST# hardware reset has not been implemented yet.
The GPU requires a full system reboot to recover until the PERST#
switch is installed.