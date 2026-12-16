# Verification map — start here

This directory contains the complete verification stack for the protocol
emulator.  Each layer has one job; the shared rule is **two independent
implementations must agree, and a wire-level peer trusts neither**.

## Layers

| Layer | Location | What it proves | How to run |
|---|---|---|---|
| L0 engine cocotb | `verif/engine/` (`tb_engine.v`, `harness.py`) | One `pe_engine` implements the ISA cycle-for-cycle vs `tools/golden.py` (17 signals compared every cycle) and against spec-level wire peers | `make -C verif/engine SIM=icarus` (or `SIM=verilator`) |
| L1 protocol suites | `verif/engine/test_*.py` | UART TX/RX, SPI master mode 0 + paced, I²C write/read + stretch, **SPI master/slave modes 0..3**, USB-LS reflex, CRC-32, stuff threshold, made-up S5/A82, misc opcodes | same as L0 |
| L2 chip-top cocotb | `verif/top/` (`tb_top.v`, `harness_top.py`) | Host SPI register bus, loader, 3 engines, host FIFOs, 4×4 bridge, CPU port, match, edge capture, **UART/I²C/SPI-mode 0..3 bridging**, **matched vs unmatched rate bridge tests** | `make -C verif/top SIM=icarus` (or `SIM=verilator`) |
| L3 Rust UVM-like layer | `verif/uvm_rs/` | Same protocol + bridge coverage driven from Rust through a Verilator C++ FFI, with UVM-style transactions, sequencer, driver/monitor/agent, scoreboard, coverage and Env | `bash tools/verify/run_rust_uvm.sh` |
| L3b Marlin stress layer | `verif/marlin_stress/` | High-volume randomized cases (host registers, SPI modes 0–3 × seeds, UART↔SPI bridge stress) via Marlin 0.21.1 direct Verilator `cargo test`; readback is 2.65 s for 5 tests / 4932 cases once built | `bash tools/verify/run_marlin_stress.sh` |
| L4 formal proofs | `verif/formal/` | SymbiYosys (smtbmc/z3) k-induction proofs of capture ring/FIFO/config-CRC invariants and bridge destination exclusivity / pin-conflict detection | `bash tools/verify/run_formal.sh` |
| L5 static/mutation/outside | `tools/verify/run_lint.sh`, `tools/verify/run_mutants.sh`, `docs/EXTERNAL_CROSSCHECK.md` | Verilator lint gate (no WIDTH/LATCH/MULTIDRIVEN/UNOPTFLAT/CASEINCOMPLETE), planted RTL defects must turn suites red, external decoders / GL / hardware cross-checks | see scripts |

All-in-one entry point:

```bash
bash tools/verify/run_all.sh                 # full verification
bash tools/verify/run_all.sh --no-mutants --no-synth
```

(Scripts run in the WSL/Linux working copy `~/asic/protoemu`; on Windows run
`bash sync_wsl.sh` first or invoke the scripts inside WSL.)

## Engine suites (`verif/engine/Makefile`)

| Module | Focus |
|---|---|
| `test_engine.py` | UART TX/RX, SPI mode 0 master + paced flow control, I²C master write/read with clock stretch |
| `test_spi_modes.py` | SPI master and slave modes 0–3 (CPOL/CPHA peer model + external-master waveforms) |
| `test_crc32.py` | CRC-32 reflected, append, chained append, SHIFT_IO RX-only feed, wrong residue |
| `test_stuff_thr.py` | programmable USB/CAN stuff threshold TX/RX |
| `test_usb.py` | USB low-speed NRZI/stuffer/CRC packet reflex (single-line; real D+/D− pair is proposed only) |
| `test_madeup.py` | made-up synchronous/asynchronous protocols and flow control |
| `test_misc.py` | LOAD_CNT / DEC_JNZ / FLAG_SYNC probes |

## Chip-top suites (`verif/top/Makefile`)

| Module | Focus |
|---|---|
| `test_top.py` | ID/regs, CRC_HI config, host FIFO wrap, UART TX/RX, zero-host SPI↔UART bridge |
| `test_translate.py` | made-up protocol translation, flow-control variants, bidirectional SPI↔UART, abort recovery, **S5 rate matched vs unmatched sustained tests** |
| `test_protocol_bridge.py` | UART/SPI modes 0–3/I²C bridge matrix and testbench continuation helpers |
| `test_cpu_port.py` | CPU byte port, README/READY handshake, 3-engine async CPU link |
| `test_match.py` | MATCH masked compare |
| `test_capture.py` | edge capture in engine 2 SRAM (arm, dump, full/overrun, passive, start guard, UART decode from capture) |

## Results at the latest verification pass

- cocotb engine: **44/44** on Icarus and **44/44** on Verilator.
- cocotb chip-top: **49/49** on Icarus and **49/49** on Verilator.
- Rust UVM-like `cargo test`: **34/34** (3 unit + 4 UART/I²C/host + 8 SPI
  modes + 17 bridge + 2 rate tests).
- Rust Marlin stress layer (`cargo test --release`): **5/5** tests pass in
  2.65 s after build; `HOST_STRESS cases=4864 checks=4864 elapsed_ms=1743.0`,
  `SPI_MODE_STRESS cases=32 bytes_each_dir=256 elapsed_ms=365.4`,
  `UART_TO_SPI_BRIDGE_STRESS cases=20 elapsed_ms=206.6`,
  `SPI_TO_UART_BRIDGE_STRESS cases=16 elapsed_ms=167.3`,
  `MARLIN_SMOKE_OK`.
- SymbiYosys formal: **4/4** harnesses pass by k-induction
  (`capture`, `fifo`, `config_crc`, `bridge`).

### Rust framework note (Marlin vs rustdv)

`verif/uvm_rs/` remains the self-written, zero-dependency UVM-like layer for
the full protocol/bridge matrix.  A tooling review compared it with two
external Rust frameworks: **Marlin 0.21.1** is a fast typed Verilator frontend
but not a UVM methodology library; **rustdv 0.3.0** is the closer UVM analog
(component tree/phases/objections/config DB/factory/TLM/sequences/coverage,
Icarus + Verilator VPI).  Marlin has been adopted for the stress layer now;
rustdv is the recommended successor for the UVM-methodology layer once its
Verilator VPI host scripts are vendored and the BFMs/testbench are ported (it
is a cdylib loaded by the simulator rather than a plain `cargo test` library).
- Verilator lint: no errors and no width/latch/multi-driver/loop/incomplete-case
  warnings (`tools/verify/run_lint.sh`).

The README and `docs/INDEX.md` hold the current interpretation; `docs/VERIFICATION.md`
holds the longer verification rationale and history.
