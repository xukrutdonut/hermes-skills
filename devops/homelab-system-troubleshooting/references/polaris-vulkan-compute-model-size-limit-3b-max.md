# Polaris Vulkan Compute Model Size Limit (3B Max)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


The RX 480 (Polaris, gfx803) has a fragile Vulkan compute implementation.
Models 7B+ with n-gpu-layers=999999 generate Vulkan shader kernels that
exceed the compute ring timeout window. The `GGML_VK_MAX_NODES_PER_SUBMIT=1`
and `GGML_VK_DISABLE_ASYNC=1` mitigations help with smaller models but
are insufficient for 7B — the individual shader kernels are too heavy,
not just the batch size.

Crash signature: `amdgpu 0000:01:00.0: ring comp_1.1.0 timeout` →
`GPU recovery disabled` → `finishing device` → unbind → renderD128
disappears → container exits (137) → port dead. dmesg enters infinite
`last message was failed ret is 0` loop every ~6 seconds.

Safe models for Polaris (verified stable): 1B and 3B GGUF only
(Llama-3.2-1B, Llama-3.2-3B, Qwen2.5-3B). The practical threshold is
~2GB GGUF file size; 4GB+ triggers ring timeouts.

When this crash occurs, the GPU enters a config-space-0xFF hung state
that NO software PCI reset can recover from. Only a full system reboot
or a PERST# hardware reset restores the GPU.

See `references/polaris-model-size-limit-oculink-perst-reset.md` for
the full crash chain, safe/blocked model lists, Hermes multi-agent
config for the RX480, and the OCuLink PERST# pinout.

