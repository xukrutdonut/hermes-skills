# ACR bring-up notes and timeout semantics (nvdriver on V100)

Depth file for `nvdriver-v100-ops`. Re-derive concrete tag numbers from the checked-out source before quoting
them in a report — the repo adds notes over time.

## Where notes come from

`src/nvidia/kernel/acr_bringup.rs` defines `NOTE_*` constants and calls `notes.note(TAG, value)` at checkpoints
of ACR bring-up (PMU capture, BAR2 mapping of HS image, `run_hs`, load status). The kernel prints each as
`bringup note <tag_hex> <value_hex>`. Decode with:

```bash
grep -n 'NOTE_' src/nvidia/kernel/acr_bringup.rs
```

Key tags to recognise by role (values live in the source):

| role | constant family |
|---|---|
| HS image / instance descriptor mapping | `NOTE_HS_IMAGE`, `NOTE_INSTANCE` (tags passed by `acr_load::TAG_*`) |
| ACR load status word | `NOTE_LOAD_STATUS` |
| PMU state before launch | `NOTE_PMU_CPUCTL_BEFORE`, `NOTE_PMU_SCTL_BEFORE`, `NOTE_SCRATCH1_BEFORE`, `NOTE_SEC2_CPUCTL` |
| BAR2 flush / mapping | `NOTE_FLUSH_SAVED`, `NOTE_FLUSH_PAGE`, `NOTE_IMAGE_BUS` |
| PMU wait / timeout probes | `NOTE_PMU_TIMEOUT`, `NOTE_PMU_2F8_STATUS` |

## Timeout semantics that explain a frozen trace

- `AcrIo::timeout(0)` returns the driver default deadline (seconds long). `impl bar2_setup::Io for AcrIo`
  routes every `Wait` variant (`Bind`, `Flush`, `InvalidateQueue`, `InvalidateAck`) through `timeout_start(_) =>
  self.timeout(0)` — the variant is ignored, so all waits share the default.
- `bar2_setup::flush_register`: writes 1 to `FLUSH` (0x700000 offset class) and polls `read32(FLUSH) & 3`.
- `bar2_setup::invalidate_space`: waits `MMU_CONTROL & 0xff0000 != 0`, writes PDB low/high, `MMU_INVALIDATE`,
  waits ack bit 0x8000.
- When the card stops answering, every read returns `0xffffffff`: the poll never sees zero and burns the whole
  deadline. So the **timestamp gap** between the last sensible note and the next note is the diagnostic: a gap
  equal to the default deadline pins the failure to a poll loop inside that window.
- A `LOAD_STATUS` value of the form `0x90000065` / `...65` is the timeout status (`0x65` = `bar2_setup::TIMEOUT`).
  `0x80000003`, `dead0007`-style alarm words and `0x80000056` (NV_ERR_NOT_SUPPORTED) seen around it are
  downstream symptoms.
- `impl acr_load::Services for AcrIo` has many `unavailable(SERVICE_MEMORY)` / `unavailable(SERVICE_LEVEL2_CACHE)`
  methods (`copy_to`, `copy_from`, `fill`, `bus_flush`, `transfer_begin/end`, `os_flush`, `l2_invalidate_evict`).
  That is expected: the live path uses `Bar2Services` (`src/nvidia/src/gpu/acr_load_bar2.rs`) once BAR2 is bound.
  Do not report "missing memory service" as the root cause. Notes emitted only by the plain path (e.g. no
  `NOTE_FLUSH_SAVED` set) tell you BAR2 was never bound before the failure.
- `descriptor_free` in `AcrIo` is a no-op on purpose (the PMU may still fetch the image after a failed halt
  wait; unload logic decides) — a free with no side effect is not the bug either.
- `enable_resizable_bar` is not a lever on V100: the grep over `src/nvidia/kernel` shows it is only consumed by
  the ReBAR-assessing (Blackwell/GSP) paths, and with a full 32 GiB BAR1 aperture `bar1_bringup` gates the
  dynamic-BAR1 path off — expect no behaviour change from that knob on a Volta card.
- A timeout does not abort the whole bring-up: `acr_load::launch` calls `flcn::reset_phase_with(...)` and discards
  its `Result`, and `scrub_wait` breaks and returns `Ok` when the deadline expires. So a full-deadline gap can be
  swallowed and the trace resumes mid-segment with the card already silent; read gaps together with the notes
  on both sides before deciding where the wedge happened.

## Comparing against a passing trace

A passing V100-PCIE-32GB trace (from an upstream issue's `bringup note` dump) starts with the devinit/BAR2
setup notes of a card that came out of POST with a warm PMU (CPUCTL running), then `HS_IMAGE` → `INSTANCE` →
`LOAD_STATUS` within a few milliseconds.

A cold-boot trace on Khazad-dum differs from the start:

- It emits an extra cluster of early notes (tags in the `0x4449xxxx` family) before the shared devinit notes,
  and the PMU is **halted** (`PMU_CPUCTL = 0x10`, SCTL `0x3000`-class), i.e. it is the driver's own cold-init
  path rather than a POST-initialised card.
- Align the two traces on a shared note that both contain (a status note such as the SEC2 CPUCTL checkpoint),
  then diff the tails in Python (`difflib`) — index alignment from 0 is meaningless.
- After `HS_IMAGE`/`INSTANCE` the cold-boot trace on the failing host stops advancing for the full default
  deadline while BAR0/BAR1 reads turn into `0xffffffff`; the passing trace completes the same segment in ~1.5 ms.

What that means operationally: the card drops off the bus **inside the BAR2 mapping / HS-image transfer segment**
of cold bring-up, not at ABI/version negotiation.

## Localising the dead access (instrumentation recipe)

Do not scatter `notes.note(...)` through the library (`acr_load.rs`, `bar2_setup.rs` are chip-agnostic and have no
`notes` handle). Instrument at the kernel-side `AcrIo` in `src/nvidia/kernel/acr_bringup.rs`, which gates every
host access:

- Keep two module-level `AtomicU32` (`TRACE_LAST`, `TRACE_SEEN`). `TRACE_LAST` holds the last access as
  `(kind << 30) | offset` with kind 0 register read, 1 register write, 2 BAR2 read, 3 BAR2 write; update it in
  `register_read` / `register_write` / `bar2_word` / `bar2_store`.
- On the first `Ok(0xffffffff)` per kind and the first `Err` per kind, emit two notes: the stored `TRACE_LAST`
  (what was done immediately before) and the failing access. Tags `0x4143_0078..007c` were free (BEFORE,
  ACCESS_FFFF, ACCESS_ERR, WAIT_START, WAIT_HIT).
- In `impl bar2_setup::Io for AcrIo`: note `wait.line()` in `timeout_start`, and once on the first `timeout_check`
  that returns `TIMEOUT`. In `impl flcn::Io for AcrIo`: same idea, value `microseconds | 0x4000_0000` on start
  and `line | 0x2000_0000` on hit so the two value domains stay distinguishable.
- Dedupe every note with `fetch_or` on a bitmask in `TRACE_SEEN` — a poll loop would otherwise flood the journal
  with one `bringup note` per spin.
- Rebuild with `~/workspace/nvdriver-docker/build.sh modules`, install the fresh `nvidia_rs.ko`, and read the
  trace after a **cold boot** (the module must own the card from boot for the failure to reproduce):
  `journalctl -k -b -1 -o short-precise | grep 'bringup note'`.

That yields the ordered sequence of timed-wait starts/hits plus the exact pair "access before the first
`0xffffffff` read / the read that saw it" — enough to name the operation that takes the card off the bus.

## Benchmarks under nvdriver

Compare only against the stock 580 baseline on the same host (`benchmarks/bench-stock-580.196.07.json`), same
model and prompt lengths; report prefill and decode separately and note the HBM `v100_hbm_ndiv` setting alongside
(clock changes confound decode numbers).
