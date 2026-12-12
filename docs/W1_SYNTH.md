# Week-1 Synthesis Probe — Results & Decisions

> 2026-12-12. Yosys 0.63 (OSS CAD Suite), mapped against
> `sg13cmos5l_stdcell_slow_1p08V_125C.lib` (worst corner). Reproduce with
> `bash tools/w1_build.sh --synth` (logs: `build/synth_engine.log`,
> `build/synth_core.log`).

## Measurements

| Variant | Cells | Area (µm²) | Sequential share |
|---|---|---|---|
| pe_engine with 64-word **flop** program store | 9,819 | 210,692 | 57.2% (2,462 flops) |
| pe_engine **core only** (PROG_DEPTH=4 ≈ store removed) | 3,608 | 61,437 | 48.0% (~560 flops) |

Breakdown notes:
- The flop program store costs ~6,200 cells / ~149k µm² **per engine** for a
  mere 64 × 32-bit words (2,048 flops dominate the 2,462 total).
- The remaining ~560 flops are the useful engine state: OSR/ISR (64),
  FIFOs 2×16×8 (256), pc/state/counters/timers (~100), drive slots and
  config (~100).
- Cell mix of the core: heavy on `a21oi/a221oi` (cond/branch logic),
  `mux2` (FIFO/datapath selects), `dfrbpq` (state) — a normal
  control-engine profile; nothing exotic.

## Decisions (settled by data)

1. **Program store = IHP SRAM macros, not flops.** A 3-engine flop-store
   design would burn ~29.5K of the ~32K-cell budget on engines alone,
   leaving nothing for the host SPI, codecs, stuffer, CRC or crossbar.
   The flop arm stays in the RTL as a `MEM_TYPE`-style parameter (it is
   exactly what the FPGA prototype and the cycle-exact unit co-sim run
   against today); the ASIC integration instantiates
   `RM_IHPSG13_1P_256x32` per engine — 256 instructions each, 8× the
   week-1 capacity — with the CMOS5L `ExtendPowerStripes` PDN recipe from
   Tiny Tapeout's `ttihp-cmos5l-sram-example`.
2. **Engine count = 3** (the idea_4 "sweet spot"). Core engines ≈ 10.8K
   cells / 184k µm²; three dedicated SRAM macros (one per engine — no
   ping-pong arbiter, full-rate fetch); leaves ~20K cells of headroom for
   the host bus + register file (~2–4K), per-engine codec/stuffer/CRC
   (~1–2K each, to be re-measured in Week 2), and routing/CTS margin.
   4 engines remain possible but offer no protocol the 19-pin budget can
   simultaneously use; the area is better spent on FIFO depth and the
   bridge mux.
3. **FIFO depth = 16 bytes confirmed** (inside the core measurement
   above; deepening to 32 costs ~256 more flops ≈ 0.5K cells/engine — a
   dial we keep in reserve for USB/Ethernet engines in Week 2).
4. **Fetch path:** with a dedicated macro per engine the fetch is a
   macro-read → decode → execute pipeline (steady state one instruction
   per cycle, matching the ISA doc's wording). The flop-store week-1
   engine already closes the 2-stage fetch/execute structure; macro timing
   at 60 MHz must be checked against the macro's slow-corner lib in Week
   2 — the fallback is one wait state on taken-branch fetches only.

## What this does NOT yet cover

- The line codecs, bit-stuffer, DPLL resync and multi-poly CRC (Week-2
  scope, re-measure after they exist).
- The host SPI slave + register file + bridge mux (Week-3 scope).
- Place-and-route realities (congestion around macro pins, CTS) — the
  first full harden of record answers those.
