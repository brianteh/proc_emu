![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Protocol Emulator — Tiny Tapeout / Jane Street competition entry

Open-source, general-purpose **protocol emulator ASIC** for the Tiny Tapeout
IHP CMOS5L shuttle: isolated microcoded engines plus shared protocol-assist
primitives (line codecs, bit-stuffer, DPLL edge-rebase, multi-poly CRC), so
UART, SPI, I²C, JTAG, SWD, PS/2, CAN, low-speed USB-style traffic — and
protocols that didn't exist at tape-out — are firmware, not silicon.

Scope note: USB low-speed is a **single-line packet reflex** today (NRZI,
stuffing, CRC, both directions). A real D+/D− pair needs one small RTL
increment, planned in `docs/USB_LS_PAIR_MODE.md`.

## Start here

**[`docs/INDEX.md`](docs/INDEX.md) is the map** — reading paths by role, which
configuration each document describes, the conventions, and a "where to find X"
lookup. The short path for a new collaborator:

1. `docs/SETUP.md` — install the toolchain; Windows and Linux each have a
   step-by-step guide (`SETUP_WINDOWS.md`, `SETUP_LINUX.md`). Do this first.
2. `docs/LIMITATIONS.md` — what the chip is, and what it is not.
3. `docs/ISA.md` — the 32-bit microcode a protocol is written in (frozen v0).
4. `docs/DATA_PATH.md` — how a byte moves: two FIFOs, the shifter, the crossbar.
5. `docs/VERIFICATION.md` — how anything here is proven, and what is not proven.
6. `docs/CAPABILITY_TRANSLATOR.md` — emulator *and* translator, and why that is
   a byte-level differential test.
7. `docs/DIFFERENTIATION.md` — what is new here, and what is not claimed.
8. `docs/PRIMITIVES.md` — which hardware helpers generalise (the CRC is a
   parameterised LFSR), which was dead (`LINE_SPEC` → `MATCH`), and what to add
   next, ranked against the cost of a re-harden.
9. `docs/EDGE_CAPTURE.md` — how to record an undescribed bus on chip and let
   the host CPU classify, decode or break it (plan, not built).
10. `docs/DRT_CONVERGENCE.md` — why the SRAM harden plateaus at ~2.3 k
    violations (98 % of them on Metal4, colliding with the power grid), and the
    ranked list of changes that could actually move it.
11. `docs/VIEWING_LAYOUT.md` — how to actually look at a run: the OpenROAD web
    viewer on any ODB, headless screenshots of it with `agent-browser`, and what
    is (and is not) on disk while detailed routing is in flight.
12. `docs/IHP_SRAM_INTEGRATION.md` — what makes the IHP SRAM easy or impossible
    for detailed routing in a compact tile: the macro's own pin/obstruction
    numbers, the reference design that hardened the same tile at zero DRC, and
    two floorplans ready to apply.
13. `docs/SHARED_STORE_PROPOSAL.md` — proposal only: one 256×32 SRAM with three
    64-word windows instead of three macros, the address arithmetic, the port
    bandwidth budget that decides it, and what it would change in the claims.

Two numbers look contradictory until you know the configurations: this tree
builds the **three-engine SRAM** variant (`src/config.json`, ≈50 % of the core),
while the measured **harden of record** is the **two-engine flop** configuration
(712,741 µm² = 58.99 %, WNS +1.2463 ns, `docs/W4_PROGRESS.md`).
`docs/INDEX.md` §"Which configuration are you reading about?" says which
documents describe which, and every result should be quoted with its
configuration.

Reproduce the whole Week-1/Week-2 state with one command:
`bash tools/verify_w1w2.sh`. Reproduce Week 3 (both suites, both
simulators, all mutants, both synthesis probes) with
`bash tools/w3_build.sh`. Week 4 is the ASIC record: `bash run_rtl_test.sh`,
then `bash run_harden.sh`, `bash run_gl_test.sh` and `bash run_precheck.sh`
(Docker Desktop with the cached LibreLane image is required for the harden).
Capture a waveform and open it in GTKWave with
`bash tools/wave.sh <case>`; validate the save files with
`python3 tools/wave_check.py`. Convert a captured FST into a VCD an external
decoder can read with `python3 tools/fst_to_vcd.py build/waves/<case>.fst`
(`docs/EXTERNAL_CROSSCHECK.md`). The full manual procedure, expected outputs
and per-signal waveform checks are in `docs/MANUAL_TESTING.md`.

---

## Tiny Tapeout template notes

This repository started from the Tiny Tapeout Verilog template. What still
matters:

- `info.yaml` declares `source_files` and `top_module` — update it when `src/`
  changes.
- `docs/info.md` is the datasheet text shown on the chip page.
- `test/` is the template's own cocotb bench; **this project's suites live in
  `verif/`** (engine and chip top), as mapped in `docs/INDEX.md`.
- **Provenance.** This project began from the Tiny Tapeout Verilog template
  (Apache-2.0). The template's 67 commits were removed when the repository
  history was re-rooted on 2026-12-13, so the commit authors no longer include
  the template maintainers; the licence, the SPDX headers and the file layout
  it provided are unchanged. Hashes cited in the week records are mapped in
  `docs/HISTORY.md`.
- Upstream: [tinytapeout.com](https://tinytapeout.com),
  [FAQ](https://tinytapeout.com/faq/),
  [local hardening guide](https://www.tinytapeout.com/guides/local-hardening/).
