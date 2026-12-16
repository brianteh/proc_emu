# Verification architecture

> 2026-12-16. How this design is tested, what each layer actually proves, and
> what none of them prove. The rule the whole stack rests on: **two independent
> implementations must agree, and a wire-level peer trusts neither.** Commands
> and installation: `docs/SETUP.md`; quick map and current counts:
> `verif/README.md`; a single test's behaviour: `docs/MANUAL_TESTING.md`.

## 1. The idea

An emulator has no oracle unless you build one. A program that produces *some*
waveform "looks right" only to the person who wrote it, so every claim here is
checked several independent ways:

1. **Differential co-simulation** — an independent Python model of the same ISA
   (`tools/golden.py`) runs cycle for cycle beside the RTL, and any divergence
   in any observable state aborts the test.
2. **A wire peer that trusts neither** — the test decodes the pin with a third
   implementation (a UART/NRZI/SPI/I²C peer written from the bus spec), so two
   models agreeing cannot hide a shared mistake in the frame itself.
3. **Cross-simulator** — the same cocotb tests run on Icarus and Verilator;
   both must agree, which catches simulator-specific behaviour.
4. **A second verification language/structure (Rust)** — the UVM-like layer in
   `verif/uvm_rs/` drives the real Verilated `pe_top` through a C++ FFI with
   transactions, sequencer, driver/monitor/agent, ordered scoreboard, coverage
   and environment, independently of the Python harnesses.
5. **Formal proofs** — SymbiYosys (`sby` + `smtbmc` + z3 k-induction) proves
   invariants that finite simulation cannot exhaust: capture ring bounds,
   FIFO pointer/count consistency, config/CRC clamps, and bridge destination
   exclusivity / pin conflicts (`verif/formal/`).
6. **Outside implementations** — `sigrok` decoders and third-party cocotb VIP
   (`docs/EXTERNAL_CROSSCHECK.md`) check the *standard*, not our model.
7. **Static checks and mutation** — Verilator lint gates width/latch/loop/
   multi-driver classes; planted RTL defects must turn a suite red, otherwise
   the suite is the bug.

## 2. The layers

```text
        programs/*.asm  ──tools/asm.py──►  build/*.bin + .cfg.json
                                              │
   ┌──────────────────────────────────────────┴────────────────────────────┐
   │ L0  verif/engine   one pe_engine + pe_sync                            │
   │     tb_engine.v ↔ harness.py (WireWorld, CoSim) ↔ tools/golden.py    │
   │     17 observables compared every cycle, Icarus + Verilator            │
   ├────────────────────────────────────────────────────────────────────────┤
   │ L1  wire peers: UART 8N1, SPI mode 0..3 CPOL/CPHA peer, I2C target     │
   │     with ACK/stretch, NRZI+destuff+CRC, S5/A82/E5 peers               │
   ├────────────────────────────────────────────────────────────────────────┤
   │ L2  verif/top  tt_um_protoemu = host SPI + register file + loader +    │
   │     3 engines + bridge + pin resolver (harness_top.py host BFM)        │
   │     includes SPI modes 0..3, bridge matrix, rate matched/unmatched     │
   ├────────────────────────────────────────────────────────────────────────┤
   │ L3  verif/uvm_rs  Rust UVM-like layer over Verilator C++ FFI of pe_top │
   │     transactions/sequencer/driver/monitor/agent/scoreboard/coverage    │
   ├────────────────────────────────────────────────────────────────────────┤
   │ L4  verif/formal  SymbiYosys k-induction proofs (capture/fifo/config/  │
   │     bridge) + Verilator lint gate + mutation suites                    │
   ├────────────────────────────────────────────────────────────────────────┤
   │ L5  external: tools/fst_to_vcd.py → sigrok/cocotbext; harden → GL/SDF  │
   └────────────────────────────────────────────────────────────────────────┘
```

| Layer | Runs on | Proves | Cannot prove |
|---|---|---|---|
| L0 engine | cocotb + Icarus/Verilator | RTL implements the ISA **exactly**, cycle for cycle, including FIFOs, CRC, sticky flags | that the ISA is the right protocol |
| L1 wire peers | test-side Python | the wire carries a valid frame for that protocol (including SPI modes 0..3) | timing margins, electrical levels |
| L2 chip top | cocotb + Icarus/Verilator | host bus, loader, routes, bridge, mode matrix, CPU port, capture work **together** | anything about a real peer or arbitrary input streams |
| L3 Rust UVM-like + Marlin stress | Rust → Verilator FFI (pe_uvm) and Marlin 0.21.1 direct Verilator (marlin_stress) | same protocols/bridge through an independent testbench architecture and C++ BFM; high-volume randomized host/SPI-mode/bridge stress cases fast enough for thousands of checks | formal correctness over all states |
| L4 formal/lint/mutants | SymbiYosys/Yosys/Verilator | inductive invariants over all cycles; structural lint classes; tests are non-vacuous | software stack, protocol conformance |
| L5 external/harden | sigrok/cocotbext + LibreLane/KLayout/GL | standard framing; hardened netlist behaves like RTL under cell delays | manufactured silicon |

## 3. L0 — the golden model and engine harness

`tools/golden.py` is a from-scratch Python implementation of `docs/ISA.md`:
the same state machine (`FETCH`, `FETCH2`, `EXEC`, `WAIT_DLY`, `WAIT_COND`,
`SHIFT`, `POP_WAIT`, `HALTED`, `WAIT_FLAG`, `STRETCH`), the same FIFOs, codec,
stuffer, DPLL and CRC. It knows nothing about Verilog.

`verif/engine/harness.py` drives both sides one clock at a time:

- `WireWorld` models the pin side: who drives which vpin, open-drain, pull-ups,
  contention.
- `CoSim.step()` advances RTL and model, then `compare()` checks **17
  observables every cycle**: drive slots (level + enable), `running`,
  `tx_count`, `rx_count`, sticky flags, `irq`, `pc`, `state`, `isr`, `osr`,
  `crc`. The first mismatch names the cycle and signal.
- Every suite also runs a spec-written wire peer or waveform decoder that
  trusts neither implementation.

Cross-simulator: every suite runs with `SIM=icarus` and `SIM=verilator`.
Do not treat a green Icarus run as done; the two disagree on simulator details
(the bridge freeze, F64, was one such case).

Engine modules (`verif/engine/Makefile`):

| Module | Focus |
|---|---|
| `test_engine.py` | UART TX/RX, SPI mode-0 master + paced flow control, I²C write/read with stretch |
| `test_spi_modes.py` | **SPI master modes 0–3** against a CPOL/CPHA peer; **SPI slave modes 0–3** against external-master waveforms; cycle-exact co-sim throughout |
| `test_crc32.py` | reflected CRC-32, append, chained append, SHIFT_IO RX-only feed, wrong residue |
| `test_stuff_thr.py` | programmable USB/CAN stuff threshold TX/RX |
| `test_usb.py` | USB low-speed NRZI/stuffer/CRC packet reflex (single line; D+/D− pair proposed only) |
| `test_madeup.py` | made-up synchronous/asynchronous protocols and flow control |
| `test_misc.py` | LOAD_CNT / DEC_JNZ / FLAG_SYNC probes |

## 4. L1 — wire peers that trust neither side

Each protocol test also decodes the wire independently:

- `test_engine.py` — UART frame decoder, SPI mode-0 responder, I²C
  START/ACK/STOP target with clock stretch.
- `test_spi_modes.py` — `SpiModePeer` parameterised by CPOL/CPHA (capture edge
  leading for CPHA=0, trailing for CPHA=1) and external master waveforms with
  four half-period phases holding MOSI stable at both edges.
- `test_usb.py` — DPLL NRZI decode, destuffer, and `binascii.crc_hqx` oracle.
- `test_madeup.py` — behavioural peers for invented protocols written from the
  protocol description, not from the RTL.

If RTL and `golden.py` share a mistake, these fail.

## 5. L2 — the chip top

`verif/top` runs `tt_um_protoemu`, not a slice: host SPI slave, register file,
program loader, three engines, 4×4 bridge and pin resolver. `harness_top.py`
bit-bangs the host SPI at pin level (`spi_xfer`), with an optional `ext_in_fn`
hook so external wire peers stay live even during host loader transactions
that overlap an engine start.

| Module | Focus |
|---|---|
| `test_top.py` | host SPI transactions, ID/registers, CRC_HI config, loader, host TX/RX FIFOs, F65 FIFO wrap, UART, zero-host SPI↔UART bridge |
| `test_translate.py` | made-up protocol translation, flow-control variants, bidirectional SPI↔UART, abort recovery, **sustained S5→S5 rate matched (45 produced / 44 delivered) vs unmatched (102 produced / 22 delivered, delivered words intact)** |
| `test_protocol_bridge.py` | **17 bridge tests**: SPI master modes 0–3 RX→UART TX; UART RX→SPI master modes 0–3 TX; external SPI master→SPI slave modes 0–3→UART TX; UART↔I²C bidirectional with stretch; SPI slave modes 0–3↔I²C↔SPI master modes 0–3 |
| `test_capture.py` | edge capture in engine 2's 64×32 store: edge records/timestamps, full+overrun, passive running engine, start guard, UART byte decoded from the log alone |
| `test_cpu_port.py` | CPU byte port, READY handshake, 3-engine async link |
| `test_match.py` | MATCH masked compare (replaces retired LINE_SPEC) |

The bridge is **buffer-then-drop** (F51/F53): when a destination TX FIFO is
full the bridge stops, source RX fills, and surplus bytes set `sticky_rxovr` and
are lost. The rate tests pin both sides of that contract — matched service
capacity delivers every complete produced frame; sustained mismatch drops
surplus frames while delivered words remain intact (no corruption within
accepted frames). The flow-control alternatives are documented in
`docs/FLOW_CONTROL_STAGES.md`; their status is historical for the recorded ASIC
configuration and the top suite now exercises the do-nothing rate case too.

## 6. L3 — Rust UVM-like layer

`verif/uvm_rs/` is a Rust crate (`pe_uvm`) that builds the real `pe_top` with
Verilator at build time, links a small C ABI wrapper (`src/cpp/pe_sim.cpp`),
and drives it from Rust BFMs. It is UVM-like in structure, not a Python
wrapper:

- `Transaction` vocabulary (HostReg, SpiMosi/SpiMiso, Uart, I2cRead/Write,
  BridgeByte, HostRx, Capture) with labels and order-preserving assertions.
- `Sequencer<T>` queue, `Driver<W>` / `Monitor<W>` traits, `Agent<W,D,M>`
  bundling driver + monitor + sequencer, ordered `Scoreboard<T>`, named-goal
  `Coverage`, and `Env` (scoreboard + coverage + summary line).
- BFM library: host SPI register-bus driver (`HostSpiDriver` / `HostSpiOp`),
  program loader with on-demand assembler invocation, `SpiPeer` modes 0–3
  with `SpiPeerWire`, `I2cTarget` open-drain ACK/stretch with `I2cTargetWire`,
  `WaveWire` for UART RX / external SPI master masks, UART decoder and
  `UartTxMonitor`.
- Tests (`tests/`): host/register agent, UART TX/RX, I²C master stretch,
  SPI master/slave modes 0–3, all 17 bridge cases, and both sustained rate
  cases (`rates.rs`). **34 tests total**; each prints an Env evidence line.

The layer catches the same protocol-level errors through a different harness
implementation and build path, and makes the bridge/engine coverage available
to Rust-based flows.

### Marlin stress layer and rustdv tooling review

`verif/marlin_stress/` adds a **Marlin 0.21.1** layer that invokes Verilator
directly from `cargo test` (no Python/cocotb cycle loop, cached typed `PeTop`
model). Its release run finishes 5 tests in 2.65 s after build, covering 4864
random host-register checks, 32 SPI-mode stress cases (256 bytes each direction
across modes 0–3) and 36 randomized UART↔SPI bridge cases. Marlin is a fast
typed simulation frontend, not a UVM methodology library; **rustdv 0.3** is
the closer UVM analog (component tree, phases/objections, config DB, factory,
TLM channels, sequences, coverage, Icarus/Verilator VPI) and is the recommended
successor to the self-written `pe_uvm` layer once its Verilator VPI host
scripts are vendored and the testbench is ported. The current `pe_uvm` layer
remains in place as the zero-dependency protocol/bridge coverage suite until
that migration lands.

## 7. L4 — Formal verification (SymbiYosys)

`verif/formal/` contains four k-induction proofs (`mode prove`, `smtbmc z3`):

| Proof | DUT | Main invariants |
|---|---|---|
| `capture.sby` | `pe_engine #(CAPTURE=1)` | ring count `<=64`; `full ⇔ count==64`; overrun implies full; armed implies engine not running (including same-cycle arm+start); empty ring reads zero |
| `fifo.sby` | `pe_engine` (FIFO_DEPTH=8) | TX/RX count `<=8`; full flags equivalent; pointer distance equals count; full pointers wrap together (F65 error class excluded) |
| `config_crc.sby` | `pe_engine` | CRC width clamps `<=32` (0 maps to 1 on write); contiguous mask for widths 0..32; masked polynomial/base/feedback terms; `fb1 = fb0 ^ poly`; stuff threshold 1..15 |
| `bridge.sby` | `pe_top` + symbolic engine stub | pairwise destination exclusivity (two sources never pop to one destination in a cycle); pops only enabled/valid/non-empty and map to their route; engine destination push never with full FIFO or host write; host RX push room; two engines driving one output vpin (or any drive on input-only vpin) forces `pin_conflict_next` |

The engine proofs observe internal signals through `-DFORMAL`-only debug
outputs; synthesis/simulation interfaces are unchanged. The bridge proof uses
`formal_engine_stub.v` whose engine outputs are free symbolic values each
cycle, so all route/occupancy/drive combinations are covered.

**Formal-found RTL corrections (in `src/pe_engine.v`):**

1. `ENG_CTRL.start` is now also gated by `!(cap_arm && !running)`, preventing
   simultaneous capture-arm + start from leaving the engine armed and running.
2. `ENG_CTRL[2]` FIFO clear (`fifo_clear`) is applied at the single FIFO
   pointer/count update site and overrides same-cycle pushes/pops; previously
   earlier/later non-blocking assignments could make pointer and count
   disagree (F65 class).

Both fixes are covered by the full cocotb suite (44/44 engine, 49/49 top on
both simulators) and by the formal proofs, and did not change the normal RTL
interface.

## 8. L5 — Hardened artefact, outside implementations

`sigrok` decodes a converted dump (`tools/fst_to_vcd.py`; UART, SPI, I²C;
`usb_signalling` still needs a real D+/D− pair this build does not drive yet),
and `cocotbext-*` can replace hand-written peers (`docs/EXTERNAL_CROSSCHECK.md`).

Hardening/GL scripts remain at the repository root for the recorded flow:

| Script | What it does |
|---|---|
| `run_rtl_test.sh` | legacy top RTL runner (assembles every program, runs top suite) |
| `run_harden.sh` | RTL → GDS through LibreLane (`LIBRELANE_TAG=3.1.0.dev8`) inside Docker/podman; `HARDEN_RESUME=1` resumes from `HARDEN_FROM` |
| `run_gl_test.sh` | copies `runs/wokwi/final/nl/*.nl.v`, runs top suite against IHP cell models (`GATES=yes`); `run_pls_test.sh` adds SDF |
| `run_precheck.sh` | packages submission and runs the Tiny Tapeout KLayout precheck |

The gate-level run is where a simulation-only design usually dies: the pin
resolver and bridge are combinational and long, and zero-delay simulation hid
their real delay.

## 9. Static lint, mutation, negative controls

Verilator lint gate (`tools/verify/run_lint.sh`): `verilator --lint-only -Wall
-Wno-fatal -Wno-TIMESCALEMOD -Wno-DECLFILENAME -DPE_SRAM_BEHAV --top-module
tt_um_protoemu` over all six RTL files; fails on any error or `WIDTH*`,
`LATCH`, `MULTIDRIVEN`, `UNOPTFLAT`, `CASEINCOMPLETE`. Current result: no
errors and no forbidden classes; remaining notices are 22 BLKSEQ, 21
UNUSEDSIGNAL, 1 UNUSEDPARAM baseline style items.

Mutation scripts (`tools/verify/run_mutants.sh` runs all six) plant defects in
the synced RTL and require the targeted suite to go red:

| Suite | Planted defects (all must be killed) |
|---|---|
| `tools/w2_mutants.sh` | USB stuff threshold off-by-one; NRZI decode inverted; CRC feed inverted; destuffer threshold off-by-one |
| `tools/w3_mutants.sh` | packet chaining disabled; bridge route misdecode; MISO/IRQ swapped; HOST_RX_DATA dead |
| `tools/crc32_mutants.sh` | reflected CRC-32 / append / feed / residue defects (5 mutants) |
| `tools/stuff_thr_mutants.sh` | programmable stuff threshold defaults/override/routing (5 mutants) |
| `tools/misc_mutants.sh` | LOAD_CNT/DEC_JNZ/FLAG_SYNC probes |
| `tools/capture_mutants.sh` | capture write disabled, full stuck, read pointer stuck, timestamp frozen, start guard removed (5 mutants) |

Rules enforced by the scripts (F22): mutation is applied by **verified
exact-string replacement** (a missing pattern aborts), and "killed" is read
from `results.xml` `<failure>/<error>` children, not by grepping the log.
Negative controls: `tools/sysgen_selftest.py` proves the toolchain refuses
illegal routes/pin maps; corrupt-packet tests assert `sticky_crcerr`/halt.

## 10. What is proven, and what is not

| Claim | Evidence | Not covered |
|---|---|---|
| RTL matches the ISA | 17-signal co-sim, two simulators | intention behind the ISA |
| Protocol programs produce valid frames | wire peers + CRC oracle + UART/SPI/I²C BFMs in Python and Rust | electrical conformance |
| Host, loader, bridge, routes, CPU port, capture work together | top suite (49 tests) | a real host's bus timing |
| Translation A→B preserves bytes for UART/I²C/SPI modes 0..3 | 17 bridge tests in both Python and Rust | arbitrary new protocols beyond tested matrix |
| Rate matching/drop behaviour | sustained matched vs unmatched S5 bridge tests (Python + Rust) | exact scheduler proof for arbitrary FPGA/ASIC clocks |
| Structural invariants over all cycles | 4 SymbiYosys k-induction proofs | software stack, protocol conformance |
| RTL is structurally clean | Verilator lint gate + RTL audit checklist | synthesis/place-route equivalence |
| Tests are not vacuous | six mutation suites, refusals, corrupt inputs | mutants not thought of |
| Hardened netlist behaves | GL sim, optional SDF, STA | manufactured silicon |

Not claimed: commercial UVM/SystemVerilog UVM (the Rust layer is UVM-like, not
an IEEE 1800.2 implementation), formal proof of the full ISA or all protocol
programs, or electrical/timing conformance beyond the recorded harden.

## 11. Running it

```bash
# In WSL/Linux working copy (scripts source env.sh themselves)
bash tools/verify/run_all.sh                 # full verification entry point
bash tools/verify/run_lint.sh                # Verilator lint gate
bash tools/verify/run_cocotb.sh all both     # engine + top, Icarus + Verilator
bash tools/verify/run_rust_uvm.sh            # Rust UVM-like cargo test
bash tools/verify/run_formal.sh              # SymbiYosys 4 proofs
bash tools/verify/run_mutants.sh             # six mutation suites
bash run_harden.sh && bash run_gl_test.sh    # recorded harden/GL path (hours)
```

Logs are under `build/logs/` in the WSL working copy. Waveforms/external decode:
`bash tools/wave.sh uart_tx`, `python3 tools/fst_to_vcd.py ...`, then
`sigrok-cli`.

## 12. Adding a test

1. Add the program under `programs/*.asm`; assembly loops pick it up via glob.
   Update only the config/test that uses it.
2. Engine/testbench: use `load_and_start` + `CoSim` so every cycle is compared,
   plus a wire peer/decoder that trusts neither side.
3. Chip top: use `harness_top.bring_up`/`spi_xfer`/`load_engine`; if a peer must
   stay live during host loader cycles, supply `sim.ext_in_fn`/`on_step`.
4. Add the case to the Rust UVM-like layer if it is a protocol/bridge path
   (use `Platform<W>`, a `Wire` model, and `Env` scoreboard/coverage).
5. Run both cocotb simulators; if a datapath/config invariant was touched, add
   or extend a SymbiYosys assertion and run `run_formal.sh`.
6. If the change adds a datapath branch, add a mutant the new test must kill.
7. If visible on the wire, add the `sigrok` decode to
   `docs/EXTERNAL_CROSSCHECK.md`.

## 13. Rationale/elimination records to keep

The verification and design history intentionally retains the thought process
and rejected alternatives (not stale current-state docs):

- `docs/PRIMITIVES.md` — primitive review, `LINE_SPEC` → `MATCH` replacement,
  bit-reverse drop, COBS/SLIP and pulse-width rejection.
- `docs/RTL_AUDIT.md` — checklist verdicts and findings F65–F69.
- `docs/DRT_CONVERGENCE.md` — routing convergence experiments and eliminations.
- `docs/W1..W4_*`, `docs/HISTORY.md`, `docs/ARCH_REVIEW.md` — dated week
  records, commit map and architecture decisions.
- `docs/FLOW_CONTROL_STAGES.md`, `docs/SHARED_STORE_PROPOSAL.md`,
  `docs/USB_LS_PAIR_MODE.md` — options and proposals, clearly marked by status
  in `docs/INDEX.md`.
