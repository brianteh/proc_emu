# Architecture Proposal — Protocol Emulator ASIC

> **Superseded — kept for history.** This was the v0 proposal; the implemented
> design is in `src/`, the distilled decisions are in `ARCH_REVIEW.md`, and the
> reading map is `docs/INDEX.md`.

> Status: **DRAFT for decision** — v0 smoke design (fixed UART TX) is hardened
> through the CMOS5L flow; this document decides what replaces it.
> Constraints: 8×4 tiles (~32K logic cells), 24 digital pins (8 in / 8 out /
> 8 bidi), ≤60 MHz demo-board clock, program loaded over host pins.
> Deadline: 2027-01-18 AoE (~5 weeks).

## What we are differentiating from

The study reference (`../reference_project/`) is a **single shared engine** with
five protocol lanes under non-preemptive EDF, whose schedulability is *proved*
(Lean + pyRTA). Its identity: **determinism by analysis**. We will not
re-create it. We borrow its *methods* where they are generic (electrical pin
classes, registered macro inputs, mutation-tested checks, two-simulator traces)
but the architecture must be our own.

## The candidates

### A — Isolated sequencer lanes (PIO-family)

4–8 independent tiny sequencers, each with its own program counter, timer, and
pin(s); no shared execution resource, so contention is impossible *by
construction*. Verification is per-lane equivalence + an integration argument.

- ✅ Simplest to verify (no scheduler proofs); each lane testable alone.
- ✅ Each lane free-runs at its own rate — a 1 MHz SPI lane doesn't tax a 115200
  UART lane.
- ❌ Most-travelled road (RP2040 PIO does exactly this); novelty must come from
  the instruction set and tooling instead.

### B — Timestamped edge-list interpreter

Program = compiled list of *absolute* edge times with conditional re-issue on
sampled pins. The engine walks the list; branches rebase the clock, as in a
"waveform replay" machine. A protocol DSL compiles to the list and *proves* its
timing envelope before accepting the image.

- ✅ Novel program model; the assembler-refuses-what-it-cannot-time idea is a
  strong verification story.
- ❌ Single engine again — drifts back toward the reference's territory.

### C — Bit-cell microsequencer (recommended)

A **two-level design**:

1. **Reflex layer**: a programmable *slot machine* per pin group. A bit cell is
   **data**, not code: a small descriptor (drive pattern, drive-enable mask,
   sample point(s), next-cell index, optional conditional on the sampled bit,
   optional "wait for edge then rebase" for asynchronous receive). One bit
   period = one descriptor replay. Descriptors are indexed by time slot, so
   line timing never depends on instruction dispatch latency.
2. **Frame layer**: a tiny sequencer that walks descriptors for framing —
   start/stop conditions, address compare, CRC accumulation — by patching
   descriptor fields between bits, never by taking over the timed path.
3. **Pin classes are first-class**: each pin has a drive class
   (push-pull / open-drain / tri-state / input), and the assembler *refuses*
   any program that puts an open-drain or tri-state signal on a pin without
   an output enable.

- ✅ Timing is data-indexed (not dispatch-latency-coupled) — the strongest
  argument against "bit-banging jitter", and the piece neither PIO (dispatch-
  coupled) nor the reference (scheduler + proofs) has.
- ✅ Each layer verified independently: reflex layer by cycle-exact traces
  against a golden model; frame layer by protocol conformance suites.
- ✅ Natural fit for clock-recovered receive (a descriptor with "rebase on
  edge" *is* a software-defined sampler).
- ⚠ Risk: descriptor width vs. the 1 KB program store; must synthesize early
  to size the descriptor RAM vs. flop trade (flops first, SRAM macro only if
  the flop array does not fit — SRAM adds PDN/signoff work).

## Recommendation

**C**, with A as the fallback if the reflex layer cannot close timing at
60 MHz by the week-2 checkpoint. The verification write-up writes itself:
golden-model equivalence for the reflex layer, protocol conformance at the
pins, mutation-tested gates, and the assembler's timing-refusal property.

## Milestones (from flow-green to submission)

| Week | Milestone | Exit condition |
|---|---|---|
| 1 (now) | Flow green on smoke design | GDS + precheck clean, GL sim passes |
| 1–2 | Reflex-layer RTL + golden model | UART TX via descriptors on FPGA |
| 2 | Frame layer + assembler v0 | UART RX + SPI master demo programs in sim |
| 3 | I²C (open-drain classes) + protocol conformance suite | All three protocols in sim + on FPGA bench |
| 3–4 | One stretch protocol (JTAG/SWD or CAN-RX) + mutation-tested gates | Bench witness recorded |
| 4 | Harden of record at 60 MHz | Timing closed, GL cocotb green, precheck clean |
| 5 | Write-up, tooling docs, submission buffer | Repo public, submission form in |

## Open questions

1. Program store: flops vs. IHP SRAM macro (`RM_IHPSG13_1P_256x32`)?
   Decide at first synthesis (week 2), guided by mapped-cell area.
2. Stretch protocol: JTAG (drives the "tool" story) vs. CAN-RX (drives the
   "line coding" story) — pick one, not both.
3. Host load protocol: nibble-serial over `ui_in` (like the reference) or
   full-byte over 8 pins + strobe (simpler; costs all 8 input pins)?
