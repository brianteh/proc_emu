![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Protocol Emulator — Tiny Tapeout / Jane Street competition entry

Open-source, general-purpose **protocol emulator ASIC** for the Tiny Tapeout
IHP CMOS5L shuttle: isolated microcoded engines plus shared protocol-assist
primitives (line codecs, bit-stuffer, DPLL edge-rebase, multi-poly CRC), so
UART, SPI, I²C, JTAG, SWD, PS/2, CAN, low-speed USB-style traffic — and
protocols that didn't exist at tape-out — are firmware, not silicon.

Scope note: USB low-speed is a **single-line packet reflex** today (NRZI,
stuffing, CRC, both directions). A real D+/D− pair needs one small RTL
increment, proposed in `docs/USB_LS_PAIR_MODE.md` (updated for the current
`CODEC_CFG` map; not implemented).

## Start here

**[`docs/INDEX.md`](docs/INDEX.md) is the documentation map** — current vs
historical documents, reading paths, conventions, and a "where to find X"
lookup. For verification, **[`verif/README.md`](verif/README.md)** is the map.

Short path:

1. `docs/SETUP.md` — toolchain overview; Windows and Linux guides are
   `SETUP_WINDOWS.md` / `SETUP_LINUX.md`.
2. `docs/ISA.md` — the 32-bit microcode a protocol is written in (frozen v0).
3. `docs/DATA_PATH.md` — how a byte moves: two FIFOs, the shifter, the crossbar.
4. `verif/README.md` + `docs/VERIFICATION.md` — how everything is tested and
   what is not proven.
5. `docs/CAPABILITY_TRANSLATOR.md` + `docs/DIFFERENTIATION.md` — emulator and
   translator, and the claims this entry defends.
6. `docs/LIMITATIONS.md` — envelope of the recorded **2-engine flop harden**;
   the working tree (`src/`) builds the **3-engine SRAM** variant with edge
   capture (`docs/SRAM_VARIANT.md`, `docs/EDGE_CAPTURE.md`).

## What is implemented (current tree)

| Feature | Status |
|---|---|
| UART TX/RX 8N1, SPI master/slave **modes 0, 1, 2, 3**, I²C master open-drain write/read with clock stretch | Implemented as `.asm` programs, tested in cocotb and Rust UVM-like layer |
| 4×4 on-chip byte bridge (3 engines + host) | Implemented; tested for **UART↔SPI modes 0–3**, **SPI slave modes 0–3→UART**, **UART↔I²C**, **SPI modes 0–3↔I²C**; **matched vs unmatched sustained data-rate** cases included |
| Host SPI loader/register file, host FIFOs, CPU byte port | Implemented and tested |
| Edge capture on engine 2's 64×32 SRAM | **Implemented** (arm/dump/full/overrun/start guard, UART decode from capture log; not a plan) |
| CRC-32/reflected, programmable stuff threshold, MATCH, LOAD_CNT/DEC_JNZ/FLAG_SYNC | Implemented, verified by co-sim + mutants, covered by formal/CRC checks |
| Rust UVM-like verification layer (`verif/uvm_rs/`) | Implemented: Verilator C++ FFI, transactions, sequencer, driver/monitor/agent, scoreboard, coverage, Env; **34 tests** |
| Marlin stress layer (`verif/marlin_stress/`) | Implemented: Marlin 0.21.1 direct Verilator `cargo test --release`; **5 stress tests / 4932 randomized cases in 2.65 s** after build (host registers, SPI modes 0–3, UART↔SPI bridge) |
| SymbiYosys formal verification (`verif/formal/`) | Implemented: **4 k-induction proofs** (capture, FIFO, config/CRC, bridge/pin conflict) |
| USB low-speed | Single-line protocol pieces/reflex in simulation; real D+/D− pair mode proposed only |

## Verification at a glance

Everything is reproducible from WSL/Linux with:

```bash
bash tools/verify/run_all.sh                 # full verification
bash tools/verify/run_all.sh --no-mutants --no-synth
```

Individual layers:

```bash
bash tools/verify/run_lint.sh                # Verilator lint gate
bash tools/verify/run_cocotb.sh all both     # engine + top, Icarus + Verilator
bash tools/verify/run_rust_uvm.sh            # Rust UVM-like cargo test (FFI to Verilated pe_top)
bash tools/verify/run_marlin_stress.sh       # Marlin direct-Verilator high-volume stress suite
bash tools/verify/run_formal.sh              # SymbiYosys sby proofs
bash tools/verify/run_mutants.sh             # planted RTL defects -> suites must go red
```

Latest full pass (2026-12-16, WSL Ubuntu-22.04):

- Engine cocotb suite: **44/44** on Icarus and **44/44** on Verilator (cycle-exact
  against `tools/golden.py` plus wire-level peers; includes SPI modes 0–3).
- Chip-top cocotb suite: **49/49** on Icarus and **49/49** on Verilator
  (includes `test_protocol_bridge.py`: 17 bridge-mode tests, and S5 rate
  matched sustained 45 produced/44 delivered vs unmatched 102 produced/22
  delivered with intact delivered words).
- Rust UVM-like layer: **34/34** tests pass (`cargo test`: 3 unit + 4
  host/UART/I²C + 8 SPI master/slave modes 0–3 + 17 bridge + 2 rate tests).
- Marlin stress layer: **5/5** tests pass in 2.65 s after build, covering
  4864 host register checks, 32 SPI-mode cases (256 bytes each direction),
  20 UART→SPI and 16 SPI→UART bridge cases.  Tooling assessment: Marlin is
  the faster typed simulation frontend, while **rustdv 0.3** is the closer
  UVM-methodology replacement for the self-written layer (Verilator VPI
  host/vendoring + testbench port is the remaining migration work).
- SymbiYosys: **4/4** harnesses pass (`capture`, `fifo`, `config_crc`, `bridge`).
- Verilator lint: no errors and no `WIDTH*` / `LATCH` / `MULTIDRIVEN` /
  `UNOPTFLAT` / `CASEINCOMPLETE` warnings (remaining notices are the
  pre-existing 22 BLKSEQ, 21 UNUSEDSIGNAL, 1 UNUSEDPARAM style items).
- Formal verification drove two RTL corrections in `src/pe_engine.v`:
  simultaneous capture-arm + engine-start is refused, and FIFO clear
  (`ENG_CTRL[2]`) atomically overrides same-cycle pushes/pops at the single
  FIFO update site (preventing pointer/count divergence, the F65 error class).

Two numbers look contradictory until you know the configurations: this tree
builds the **three-engine SRAM** variant (`src/config.json`, ≈50 % of the core),
while the measured **harden of record** is the **two-engine flop** configuration
(712,741 µm² = 58.99 %, WNS +1.2463 ns, `docs/W4_PROGRESS.md`).
`docs/INDEX.md` §"Which configuration are you reading about?" says which
documents describe which, and every result should be quoted with its
configuration. Historical counts in the week records are snapshots at their
dates; the current counts are the ones printed by the commands above.

Legacy entry points still work for old notes: `bash tools/verify_w1w2.sh`,
`bash tools/w3_build.sh`, `bash run_rtl_test.sh`. Waveform capture/GTKWave and
FST→VCD conversion are in `docs/MANUAL_TESTING.md` and `docs/EXTERNAL_CROSSCHECK.md`.

---

## Tiny Tapeout template notes

This repository started from the Tiny Tapeout Verilog template. What still
matters:

- `info.yaml` declares `source_files` and `top_module` — update it when `src/`
  changes.
- `docs/info.md` is the datasheet text shown on the chip page.
- `test/` is now only a pointer: the stale template smoke bench was removed and
  **this project's suites live in `verif/`** (engine, chip top, Rust UVM-like,
  formal), as mapped in `verif/README.md` and `docs/INDEX.md`.
- **Provenance.** This project began from the Tiny Tapeout Verilog template
  (Apache-2.0). The template's 67 commits were removed when the repository
  history was re-rooted on 2026-12-13, so the commit authors no longer include
  the template maintainers; the licence, the SPDX headers and the file layout
  it provided are unchanged. Hashes cited in the week records are mapped in
  `docs/HISTORY.md`.
- Upstream: [tinytapeout.com](https://tinytapeout.com),
  [FAQ](https://tinytapeout.com/faq/),
  [local hardening guide](https://www.tinytapeout.com/guides/local-hardening/).
