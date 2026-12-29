# Benchmarks (V100, measured 2026-11-09)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


qwen3_6_35b_a3b v2 CLI greedy: load ~75 s (SATA, ~380 MiB/s); prefill 284 tok/s (short prompt);
decode 135,9 tok/s no-MTP / 146 with MTP draft 2 (faster than llama.cpp's 89-94 via LM Studio).
Answer streams to STDERR, stdout gets only summary/1 byte.

### Benchmark sweep procedure (CLI, production box)

The CLI binary lives ONLY in `ninfer-serve` (`/build/apps/ninfer` — the self-contained ninfer-v100:bench image; the old `/src/build-v100/apps` path is gone now that the runtime dir moved and the container was recreated). `ninfer-build` has no CLI — run all benches through `docker exec ninfer-serve bash -c "..."` (double quotes outer, single quotes inner). Stop serve FIRST from inside the container:
`kill $(pgrep -f "^/build/apps/ninfer-serve" | head -1)` — host-level TERM kill fails (the
process is container-owned) — then VERIFY with `nvidia-smi --query-compute-apps`: the engine may
ignore TERM and keep its ~29 GiB of VRAM while `pgrep` inside the container shows only defunct
zombies; escalate to `sudo kill -9 <pid>` using the HOST pid nvidia-smi reports. Sleep ~8 s and
re-check the compute list is empty before benchmarking.

```bash
M=/models/qwen3_8_27b_nvfp4.ninfer
for args in "--kv-dtype int8 --spec mtp --lm-head-draft --draft-tokens 3" ...; do
  docker exec ninfer-serve  bash -c "/build/apps/ninfer $M --prompt '...fixed prompt...' \
    --max-context 4096 --max-new 128 --greedy $args" 2>&1 | grep -E "prefill speed|decode speed|overall|acceptance"
done
```

- Restore production LAST via the serve script; it takes a bare FILENAME (it prepends `/models/` —
  a full path dies with a double-prefix error), and allow ~2 min load + health probe.
- Launching sweeps with background=true WITHOUT notify_on_complete=true runs silently; poll with
  process_manage (per-call wait clamped to 180 s, so re-poll long sweeps).
- Sweep in batches of ~3-5 legs appending to output; a timeout mid-sweep keeps completed-leg output
  - **Throttle can strike at IDLE and silently corrupt a whole sweep: never report bench numbers from a
    throttled GPU.** Check GPU health BEFORE the first leg, not just between runs: `nvidia-smi
    --query-gpu=temperature.gpu,clocks.sm,power.draw,power.limit,clocks_throttle_reasons.active`.
    Throttling signature = SM clock pinned near a floor (~135 MHz) with util 100% and power draw stuck
    low (~40 W), temp >= ~80 C, and reason `0x0000000000000020` (HW_SLOWDOWN); confirm the mechanism with
    `nvidia-smi -q -d PERFORMANCE` -> `SW Thermal Slowdown : Active` and its accumulated time, plus a
    `Current Power Limit` well below the card's default. On a throttled V100 the engine's decode collapses
    to ~1/10 the healthy figure (e.g. 19 vs 207 tok/s on the same Gemma artifact) and prefill drops ~5x —
    numbers that look plausible but are pure clock collapse, not engine behavior. Fixing it needs root
    (`nvidia-smi -pl <default>` to restore a cut power limit, `--gpu-reset`, or chassis cooling); if the
    sandbox has no sudo, tell the user and pause rather than write up the throttled numbers. Between
    aggressive runs expect ~72 C, ~1380 MHz, no throttle reason.

### Known-good configs (real Spanish text, 4K ctx, greedy)

| model | config | prefill | decode |
|---|---|---:|---:|
| qwen3.6-35b-a3b | bf16 + MTP K=2 | 297 | 146 |
| qwen3.8-27b nvfp4 | bf16 + MTP K=2 | 178 | 54.9 |
| qwen3.8-27b nvfp4 | **int8 KV + lm-head-draft + MTP K=3** | 178 | **68.1** |
| qwen3.8-27b nvfp4 | int8 + lm-head-draft + MTP K=6 | 175 | 66.8 |
| qwen3.8-27b nvfp4 | int8 + DFlash2 K=7 | 180 | 64.2 |
| **qwen3.8-35b-a3b-distill** | MTP K=3 + proposal head | 270 | 135 |
| qwen3.6-35b-a3b-v3 (respaldo) | MTP K=3 + proposal head | 266 | 155 |

Reading the numbers: `lm-head-draft` is a no-op at K=1; MTP acceptance on real text is far below
the 99% synthetic ceiling, so decode rises K=1->3 (50->68 on 27B, int8) and saturates ~K=5-6.
Repetitive/8K+ contexts lift acceptance (78%) and decode. The 35B-A3B MoE beats the 27B dense in
every config — the 27B only matters for quality, and it fits fully in VRAM. NOTE 2026-11: upstream
ninfer has no expert offload, BUT the PRODUCTION fork (JimmyMax, ~/produccion/ninfer-v100) DOES —
its binary exposes `--expert-residency device|host|disk` for BOTH gemma-4 and qwen3_5 MoE models
(verified in src/models/gemma4/model.cpp and src/models/qwen3_5/load/expert_sources.cpp: host moves
gate_up/down to a contiguous pinned RAM plane, disk reads from artifact files). Host residency frees
~14.7 GiB VRAM on gemma / ~20 GiB on qwen3.8-35b; host RAM 36 GiB is ample for one. Real cost:
offloaded experts run over PCIe (even with --expert-dma-share/--expert-misses staged+memlock), so
fine-grained A3B is paid hardest — qwen (8/256 experts/token, lm-head-draft+MTP) likely drops to
~30-50 tok/s; gemma 207->~60. Use host residency only to FREE VRAM (e.g. let ComfyUI/SDXL coexist
with ninfer), never for a fast deploy. Restore production via ninfer-serve.sh after any offload
bench. The `empero-ai/Qwen3.8-35B-A3B-Distill` converted artefact
(decode 135) is ~13 % slower than the repo's `qwen3_6_35b_a3b-v3` (155) and far below the Gemma-4-26B
prod (~207) — same 20.2 GiB VRAM; convert all three with `--proposal` if `--lm-head-draft` will be
used, and prefer the distill only when its newer knowledge/multimodal edge is the point, not speed.

