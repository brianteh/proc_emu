# Protocol Emulator — Tiny Tapeout / Jane Street competition entry

![gds](https://github.com/brianteh/proc_emu/actions/workflows/gds.yaml/badge.svg)
![docs](https://github.com/brianteh/proc_emu/actions/workflows/docs.yaml/badge.svg)
![test](https://github.com/brianteh/proc_emu/actions/workflows/test.yaml/badge.svg)
![fpga](https://github.com/brianteh/proc_emu/actions/workflows/fpga.yaml/badge.svg)

Open-source, general-purpose **protocol emulator ASIC** for the Tiny Tapeout
IHP CMOS5L shuttle: isolated microcoded engines plus shared protocol-assist
primitives (line codecs, bit-stuffer, DPLL edge-rebase, multi-poly CRC), so
UART, SPI, I²C, JTAG, SWD, PS/2, CAN, low-speed USB-style traffic — and
protocols that didn't exist at tape-out — are firmware, not silicon.

**Current configuration (signed off 2026-12-16, `sram_g38`):** three engine
slices, each with its own 64×32 IHP two-port SRAM program store
(`RM_IHPSG13_2P_64x32_c2`), 8-byte engine/host FIFOs, host SPI register bus
and 4×4 byte bridge. Edge capture reuses engine 2's SRAM. Final routed
placed logic + macro area is **705,284 µm² = 58.38 %** of the 1,208,170 µm²
core (synthesis-stage estimate before ECO/buffers was 604,531 µm² ≈ 50 %);
setup WNS **+2.7034 ns** (slow) and hold WNS **+0.0378 ns** (fast), 0 setup,
hold, max-slew or max-cap violations; TritonRoute DRC, KLayout DRC/XOR,
Netgen LVS and antenna checks are all clear. Evidence:
`docs/SRAM_VARIANT.md` and `docs/DRT_CONVERGENCE.md` §18.27–18.28.

Scope note: USB low-speed is a **single-line packet reflex** today (NRZI,
stuffing, CRC, both directions). A real D+/D− pair needs one small RTL
increment, proposed in `docs/USB_LS_PAIR_MODE.md` (updated for the current
`CODEC_CFG` map; not implemented).

## Start here

**[`docs/INDEX.md`](docs/INDEX.md) is the documentation map** — the single
source of truth for which document is current, which is a dated record, and
which configuration each number describes. For verification, the map is
**[`verif/README.md`](verif/README.md)**.

Short path:

1. `docs/SETUP.md` — toolchain overview; Windows and Linux guides are
   `docs/SETUP_WINDOWS.md` / `docs/SETUP_LINUX.md`.
2. `docs/ISA.md` — the 32-bit microcode a protocol is written in (frozen v0).
3. `docs/DATA_PATH.md` — how a byte moves: two FIFOs, the shifter, the crossbar.
4. `verif/README.md` + `docs/VERIFICATION.md` — how everything is tested and
   what is not proven.
5. `docs/CAPABILITY_TRANSLATOR.md` + `docs/DIFFERENTIATION.md` — emulator and
   translator, and the claims this entry defends.
6. `docs/SRAM_VARIANT.md` — the current three-engine SRAM configuration and
   its final `sram_g38` signoff. `docs/LIMITATIONS.md` is the dated envelope
   of the earlier **two-engine flop** record (`712,741 µm² = 58.99 %`,
   WNS +1.2463 ns, `docs/W4_PROGRESS.md`), not the current tree.

## What is implemented (current tree)

| Feature | Status |
|---|---|
| Three isolated microcoded engines, each with its own 64×32 two-port SRAM program store | Implemented in `src/`; signed off in `sram_g38` |
| UART TX/RX 8N1, SPI master/slave **modes 0, 1, 2, 3**, I²C master open-drain write/read with clock stretch | Implemented as `.asm` programs; tested in cocotb and the rustdv UVM-analog testbench |
| 4×4 on-chip byte bridge (3 engines + host) | Implemented; tested for **UART↔SPI modes 0–3**, **SPI slave modes 0–3→UART**, **UART↔I²C**, **SPI modes 0–3↔I²C**; **matched vs unmatched sustained data-rate** cases included |
| Host SPI loader/register file, 8-byte host FIFOs, CPU byte port | Implemented and tested |
| Edge capture in engine 2's 64×32 SRAM | Implemented (arm/dump/full/overrun/start guard; UART decode from the capture log) |
| CRC-32/reflected, programmable stuff threshold, MATCH, LOAD_CNT/DEC_JNZ/FLAG_SYNC | Implemented, verified by co-sim + mutants, covered by formal/CRC checks |
| rustdv UVM-analog testbench (`verif/rustdv_tb/`) | Implemented with rustdv 0.3.0 as an Icarus VPI testbench: **4 test components** (HostRegisterTest, SpiModesTest, UartI2cTest, BridgeTest) with **85 scoreboarded transactions** |
| Marlin stress layer (`verif/marlin_stress/`) | Implemented with Marlin 0.21.1 direct-Verilator `cargo test`: **5 tests** (host-ID smoke + host-register, SPI-mode-matrix, UART→SPI and SPI→UART bridge stress; 4,932 randomized cases) |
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
bash tools/verify/run_rustdv.sh              # rustdv 0.3 UVM-analog testbench (Icarus VPI)
bash tools/verify/run_marlin_stress.sh       # Marlin 0.21.1 direct-Verilator stress (cargo test --release)
bash tools/verify/run_formal.sh              # SymbiYosys sby proofs
bash tools/verify/run_mutants.sh             # planted RTL defects -> suites must go red
```

Recorded verification (2026-12-16; lint re-confirmed 2026-12-17; the rustdv
and Marlin layers were added as recorded in `verif/README.md`):

- Engine cocotb suite: **44/44** on Icarus and **44/44** on Verilator (cycle-exact
  against `tools/golden.py` plus wire-level peers; includes SPI modes 0–3).
- Chip-top cocotb suite: **49/49** on Icarus and **49/49** on Verilator
  (includes `test_protocol_bridge.py`: 17 bridge-mode tests, and the sustained
  rate tests: matched S5 45 produced / 44 delivered vs unmatched 102 produced /
  22 delivered, delivered words intact).
- rustdv UVM-analog testbench (`verif/rustdv_tb/`, rustdv 0.3.0 on Icarus VPI):
  **4/4 test components** pass with **85 scoreboarded transactions**
  (`HostRegisterTest`, `SpiModesTest`, `UartI2cTest`, `BridgeTest`; log ends
  `REGRESSION: PASS`).
- Marlin stress layer (`verif/marlin_stress/`, Marlin 0.21.1 direct Verilator):
  **5/5 tests** pass (`HOST_STRESS cases=4864 checks=4864`,
  `SPI_MODE_STRESS cases=32 bytes_each_dir=256`,
  `UART_TO_SPI_BRIDGE_STRESS cases=20`, `SPI_TO_UART_BRIDGE_STRESS cases=16`,
  `MARLIN_SMOKE_OK`).
- SymbiYosys: **4/4** harnesses pass (`capture`, `fifo`, `config_crc`, `bridge`).
- Verilator lint: no errors and no `WIDTH*` / `LATCH` / `MULTIDRIVEN` /
  `UNOPTFLAT` / `CASEINCOMPLETE` warnings (remaining notices are the
  pre-existing 22 BLKSEQ, 21 UNUSEDSIGNAL, 1 UNUSEDPARAM style items).
- Mutation suites: **26/26** planted defects killed across 6 scripts.
- Formal verification drove two RTL corrections in `src/pe_engine.v`:
  simultaneous capture-arm + engine-start is refused, and FIFO clear
  (`ENG_CTRL[2]`) atomically overrides same-cycle pushes/pops at the single
  FIFO update site (preventing pointer/count divergence, the F65 error class).

The former self-written `verif/uvm_rs/` layer was replaced by the
`verif/rustdv_tb/` rustdv testbench (rustdv 0.3.0 is the external UVM-analog
framework; Marlin is the fast typed Verilator frontend used for the stress
layer). Historical references to `uvm_rs` in dated records are snapshots.

Two sets of numbers appear in the docs; always quote the configuration:

| Configuration | Engines | Program store | Area (placed logic + macro) | Utilisation | Setup WNS | Status |
|---|---|---|---|---|---|---|
| **`sram_g38` (current, signed off 2026-12-16)** | 3 | 64×32 SRAM macros | **705,284 µm²** (synthesis estimate 604,531 µm²) | **58.38 %** (estimate ≈50 %) | **+2.7034 ns** slow (hold +0.0378 ns fast) | all signoff checks clear |
| Week-4 record (`wokwi`, 2026-12-12) | 2 | 64×32 flops | 712,741 µm² | 58.99 % | +1.2463 ns | earlier configuration record (`docs/W4_PROGRESS.md`) |
| 4-engine SRAM study | 4 | SRAM | ~750–800 kµm² (estimate) | 62–66 % (estimate) | not built | `docs/SRAM_VARIANT.md` §"Could a fourth engine fit?" |

`docs/INDEX.md` §"Which configuration are you reading about?" says which
documents describe which. Historical counts in the week records are snapshots
at their dates; the current counts are the ones printed by the commands above.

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
  **this project's suites live in `verif/`** (engine, chip top, rustdv,
  Marlin stress, formal), as mapped in `verif/README.md` and `docs/INDEX.md`.
- **Provenance.** This project began from the Tiny Tapeout Verilog template
  (Apache-2.0). The template's 67 commits were removed when the repository
  history was re-rooted on 2026-12-13, so the commit authors no longer include
  the template maintainers; the licence, the SPDX headers and the file layout
  it provided are unchanged. Hashes cited in the week records are mapped in
  `docs/HISTORY.md`.
- Upstream: [tinytapeout.com](https://tinytapeout.com),
  [FAQ](https://tinytapeout.com/faq/),
  [local hardening guide](https://www.tinytapeout.com/guides/local-hardening/).
