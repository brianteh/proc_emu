# Documentation map — start here

This repository is a **microcoded protocol emulator** for Tiny Tapeout (IHP
CMOS5L, 8×4 tiles, 60 MHz target). There are no protocol state machines in the
RTL: an *engine* executes a 64-word program from its own memory, and a protocol
is that program plus a little configuration. Engine slices (three in this tree)
share 19 pins and a 4×4 byte bridge, with a host SPI port for loading and
observation.

This page is the map: what to read in what order, **which configuration each
document describes** (the numbers differ on purpose), and the conventions the
docs assume.

## Read this first (the first hour; skim 3 and 5)

**To run anything, start with `SETUP.md`** — it lists the toolchain, the WSL
layout `env.sh` expects, and what "working" looks like. The rest of this list
is reading.

| # | Document | Why |
|---|---|---|
| 1 | `LIMITATIONS.md` | What the chip actually is, and the honest list of what it is not |
| 2 | `ISA.md` | The 32-bit instruction a protocol is written in (frozen v0) |
| 3 | `DATA_PATH.md` | How a byte moves: two FIFOs, the shifter, the crossbar |
| 4 | `CAPABILITY_TRANSLATOR.md` | Why emulator + bridge also means translator, and how that is a test |
| 5 | `MANUAL_TESTING.md` | Run a suite, capture a waveform, look at the pins |
| 6 | `DIFFERENTIATION.md` | What is new here, and what is explicitly not claimed |

Then pick a path below.

## Which configuration are you reading about?

Three configurations exist in the documents, with different numbers. **Every
number is only meaningful with its configuration and date.** This is the single
biggest source of confusion for a new reader.

| Configuration | Engines | Program store | Area | Where it is described |
|---|---|---|---|---|
| **Harden of record** | 2 | 64×32 **flops** | 712,741 µm² = **58.99 %**, WNS +1.2463 ns | `W4_PROGRESS.md`, `W4_MILESTONES.md`, `LIMITATIONS.md` |
| **This working tree** (`src/`) | 3 | 64×32 **SRAM** macros (`RM_IHPSG13_2P_64x32`) | 604,531 µm² ≈ **50 %** (branch measurement) | `SRAM_VARIANT.md`, `src/config.json` |
| 4 engines, SRAM | 4 | SRAM | ≈ 750-800 kµm² = 62-66 % (**estimate, not built**) | `SRAM_VARIANT.md` §"Could a fourth engine fit" |

So: `LIMITATIONS.md` says "two engines, no third engine" *because it describes
the record*. The tree instantiates `u_e2`. Both statements are true of their
own configuration. When you quote a result, say which one.

Test-suite totals also move (`25/25`, `15/15`, `17/17` in dated records) —
the suites grew between records. The current tree's counts (engine **44/44**,
chip-top **49/49** on both Icarus and Verilator, Rust UVM-like **34/34**,
SymbiYosys **4/4**) are printed by the commands in `verif/README.md` and are
the authoritative current figures; numbers inside week records and dated
audits are snapshots of their own configurations.

## Reading paths

**Writing a protocol program**
`ISA.md` → `ASSISTIVE_PRIMITIVES.md` → `programs/*.asm` (start with
`uart_tx.asm`, then `spi_slave_io.asm`) → `MADEUP_PROTOCOLS.md` →
`TRANSLATION_TOPOLOGY.md` → `CPU_PORT.md` (a program that is also a host byte
path).

**Verifying something**
`verif/README.md` (map of all layers and commands) →
`docs/VERIFICATION.md` (the layers and what each one proves) →
`verif/engine/Makefile` and `verif/top/Makefile` (cocotb suites) →
`verif/uvm_rs/README.md` (Rust UVM-like layer) →
`verif/formal/README.md` (SymbiYosys proofs) →
`DATA_PATH.md` → `MADEUP_PROTOCOLS.md` → `EXTERNAL_CROSSCHECK.md` →
`MANUAL_TESTING.md` (waveforms).

**Reviewing verification at a glance**
`verif/README.md` / `docs/VERIFICATION.md` → run
`bash tools/verify/run_all.sh` (logs under `build/logs/` in the WSL copy).
The canonical verification entry points are grouped in `tools/verify/`; the
legacy `tools/w1_build.sh`, `tools/verify_w1w2.sh`, `tools/w3_build.sh` and
`run_rtl_test.sh` names are kept for old records.

**Setting up a machine**
`SETUP.md` (choose the platform) → `SETUP_WINDOWS.md` or `SETUP_LINUX.md` →
`env.sh` → `tools/verify_w1w2.sh`.

**Changing the RTL or the flow**
`W1_SYNTH.md` (why flops vs SRAM, engine count) → `W4_PROGRESS.md` (the harden
of record, GL, precheck) → `SRAM_VARIANT.md` (the three-engine branch and its
routing pressure) → `src/config.json` → `harden_artifacts/`.

**Reviewing the entry / judging**
`DIFFERENTIATION.md` → `CAPABILITY_TRANSLATOR.md` → `W4_MILESTONES.md` → the
repository `README.md`. Claims that cannot be checked in this repository are
listed as not claimed.

**Understanding a past decision**
`ARCH_REVIEW.md` is the review of the original `idea_*.md` set. Every later
record cites findings as **F-numbers**; `grep -r "F6[0-9]"` is the fastest way
to the story of a bug.

## Document index

Status tags: **current** = describes the code in this tree · **record** =
dated measurement of a named configuration (historical) · **frozen** =
versioned spec · **proposed** = not implemented · **draft** = superseded
planning.

### Orientation

| Document | Status | Contents |
|---|---|---|
| `LIMITATIONS.md` | record | The supported envelope of the 2-engine harden, and the list of what it cannot do |
| `SETUP.md` | current | Toolchain overview: the layout `env.sh` expects, requirements, first run, shared troubleshooting |
| `SETUP_WINDOWS.md` | current | Windows 10/11 with no Linux/macOS machine: WSL 2, OSS CAD Suite, Docker Desktop/podman, Windows-side decoding, host traps |
| `SETUP_LINUX.md` | current | Native Linux: packages per distro, the one clone path, simulators, container runtime, sigrok/GTKWave, distro traps |
| `DIFFERENTIATION.md` | current | Prior-art sweep (13 competition repos, PIO/PRU, commercial bridges) and the claims this entry can defend |
| `CAPABILITY_TRANSLATOR.md` | current | Emulator *and* translator from the same primitives; why translation is a byte-level differential test; verification ladder |
| `ARCHITECTURE_PROPOSAL.md` | draft | The original v0 proposal; the fixed-function UART smoke design. Superseded, kept for history |

### Architecture and RTL

| Document | Status | Contents |
|---|---|---|
| `ISA.md` | frozen v0 | Instruction word, side-set, all 16 opcodes, conditions, config registers, loader contract |
| `ASSISTIVE_PRIMITIVES.md` | current | The catalogue a new protocol is built from: codec, stuffer, DPLL, CRC, side-sets, conditions — and their limits |
| `VERILOG_RTL_GUIDELINES.md` | current | Talk outline + review checklist for synthesizable RTL in this repo, adapted from Teman's *How to write Synthesizeable RTL*, with an RTL line for every rule |
| `RTL_AUDIT.md` | current | The checklist applied to every `src/*.v`: verdict per item, the two deliberate deviations, lint evidence, and F65 (host FIFO pointer width) |
| `DATA_PATH.md` | current | End-to-end byte movement with cycle counts and RTL line references |
| `HOST_INTERFACE.md` | current | The SPI slave, the 7-bit register map, what it can load/configure and what it cannot touch |
| `SRAM_VARIANT.md` | record | The three-engine branch: area, routing, DRC pressure, the fourth-engine estimate |

### Using it

| Document | Status | Contents |
|---|---|---|
| `MANUAL_TESTING.md` | current | Step-by-step runs, expected outputs, GTKWave layouts, per-signal checks |
| `VERIFICATION.md` | current | The verification architecture: cycle-exact co-sim, wire peers, chip-top bridge/mode/rate suites, Rust UVM-like layer, SymbiYosys formal proofs, GL/SDF, outside decoders, mutants, and what none of it proves |
| `EDGE_CAPTURE.md` | current (implemented 2026-12-15) | Edge capture in engine 2's 64×32 SRAM: ring format, host control/readout, tests, formal invariants, and the rejected flop-FIFO plan kept for history |
| `PRIMITIVES.md` | current | Primitive generalisation review and eliminations: parameterised CRC/stuff_thr added, `LINE_SPEC` replaced by `MATCH`, bit-reverse dropped as redundant, COBS/SLIP and pulse-width rejected with reasons |
| `MADEUP_PROTOCOLS.md` | current | Three invented protocols (S5, A82, E5), cycle-exact co-sim, bridge translation, flow-control/rate measurements |
| `TRANSLATION_TOPOLOGY.md` | current | Rule sheet for A→B: who is master, who owns the clock, pacing vs ready line |
| `FLOW_CONTROL_STAGES.md` | current | Options for rate mismatch, with costs; the 16-byte route budget and loss conditions |
| `CPU_PORT.md` | current | A byte path on engine pins (`cpu_port.asm`), ~4× the host register bus |
| `EXTERNAL_CROSSCHECK.md` | current | Breaking the self-consistency circle: sigrok on existing dumps, third-party cocotb VIP, real hardware |
| `USB_LS_PAIR_MODE.md` | **proposed** | The next RTL increment: drive a real USB low-speed D+/D− pair (J/K/SE0) |

### Records and rationale (chronological, historical — kept intentionally)

These are **not stale current-state docs to delete**: they record the
thought process, rejected alternatives and eliminations (LINE_SPEC → MATCH,
bit-reverse redundancy, COBS/SLIP/pulse-width rejection, DRT/tie-cell/
TopMetal1 experiments, F-numbered defects). Where a record's counts or
configuration are dated, the current figures are in `verif/README.md`.

| Document | Status | Contents |
|---|---|---|
| `W1_MILESTONES.md` | record | Week 1: ISA, assembler, golden model, first engine, defects |
| `W1_SYNTH.md` | record | The synthesis probe that decided flops vs SRAM and the engine count |
| `W2_PROGRESS.md` | record | Week 2: auto-clock, MSB, stretch, LINE_SPEC, FLAG_SYNC, codec/stuffer/DPLL/CRC, F9-F22 |
| `W3_PROGRESS.md` | record | Week 3: host SPI, register file, loader, three-engine top, bridge, zero-host demo, F23-F31 |
| `W4_PROGRESS.md` | record | Week 4: TT wrapper, the 60 MHz harden of record, flop-vs-SRAM, GL, precheck, F32-F48 |
| `W4_MILESTONES.md` | record | One-page timeline with the numbers each milestone rests on |
| `ARCH_REVIEW.md` | record | Review of `idea_1..7`; the decisions that shaped the ISA and the engine count |
| `HISTORY.md` | current | Old→new commit-hash map for the 2026-12-13 history re-root |

### Datasheet

| Document | Status | Contents |
|---|---|---|
| `info.md` | current | The Tiny Tapeout datasheet text (how it works / how to test / external hardware) |

## Where to find things

| Question | Go to |
|---|---|
| What pins are what? | `HOST_INTERFACE.md` and the header comment of `src/pe_top.v` |
| Register map / host protocol | `HOST_INTERFACE.md` |
| What does this opcode do? | `ISA.md` (encoding), `DATA_PATH.md` (runtime behaviour) |
| How do I write a new protocol? | `ISA.md` → `ASSISTIVE_PRIMITIVES.md` → `MADEUP_PROTOCOLS.md` |
| How should I write Verilog in this repo? | `VERILOG_RTL_GUIDELINES.md` (rules + review checklist), then `VERIFICATION.md` |
| Does the RTL pass the checklist? | `RTL_AUDIT.md` (per-item verdict, lint evidence, open findings) |
| How fast can a translation run? | `TRANSLATION_TOPOLOGY.md`, `FLOW_CONTROL_STAGES.md` |
| Why did my translation drop bytes? | `FLOW_CONTROL_STAGES.md` §budget (`sticky_rxovr` is not visible at the top) |
| Area / timing / utilisation | `W4_PROGRESS.md`, `W4_MILESTONES.md`, `SRAM_VARIANT.md` |
| Why is there no NVM / why load every power-up? | `info.md`, `HOST_INTERFACE.md` |
| How do I check a protocol with an outside tool? | `EXTERNAL_CROSSCHECK.md` (sigrok, cocotbext, real hardware) |
| How do I install the toolchain / why won't a suite run? | `SETUP.md`, then `SETUP_WINDOWS.md` or `SETUP_LINUX.md` |
| How do I run all verification in one command? | `verif/README.md`, `tools/verify/run_all.sh` |
| What does a test prove, and how do I add one? | `VERIFICATION.md` (§11 is the checklist) |
| How do I know a test is not vacuous? | `VERIFICATION.md` §8 (mutants and refusals) |
| Why does USB stop at one line? | `USB_LS_PAIR_MODE.md`, `EXTERNAL_CROSSCHECK.md` §USB |
| Where is the test for X? | `MANUAL_TESTING.md` and the `Makefile` in `verif/engine/`, `verif/top/` |

## Conventions in the documents

| Term | Meaning |
|---|---|
| **W1…W4** | Week records. Each is a snapshot, not current state |
| **Fnn** | A numbered finding (bug, trap, measurement) introduced in a week record; cited across docs |
| **BP** | `BIT_PERIOD` in clock cycles. Beware the clock: the sim bench is **100 MHz**, the ASIC target **60 MHz**, the FPGA bench **50 MHz**. A capture decodes at `f / BP`, not at the protocol's nominal rate |
| **Engine / slice** | One microsequencer with its own 64-word store, pin maps and FIFOs |
| **Slot** | An engine's drive/input position: `DATA`, `CLK`, `AUX` (drive); `DIN`, `CIN`, `AIN` (input), each mapped to one of 19 vpins, `31` = unmapped |
| **vpin** | One of 19 virtual pins: 0-4 input-only, 5-12 bidirectional, 13-18 output-only |
| **OSR / ISR** | Output / input shift register (32 bits); `POP_TX` loads the OSR, `PUSH_RX` reads the ISR |
| **Route / bridge** | `ROUTE0..3` + `BRIDGE_EN`: one route per source, one destination per route (the toolchain refuses two sources aimed at one destination); a byte moves per destination per cycle, no bridge FIFO |
| **sticky** | Latching error flags (`sticky_timeout`, `_rxovr`, `_stuff`, `_crcerr`, `_config`) |
| **Harden of record** | The signed-off GDS/STA run with its area and WNS; not "whatever builds now" |

Rules the documents follow, and you should too:

1. **The RTL is the source of truth.** When a doc and `src/` disagree, the doc
   is stale — say so and fix it.
2. **Every number carries its configuration and clock.** "115200 baud" is
   `BP 521` at 60 MHz; the same program on the 50 MHz FPGA is 96 kbaud.
3. **A cycle-exact claim means `tools/golden.py` agrees**, not "it looked right".
4. **A test that cannot fail is not a test.** The self-tests include refusals
   (`sysgen_selftest.py`) and negative controls.
5. **Commit hashes in the week records predate the 2026-12-13 history
   re-root** (the template's commits were removed). `docs/HISTORY.md` maps each
   cited hash to its current equivalent; search by subject if a hash is
   missing.

## Repository layout

```text
src/            RTL: pe_engine (core), pe_top (chip top), pe_sram_64x32,
                pe_sync, spi_slave, project.v (TT wrapper), config.json (flow)
programs/       microcode: UART, I2C, SPI modes 0..3 master/slave, USB-LS reflex,
                CPU port, made-up protocols
verif/engine/   one engine + synchroniser, co-sim against tools/golden.py
verif/top/      whole chip: host SPI, register file, 3 engines, bridge
verif/uvm_rs/   Rust UVM-like layer (Verilator C++ FFI, agents/scoreboards/coverage)
verif/formal/   SymbiYosys harnesses/proofs (capture, FIFO, config/CRC, bridge)
verif/README.md map of verification layers, suites, commands and counts
test/           pointer README only (stale template smoke bench removed)
tools/          asm.py, golden.py, sysgen.py (core toolbench)
tools/verify/   canonical runners: run_all.sh, run_lint.sh, run_cocotb.sh,
                run_rust_uvm.sh, run_formal.sh, run_mutants.sh
tools/README.md map of tools and legacy entry points
fpga/           Z7-Lite bench: header build, self-test bitstream, host SPI drivers
docs/           this map plus specs, rule sheets, rationale and dated week records
harden_artifacts/  the flow's output records (metrics, GDS, netlist)
```

## Outside this tree

The workspace root holds the raw inputs: `idea_1.md … idea_7.md`,
`example_implementation_1..4.md`, `competition_faq.md`,
`research_paper_context.md`, `possible_task.md`. They are **research material,
not design documents** — they predate the RTL, contradict each other, and
`ARCH_REVIEW.md` is the distilled decision record. Do not treat them as
authoritative, and do not quote numbers from them.
