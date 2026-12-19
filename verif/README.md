# Verification map — start here

This directory contains the complete verification stack for the protocol
emulator.  Each layer has one job; the shared rule is **two independent
implementations must agree, and a wire-level peer trusts neither**.

## Layers

| Layer | Location | What it proves | How to run |
|---|---|---|---|
| L0 engine cocotb | `verif/engine/` (`tb_engine.v`, `harness.py`) | One `pe_engine` implements the ISA cycle-for-cycle vs `tools/golden.py` (17 signals compared every cycle) and against spec-level wire peers | `make -C verif/engine SIM=icarus` (or `SIM=verilator`) |
| L1 protocol suites | `verif/engine/test_*.py` | UART TX/RX, SPI master mode 0 + paced, I²C write/read + stretch, **SPI master/slave modes 0..3**, USB-LS reflex, CRC-32, stuff threshold, made-up S5/A82, misc opcodes | same as L0 |
| L2 chip-top cocotb | `verif/top/` (`tb_top.v`, `harness_top.py`) | Host SPI register bus, loader, 3 engines, host FIFOs, 4×4 bridge, **“CPU port” bridge byte path**, match, edge capture, **UART/I²C/SPI-mode 0..3 bridging**, **matched vs unmatched rate bridge tests** | `make -C verif/top SIM=icarus` (or `SIM=verilator`) |
| L3 rustdv UVM-analog testbench | `verif/rustdv_tb/` | Replaces the retired self-written Rust layer: rustdv 0.3 components/phases/objections, ConfigDb, factory, TLM analysis ports, sequencer/sequences, scoreboard and coverage; loaded by Icarus VPI, with 4 tests / 85 scoreboarded transactions | `bash tools/verify/run_rustdv.sh` |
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

> **Terminology:** “CPU port” is only a descriptive name for one way to pass
> data through the bridge: an engine running `cpu_port.asm` as a mode-0 SPI
> slave on its pins, with bridge routes carrying bytes between its FIFOs and
> other engines or host FIFOs. It is not a dedicated CPU hardware port or
> peripheral; see `docs/CPU_PORT.md`.

| Module | Focus |
|---|---|
| `test_top.py` | ID/regs, CRC_HI config, host FIFO wrap, UART TX/RX, zero-host SPI↔UART bridge |
| `test_translate.py` | made-up protocol translation, flow-control variants, bidirectional SPI↔UART, abort recovery, **S5 rate matched vs unmatched sustained tests** |
| `test_protocol_bridge.py` | UART/SPI modes 0–3/I²C bridge matrix and testbench continuation helpers |
| `test_cpu_port.py` | “CPU port” bridge byte path (name only, not a hardware CPU port): mode-0 SPI slave program + bridge routes, READY handshake, 3-engine async arrangement |
| `test_match.py` | MATCH masked compare; exact/masked and any ISR/OSR byte lane (`IMM[2:1]`) |
| `test_capture.py` | edge capture in engine 2's 256×32 SRAM (arm, dump, 256-record full/overrun, passive, start guard, UART decode from capture) + host inference from real captures |

## Results at the latest verification pass

- cocotb engine: **48/48** on Icarus and **48/48** on Verilator.
- cocotb chip-top: **59/59** on Icarus and **59/59** on Verilator.
- rustdv UVM-analog testbench (`verif/rustdv_tb/`): **4/4 tests PASS**
  (`REGRESSION: PASS`) covering **85 scoreboarded transactions**:
  `HostRegisterTest` (64 random register checks), `SpiModesTest` (master+slave
  modes 0–3), `UartI2cTest` (UART TX/RX + I²C stretch), `BridgeTest`
  (UART↔SPI modes 0–3 + matched/unmatched S5 rates), with required coverage
  bins checked by each component.
- Rust Marlin stress layer (`cargo test --release`): **5/5** tests pass in
  2.65 s after build; `HOST_STRESS cases=4864 checks=4864 elapsed_ms=1743.0`,
  `SPI_MODE_STRESS cases=32 bytes_each_dir=256 elapsed_ms=365.4`,
  `UART_TO_SPI_BRIDGE_STRESS cases=20 elapsed_ms=206.6`,
  `SPI_TO_UART_BRIDGE_STRESS cases=16 elapsed_ms=167.3`,
  `MARLIN_SMOKE_OK`.
- SymbiYosys formal: **4/4** harnesses pass by k-induction
  (`capture`, `fifo`, `config_crc`, `bridge`).
- Verilator lint: no errors and no width/latch/multi-driver/loop/incomplete-case
  warnings (`tools/verify/run_lint.sh`).

### Rust framework note (Marlin + rustdv; pe_uvm retired)

The self-written `pe_uvm` crate has been **retired**. The Rust verification
layers are now external frameworks:

- **rustdv 0.3.0** (`verif/rustdv_tb/`) — the UVM-methodology layer. It runs
  on rustdv's reference Icarus VPI backend; a testbench is a cdylib loaded by
  the simulator. It has the component tree, phases, objections, ConfigDb,
  factory, TLM analysis ports, sequencer/sequences, scoreboard and coverage.
- **Marlin 0.21.1** (`verif/marlin_stress/`) — the fast typed Verilator stress
  frontend for thousands of short cases (`cargo test --release`); Marlin is
  not a UVM methodology library.

The README and `docs/INDEX.md` hold the current interpretation; `docs/VERIFICATION.md`
holds the longer verification rationale and history.
