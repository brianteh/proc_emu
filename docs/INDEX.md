# Documentation map — start here

This repository is a **microcoded protocol emulator** for Tiny Tapeout (IHP
CMOS5L, 8×4 tiles, 60 MHz target). There are no protocol state machines in the
RTL: an *engine* executes a 64-word program from its own memory, and a protocol
is that program plus a little configuration. Three engine slices share 19 pins
and a 4×4 byte bridge, with a host SPI port for loading and observation.

This page is the single source of truth for: the current configuration and its
numbers, which document is current vs. historical vs. proposed, and how to find
what you need.

## Current state at a glance (2026-12-16)

| Item | Current value | Evidence |
|---|---|---|
| Configuration | **Three engines**, each with a 64×32 IHP two-port SRAM program store (`RM_IHPSG13_2P_64x32_c2`), 8-byte engine/host FIFOs, host SPI register bus, 4×4 bridge, edge capture on engine 2's SRAM | `src/config.json`, `src/pe_top.v`, `docs/SRAM_VARIANT.md` |
| Signed-off harden | **`sram_g38`**, 2026-12-16 — all required signoff checks clear | `docs/SRAM_VARIANT.md`, `docs/DRT_CONVERGENCE.md` §18.27–18.28 |
| Area (final routed, logic + macros) | **705,284 µm² = 58.38 %** of the 1,208,170 µm² core (547,421 µm² stdcell + 157,863 µm² macros); synthesis-stage estimate before ECO/buffers: 604,531 µm² ≈ 50 % | `runs/sram_g38/final/metrics.json` (WSL working copy) |
| Timing (60 MHz, `sram_g38`) | Setup WNS **+2.7034 ns** slow (typ +6.6164, fast +8.9377); hold WNS **+0.0378 ns** fast (typ +0.1248, slow +0.1592); 0 setup/hold/slew/cap violations | same |
| Physical signoff | TritonRoute DRC 0; KLayout DRC 0; KLayout XOR 0; Netgen LVS clear; antenna 0 nets / 0 pins | same |
| RTL verification | Engine cocotb **44/44** on Icarus and Verilator; chip-top cocotb **49/49** on both; rustdv UVM-analog testbench **4/4 components / 85 transactions**; Marlin stress **5/5 tests (4,932 cases)**; SymbiYosys **4/4**; mutation **26/26**; Verilator lint gate passes | `verif/README.md`, `docs/VERIFICATION.md` |
| USB low-speed | Single-line packet reflex implemented/tested; real D+/D− pair mode is **proposed only** | `docs/USB_LS_PAIR_MODE.md` |
| Latest build | Current tree as of 2026-12-16/17; `info.yaml` and `docs/info.md` describe the 3-engine SRAM build | `info.yaml`, `docs/info.md` |

## Which configuration are you reading about?

Several configurations appear in the documents, with different numbers.
**Every number is only meaningful with its configuration and date.** This is the
single biggest source of confusion for a new reader.

| Configuration | Engines | Program store | Area | Timing | Where it is described |
|---|---|---|---|---|---|
| **Current signed-off build (`sram_g38`, 2026-12-16)** | 3 | 64×32 **SRAM** macros (`RM_IHPSG13_2P_64x32_c2`) | **705,284 µm² = 58.38 %** (final routed logic + macro; synthesis estimate 604,531 µm² ≈ 50 %) | Setup WNS +2.7034 ns slow; hold WNS +0.0378 ns fast; 0 violations | `docs/SRAM_VARIANT.md`, `docs/DRT_CONVERGENCE.md` §18.27–18.28, `README.md`, `docs/info.md` |
| **Earlier Week-4 record** (`wokwi`, 2026-12-12) | 2 | 64×32 **flops** | 712,741 µm² = 58.99 % | Setup WNS +1.2463 ns; hold WNS +0.0494 ns | `docs/W4_PROGRESS.md`, `docs/W4_MILESTONES.md`, `docs/LIMITATIONS.md` |
| Intermediate SRAM runs (`sram_g8`…`g37`) | 3 | SRAM | varying; did not close | incomplete | `docs/DRT_CONVERGENCE.md` (dated log) |
| 4 engines, SRAM (study, not built) | 4 | SRAM | ~750–800 kµm² (estimate, 62–66 %) | not built | `docs/SRAM_VARIANT.md` §"Could a fourth engine fit?" |

So: `LIMITATIONS.md` and `W4_*.md` describe the **two-engine flop** record
("no third engine", "store is flops"), while `src/` and `sram_g38` are the
**three-engine SRAM** configuration. Both are true of their own configuration.
When you quote a result, say which one.

Test-suite totals also move (`25/25`, `15/15`, `17/17` in dated records) — the
suites grew between records. The current counts (engine **44/44**, chip-top
**49/49** on both Icarus and Verilator, rustdv UVM-analog **4/4 components /
85 scoreboarded transactions**, Marlin stress **5/5 tests / 4,932 cases**,
SymbiYosys **4/4**, mutation **26/26**) are printed by the commands in
`verif/README.md` and are the authoritative current figures; numbers inside
week records and dated audits are snapshots of their own configurations.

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
`verif/rustdv_tb/README.md` (rustdv UVM-analog testbench) →
`verif/marlin_stress/README.md` (Marlin stress layer) →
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
`env.sh` → `tools/verify/run_all.sh`.

**Changing the RTL or the flow**
`W1_SYNTH.md` (why flops vs SRAM, engine count) → `W4_PROGRESS.md` (the
2-engine flop record) → `SRAM_VARIANT.md` (the current 3-engine SRAM
configuration and `sram_g38` signoff) → `DRT_CONVERGENCE.md` §18 (how it
closed) → `src/config.json` → `harden_artifacts/`.

**Reviewing the entry / judging**
`DIFFERENTIATION.md` → `CAPABILITY_TRANSLATOR.md` → `W4_MILESTONES.md` →
`SRAM_VARIANT.md` → the repository `README.md`. Claims that cannot be checked
in this repository are listed as not claimed.

**Understanding a past decision**
`ARCH_REVIEW.md` is the review of the original `idea_*.md` set. Every later
record cites findings as **F-numbers**; `grep -r "F6[0-9]"` is the fastest way
to the story of a bug.

## Document index

Status tags: **current** = describes the current tree/configuration ·
**implemented** = feature-status document, now included in `sram_g38` ·
**record** = dated measurement of a named configuration (historical) ·
**frozen** = versioned spec · **proposed** = not implemented · **draft** =
superseded planning.

### Current specifications and architecture

| Document | Status | Contents |
|---|---|---|
| `README.md` (repo root) | current | Entry overview, current configuration and signoff numbers, verification commands |
| `info.md` | current | Tiny Tapeout datasheet text (must stay at this path); 3-engine SRAM description |
| `ISA.md` | frozen v0 | Instruction word, side-set, all 16 opcodes, conditions, config registers, loader contract |
| `ASSISTIVE_PRIMITIVES.md` | current | Catalogue a new protocol is built from: codec, stuffer, DPLL, CRC, side-sets, conditions — and their limits |
| `DATA_PATH.md` | current | End-to-end byte movement with cycle counts and RTL line references |
| `HOST_INTERFACE.md` | current | The SPI slave, 7-bit register map, what it can load/configure and what it cannot touch |
| `CPU_PORT.md` | current | A byte path on engine pins (`cpu_port.asm`), ~4× the host register bus |
| `EDGE_CAPTURE.md` | implemented | Edge capture in engine 2's 64×32 SRAM: ring format, host control/readout, tests, formal invariants; kept design history |
| `SRAM_VARIANT.md` | current | Current 3-engine SRAM configuration, synthesis/final area, final `sram_g38` signoff, floorplan/routing lessons, fourth-engine estimate |
| `SRAM_PLACEMENT_TIPS.md` | current | Implementation notes for the 3-macro floorplan and PDN in this design |
| `FLOW_CONTROL_STAGES.md` | current analysis | Options for rate mismatch, with costs; the 16-byte route budget and loss conditions; Stage 3/engine 2 implemented status |
| `TRANSLATION_TOPOLOGY.md` | current | Rule sheet for A→B: who is master, who owns the clock, pacing vs ready line |
| `MADEUP_PROTOCOLS.md` | current | Three invented protocol families (S5, A82, E5; four images), cycle-exact co-sim, bridge translation, flow-control/rate measurements |
| `CAPABILITY_TRANSLATOR.md` | current | Emulator *and* translator from the same primitives; why translation is a byte-level differential test; verification ladder |
| `DIFFERENTIATION.md` | current | Prior-art sweep (13 competition repos, PIO/PRU, commercial bridges) and the claims this entry can defend |
| `VERILOG_RTL_GUIDELINES.md` | current | Talk outline + review checklist for synthesizable RTL in this repo, with an RTL line for every rule |

### Guides, setup and verification

| Document | Status | Contents |
|---|---|---|
| `SETUP.md` | current | Toolchain overview: layout `env.sh` expects, requirements, first run, shared troubleshooting |
| `SETUP_WINDOWS.md` | current | Windows 10/11 with no Linux/macOS machine: WSL 2, OSS CAD Suite, Docker Desktop/podman, Windows-side decoding, host traps |
| `SETUP_LINUX.md` | current | Native Linux: packages per distro, the one clone path, simulators, container runtime, sigrok/GTKWave, distro traps |
| `VERIFICATION.md` | current | Verification architecture: cycle-exact co-sim, wire peers, chip-top bridge/mode/rate suites, rustdv UVM-analog testbench, SymbiYosys formal proofs, GL/SDF, outside decoders, mutants, and what none of it proves |
| `MANUAL_TESTING.md` | current | Step-by-step runs, expected outputs, GTKWave layouts, per-signal checks |
| `VIEWING_LAYOUT.md` | current guide (dated examples) | OpenROAD web viewer, headless screenshots, what layout artefacts exist when; examples captured from `sram_g8` |
| `EXTERNAL_CROSSCHECK.md` | current | Breaking the self-consistency circle: sigrok on existing dumps, third-party cocotb VIP, real hardware; three clock domains |

### Dated records (chronological, historical — kept intentionally)

These are **not stale current-state docs to delete**: they record the thought
process, rejected alternatives and eliminations (LINE_SPEC → MATCH, bit-reverse
redundancy, COBS/SLIP/pulse-width rejection, DRT/tie-cell/TopMetal1
experiments, F-numbered defects). Where a record's counts or configuration are
dated, the current figures are in `verif/README.md`, `README.md` and
`SRAM_VARIANT.md`.

| Document | Status | Contents |
|---|---|---|
| `ARCH_REVIEW.md` | record | Review of `idea_1..7`; the decisions that shaped the ISA and engine count |
| `HISTORY.md` | current record | Old→new commit-hash map for the 2026-12-13 history re-root |
| `W1_MILESTONES.md` | record | Week 1: ISA, assembler, golden model, first engine, defects |
| `W1_SYNTH.md` | record | The synthesis probe that decided flops vs SRAM and the engine count |
| `W2_PROGRESS.md` | record | Week 2: auto-clock, MSB, stretch, LINE_SPEC, FLAG_SYNC, codec/stuffer/DPLL/CRC, F9–F22 |
| `W3_PROGRESS.md` | record | Week 3: host SPI, register file, loader, three-engine top, bridge, zero-host demo, F23–F31 |
| `W4_PROGRESS.md` | record (2-engine flop) | Week 4: TT wrapper, 60 MHz 2-engine flop harden (712,741 µm²), flop-vs-SRAM, GL, precheck, F32–F54 |
| `W4_MILESTONES.md` | record (2-engine flop) | One-page timeline with the numbers each Week-4 milestone rests on |
| `LIMITATIONS.md` | record (2-engine flop) | Honest supported envelope of the 2-engine flop record and what it cannot do |
| `RTL_AUDIT.md` | record/audit | Synthesizable-RTL checklist applied to `src/*.v`; F65–F69, lint evidence, updates to the current tree |
| `PRIMITIVES.md` | record/review | Primitive generalisation review and eliminations: CRC/stuff_thr added, `LINE_SPEC` replaced by `MATCH`, bit-reverse dropped, COBS/SLIP/pulse-width rejected |
| `DRT_CONVERGENCE.md` | record (chronological log) | Detailed-routing convergence history `sram_g8`→`sram_g38`; **final results in §18.27–18.28** |
| `IHP_SRAM_INTEGRATION.md` | record (analysis) | Geometry analysis of the IHP SRAM macro and the floorplan guidance that led to the 2 + 1 layout |

### Proposals (not implemented)

| Document | Status | Contents |
|---|---|---|
| `ARCHITECTURE_PROPOSAL.md` | draft (superseded) | The original v0 proposal and fixed-function UART smoke design; kept for history |
| `USB_LS_PAIR_MODE.md` | proposed | Next RTL increment: drive a real USB low-speed D+/D− pair (J/K/SE0) |
| `SHARED_STORE_PROPOSAL.md` | proposed (not adopted) | Structural alternative of one shared program memory for three engines; not implemented, current `sram_g38` works with three macros |

### Verification and tool READMEs (outside `docs/`)

| Document | Status | Contents |
|---|---|---|
| `../verif/README.md` | current | Verification layers, modules, canonical suites and current counts |
| `../verif/rustdv_tb/README.md` | current | rustdv UVM-analog testbench layout and run command |
| `../verif/formal/README.md` | current | SymbiYosys harnesses, properties and formal-found RTL fixes |
| `../tools/README.md` | current | Core toolbench and verification helper map |
| `../test/README.md` | current | Pointer: project tests live in `verif/`, template smoke bench removed |
| `../fpga/README.md`, `../fpga/pico/README.md` | current (bench) | Z7-Lite (XC7Z010) bench build, pin map, host SPI and Pico 2 W bridge |
| `../verif/marlin_stress/README.md` | current | Marlin 0.21.1 stress layer layout, cases and run command |

## Where to find things

| Question | Go to |
|---|---|
| What pins are what? | `HOST_INTERFACE.md`, `info.md`, and the header comment of `src/pe_top.v` |
| Register map / host protocol | `HOST_INTERFACE.md`, `src/pe_top.v` header |
| What does this opcode do? | `ISA.md` (encoding), `DATA_PATH.md` (runtime behaviour) |
| How do I write a new protocol? | `ISA.md` → `ASSISTIVE_PRIMITIVES.md` → `MADEUP_PROTOCOLS.md` |
| How should I write Verilog in this repo? | `VERILOG_RTL_GUIDELINES.md`, then `VERIFICATION.md` |
| Does the RTL pass the checklist? | `RTL_AUDIT.md` |
| How fast can a translation run? / why did bytes drop? | `TRANSLATION_TOPOLOGY.md`, `FLOW_CONTROL_STAGES.md` (§"Route capacity" / budget) |
| Current area / timing / signoff | `SRAM_VARIANT.md`, `DRT_CONVERGENCE.md` §18.27–18.28, `README.md` |
| Week-4 flop configuration numbers | `W4_PROGRESS.md`, `W4_MILESTONES.md`, `LIMITATIONS.md` |
| Why is there no NVM / why load every power-up? | `info.md`, `HOST_INTERFACE.md` |
| How do I check a protocol with an outside tool? | `EXTERNAL_CROSSCHECK.md` |
| How do I install the toolchain / why won't a suite run? | `SETUP.md`, then `SETUP_WINDOWS.md` or `SETUP_LINUX.md` |
| How do I run all verification in one command? | `verif/README.md`, `tools/verify/run_all.sh` |
| What does a test prove, and how do I add one? | `VERIFICATION.md` §10–12 |
| How do I know a test is not vacuous? | `VERIFICATION.md` §9 (mutants and refusals) |
| Why does USB stop at one line? | `USB_LS_PAIR_MODE.md`; `EXTERNAL_CROSSCHECK.md` Tier 1 (sigrok / USB signalling) |
| Where is the test for X? | `MANUAL_TESTING.md` and the `Makefile` in `verif/engine/`, `verif/top/` |
| How do I look at a layout? | `VIEWING_LAYOUT.md` |

## Conventions in the documents

| Term | Meaning |
|---|---|
| **W1…W4** | Week records. Each is a dated snapshot, not current state |
| **Fnn** | A numbered finding (bug, trap, measurement) introduced in a record; cited across docs (F1–F69) |
| **current / record / proposed** | Status labels used in this index; every doc header repeats its own status |
| **`sram_g38`** | The current signed-off harden of the 3-engine SRAM configuration (2026-12-16). Intermediate `sram_gN` names are experiments in `DRT_CONVERGENCE.md` |
| **Week-4 record** | The earlier 2-engine flop harden (`wokwi`, 2026-12-12), superseded as current state by `sram_g38` |
| **BP** | `BIT_PERIOD` in clock cycles. Beware the clock: the sim bench is **100 MHz**, the ASIC target **60 MHz**, the FPGA bench **50 MHz**. A capture decodes at `f / BP`, not at the protocol's nominal rate |
| **Engine / slice** | One microsequencer with its own 64-word store, pin maps and FIFOs |
| **Slot** | An engine's drive/input position: `DATA`, `CLK`, `AUX` (drive); `DIN`, `CIN`, `AIN` (input), each mapped to one of 19 vpins, `31` = unmapped |
| **vpin** | One of 19 virtual pins: 0–4 input-only, 5–12 bidirectional, 13–18 output-only |
| **OSR / ISR** | Output / input shift register (32 bits); `POP_TX` loads the OSR, `PUSH_RX` reads the ISR |
| **Route / bridge** | `ROUTE0..3` + `BRIDGE_EN`: one route per source, one destination per route (the toolchain refuses two sources aimed at one destination); a byte moves per destination per cycle, no bridge FIFO |
| **sticky** | Latching error flags (`sticky_timeout`, `_rxovr`, `_stuff`, `_crcerr`, `_config`) |
| **placed logic + macro area / utilisation** | Sum of standard-cell + macro areas divided by the 1,208,170 µm² core (fill cells excluded). The `sram_g38` final value is 705,284 µm² = 58.38 %; `metrics.json` also reports total instance area with fill (1,048,860 µm²) |
| **harden of record** | Older docs use this for the Week-4 2-engine flop run. The current signed-off harden is `sram_g38`; prefer "current signed-off build" / "`sram_g38`" to avoid ambiguity |

Rules the documents follow, and you should too:

1. **The RTL is the source of truth.** When a doc and `src/` disagree, the doc
   is stale — say so and fix it. (Exception: dated record sections stay as
   snapshots with a status header pointing to current docs.)
2. **Every number carries its configuration and clock.** "115200 baud" is
   `BP 521` at 60 MHz; the same program on the 50 MHz FPGA is 96 kbaud; the
   100 MHz simulation bench decodes at `100 MHz / BP`.
3. **A cycle-exact claim means `tools/golden.py` agrees**, not "it looked right".
4. **A test that cannot fail is not a test.** The self-tests include refusals
   (`sysgen_selftest.py`) and negative controls.
5. **Commit hashes in the week records predate the 2026-12-13 history
   re-root** (the template's commits were removed). `HISTORY.md` maps each
   cited hash to its current equivalent; search by subject if a hash is missing.

## Repository layout

```text
src/            RTL: pe_engine (core), pe_top (chip top), pe_sram_64x32,
                pe_sync, spi_slave, project.v (TT wrapper), config.json (flow),
                post_synth_eco.py, synthesize_opts.py, tcl repair/PDN options
programs/       microcode: UART, I2C, SPI modes 0..3 master/slave, USB-LS reflex,
                CPU port, made-up protocols (40 .asm files; largest cpu_port 54 words)
verif/engine/   one engine + synchroniser, co-sim against tools/golden.py
verif/top/      whole chip: host SPI, register file, 3 engines, bridge, capture
verif/rustdv_tb/  rustdv 0.3.0 UVM-analog testbench (Icarus VPI: components, scoreboard, coverage)
verif/marlin_stress/ Marlin 0.21.1 direct-Verilator stress layer (5 tests, 4,932 cases)
verif/formal/   SymbiYosys harnesses/proofs (capture, FIFO, config/CRC, bridge)
verif/README.md map of verification layers, suites, commands and counts
test/           pointer README only (stale template smoke bench removed)
tools/          asm.py, golden.py, sysgen.py (core toolbench)
tools/verify/   canonical runners: run_all.sh, run_lint.sh, run_cocotb.sh,
                run_rustdv.sh, run_marlin_stress.sh, run_formal.sh, run_mutants.sh
tools/README.md map of tools and legacy entry points
fpga/           Z7-Lite (XC7Z010) bench; README gives the current pin map and notes
                that the recorded bitstreams/fit numbers predate the SRAM variant
docs/           this map plus specs, guides, dated records, proposals and images/
                (five g9/pass-15 layout screenshots); layout artefacts are NOT in
                the repo — they are in the WSL working copy runs/ (current signed-off:
                ~/asic/protoemu/runs/sram_g38/final)
```

The workspace root also holds `harden_artifacts/smoke_v0/` (an early smoke-flow
output, not the signed-off build); see the workspace-root `README.md`.

## Outside this tree (workspace root)

The workspace root (`D:\asic_workspace\protocol_emulator_janestreet`) holds the
raw competition inputs and the reference project. See the workspace-root
`README.md` for the full layout. In short:

The raw inputs are grouped by kind:

- **Competition material:** `competition_faq.md`, `possible_task.md` (task
  list), `research_paper_context.md` (literature scan).
- **Design transcripts:** `idea_1.md … idea_7.md` (2026-12-11/12).
- **Example implementations:** `example_implementation_1..4.md` (collected
  examples; `example_implementation_3.md` uses a different/wrong PDK and is
  not authoritative for this IHP build).
- All of these **predate the RTL and contradict each other**;
  `docs/ARCH_REVIEW.md` is the distilled decision record. Do not treat them as
  authoritative, and do not quote numbers from them.
- `reference_project/protocol-emulator-asic-work-v2-final/` is a separate
  public entry used as a comparison reference; its three top-level companion
  docs (`COMPARISON_RP2040_PIO_SITARA_PRU.md`, `EDF_SCHEDULER.md`,
  `RTL_EXPLANATION.md`) and its `docs/` describe **that** project, not this
  one.
- `ttihp-verilog-template/` (this repository) is the submission tree.

Auxiliary files outside this repository (e.g. the root-level `*.bundle`,
Vivado logs, `harden_artifacts/smoke_v0/`, `clockInfo.txt`, `.Xil/`, `PASS`)
are not part of the submission documentation.
