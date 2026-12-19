# Documentation map — start here

This repository is a **microcoded protocol emulator** for Tiny Tapeout (IHP
CMOS5L, 8×4 tiles, 60 MHz target). There are no protocol state machines in the
RTL: an *engine* executes a 256-word program from its own memory, and a protocol
is that program plus a little configuration. Three engine slices share 19 pins
and a 4×4 byte bridge, with a host SPI port for loading and observation.

This page is the single source of truth for: the current configuration and its
numbers, which document is current vs. historical vs. proposed, and how to find
what you need.

## Current state at a glance (signed off 2026-12-19, `sram_g40` Metal4)

| Item | Current value | Evidence |
|---|---|---|
| Configuration | **Three engines**, each with a **256×32** IHP two-port SRAM program store (`RM_IHPSG13_2P_256x32_c2_bm_bist`), 8-bit program address path, 8-byte engine/host FIFOs, host SPI register bus, 4×4 bridge, 256-record edge capture on engine 2's SRAM, MATCH byte-lane selection; corner macros (e0/e1 bottom FS, e2 top-right N), halos 10/10, **Metal4 top routing layer** | `src/config.json`, `src/pe_top.v`, `docs/SRAM_VARIANT.md` |
| Signed-off harden | **`sram_g40`** (branch `sram256x32`), 2026-12-19 — all required signoff checks clear, official Tiny Tapeout precheck 10/10 PASS, no TopMetal1 layers | `docs/G40_HARDEN_SIGNOFF.md`, `docs/SRAM_VARIANT.md` |
| Area (final routed, logic + macros) | **829,923 µm² = 68.69 %** of the 1,208,170 µm² core (541,123 µm² stdcell + 288,800 µm² macros); synthesis estimate 472,180 µm²; 44,006 stdcell + 3 macros + 47,309 fill = 91,318 instances | `runs/sram_g40/final/metrics.json` (WSL working copy) |
| Timing (60 MHz, `sram_g40`) | Setup WNS **+2.8383 ns** slow (typ +7.0729, fast +9.5648); hold WNS **+0.0305 ns** fast (typ +0.1240, slow +0.2797); 0 setup/hold/slew/cap violations | `docs/G40_HARDEN_SIGNOFF.md`, `runs/sram_g40/final/metrics.json` |
| Physical signoff | TritonRoute DRC 0; KLayout DRC 0; KLayout XOR 0; Netgen LVS clear; antenna 0 nets / 0 pins; 0 forbidden TopMetal1 layers; official TT precheck 10/10 PASS | `docs/G40_HARDEN_SIGNOFF.md` |
| Gate-level verification | Zero-delay functional GLS **59/59 PASS** on final netlist | `docs/GLS_G40.md` |
| RTL verification | Engine cocotb **48/48** on Icarus and Verilator; chip-top cocotb **59/59** on both; rustdv UVM-analog testbench **4/4 components / 85 transactions**; Marlin stress **7/7 tests (4,932 randomized cases + 19 sticky checks + 2 smoke)**; SymbiYosys **4/4**; mutation **35/35 across 7 scripts**; Verilator lint gate passes; testbench qualification audit + selftests pass; host capture inference selftest + 5 real-capture inference tests | `verif/README.md`, `docs/VERIFICATION.md`, `docs/TESTBENCH_QUALIFICATION.md`, `docs/PROTOCOL_INFERENCE.md` |
| Host protocol inference | Host-side `tools/capture_infer.py`: infers UART/SPI/line-code parameters from edge-capture dumps, validates by re-encoding, emits ISA hints + VCD; sigrok UART/SPI and Linecraft USB-NRZI cross-checks pass | `docs/PROTOCOL_INFERENCE.md`, `tools/capture_infer.py` |
| USB low-speed | Single-line packet reflex + **D+/D− pair mode implemented/tested** (`CODEC_CFG[14]`, `usb_tx_pair.asm`, engine + top tests); hardened in `sram_g40` | `docs/USB_LS_PAIR_MODE.md`, `docs/G40_HARDEN_SIGNOFF.md` |
| Host interface | Sticky overflow/error flags host-visible (`0x05`/`0x0B`/`0x0C`/`0x0E`), `0x02` clears without emptying FIFOs; `FIFO_DEPTH`/`HOST_DEPTH` parameters (default 8); hardened in `sram_g40` | `docs/HOST_INTERFACE.md`, `docs/FLOW_CONTROL_STAGES.md` |
| Latest build | Current tree as of 2026-12-19; `info.yaml` and `docs/info.md` describe the final hardened 3-engine 256×32 SRAM build (`sram_g40`, Metal4) | `info.yaml`, `docs/info.md`, `docs/G40_HARDEN_SIGNOFF.md` |

## Which configuration are you reading about?

Several configurations appear in the documents, with different numbers.
**Every number is only meaningful with its configuration and date.** This is the
single biggest source of confusion for a new reader.

| Configuration | Engines | Program store | Area | Timing | Where it is described |
|---|---|---|---|---|---|
| **Current signed-off build (`sram_g40` Metal4, 2026-12-19)** | 3 | 256×32 **SRAM** macros (`RM_IHPSG13_2P_256x32_c2_bm_bist`) | **829,923 µm² = 68.69 %** (final routed logic + macro; synthesis estimate 472,180 µm²) | Setup WNS +2.8383 ns slow (+7.0729 typ, +9.5648 fast); hold WNS +0.0305 ns fast (+0.1240 typ, +0.2797 slow); 0 violations; GLS 59/59; TT precheck PASS | `docs/G40_HARDEN_SIGNOFF.md`, `docs/GLS_G40.md`, `docs/SRAM_VARIANT.md`, `README.md`, `docs/info.md` |
| `sram_g39` / `sram_vD` (Metal4, 2026-12-17) | 3 | 64×32 SRAM macros (`RM_IHPSG13_2P_64x32_c2`) | 713,144 µm² = 59.02 % | Setup WNS +3.6863 ns slow; GLS 58/58 | history: `docs/G39_HARDEN_SIGNOFF.md`, `docs/GLS_G39.md` |
| `sram_vC` (TopMetal1, 2026-12-17) | 3 | 64×32 SRAM macros | 712,130 µm² = 58.94 % | Setup WNS +5.1474 ns slow; hold +0.0370 ns fast | superseded: TopMetal1 rejected by TT precheck; `docs/GLS_VC.md`, `docs/STA_VC.md`, `docs/SDF_VC.md` |
| **Previous signed-off build (`sram_g38`, 2026-12-16)** | 3 | 64×32 **SRAM** macros | 705,284 µm² = 58.38 % | Setup WNS +2.7034 ns slow; hold WNS +0.0378 ns fast; 0 violations; GLS 49/49 | `docs/GLS_G38.md`, `docs/SDF_G38.md`, `docs/SRAM_VARIANT.md`, `docs/DRT_CONVERGENCE.md` §18.27–18.28 |
| **Earlier Week-4 record** (`wokwi`, 2026-12-12) | 2 | 64×32 **flops** | 712,741 µm² = 58.99 % | Setup WNS +1.2463 ns; hold WNS +0.0494 ns | `docs/W4_PROGRESS.md`, `docs/W4_MILESTONES.md`, `docs/LIMITATIONS.md` |
| Intermediate SRAM runs (`sram_g8`…`g37`) | 3 | SRAM | varying; did not close | incomplete | `docs/DRT_CONVERGENCE.md` (dated log) |
| 4 engines, SRAM (study, not built) | 4 | SRAM | ~750–800 kµm² (estimate, 62–66 %) | not built | `docs/SRAM_VARIANT.md` §"Could a fourth engine fit?" |

So: `LIMITATIONS.md` and `W4_*.md` describe the **two-engine flop** record
("no third engine", "store is flops"), while `src/` and `sram_g40`
(Metal4, 256×32) are the current **three-engine SRAM** configuration; `sram_vC` and
`sram_g38` are previous signed-off records. Each is true of its own
configuration.
When you quote a result, say which one.

Test-suite totals also move (`25/25`, `15/15`, `17/17` in dated records) — the
suites grew between records. The current counts for this branch (engine **48/48**, chip-top
**59/59** on both Icarus and Verilator, rustdv UVM-analog **4/4 components /
85 scoreboarded transactions**, Marlin stress **7/7 tests / 4,932 cases + 19
sticky checks**, SymbiYosys **4/4**, mutation **35/35 across 7 scripts**,
testbench audit `TESTBENCH_AUDIT_PASS` + `TESTBENCH_AUDIT_SELFTEST_OK`) are
printed by the commands in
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
| `EDGE_CAPTURE.md` | implemented | Edge capture in engine 2's **256×32** SRAM: 256-record buffer, 9-bit CAP_STATUS, host control/readout, tests, formal invariants |
| `PROTOCOL_INFERENCE.md` | current method + evidence | Host-side protocol inference from edge-capture dumps: implemented `tools/capture_infer.py`, UART/SPI/line-code inference + re-encode validation, ISA mapping, external-tool feasibility (sigrok, Linecraft, protopath, URH) and 2026-12-17 results |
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
| `GLS_G38.md` | record | Zero-delay functional gate-level simulation of the signed-off `sram_g38` netlist: 49/49 tests, netlist hash, log/XML provenance |
| `G40_HARDEN_SIGNOFF.md` | record (2026-12-19, current `sram_g40` Metal4) | Full g40 256×32 hardening/signoff record: floorplan/config, GRT/DRT/antenna repair, threshold workaround, post-route ECO, final setup/hold/slew/cap, DRC/XOR/LVS, artifact hashes, precheck |
| `GLS_G40.md` | record (2026-12-19, current `sram_g40`) | Zero-delay functional GLS of final `sram_g40` Metal4 netlist: 59/59 PASS, netlist hash `4d4715ae…`, log/XML evidence |
| `G39_HARDEN_SIGNOFF.md` | record (2026-12-17, `sram_g39` / `sram_vD` Metal4) | Full g39 Metal4 hardening/signoff record: floorplan/config, GRT/DRT/antenna repair, resume flow, final setup/hold/slew/cap, DRC/XOR/LVS, artifact hashes, precheck |
| `GLS_G39.md` | record (2026-12-17, `sram_g39` / `sram_vD`) | Zero-delay functional GLS of final `sram_g39` Metal4 netlist: 58/58 PASS, netlist hash `feac9718…`, log/XML evidence |
| `GLS_VC.md` | historical record (`sram_vC`, TopMetal1) | Zero-delay functional GLS of superseded TopMetal1 `sram_vC` run: 58/58 tests PASS, netlist hash `5356e2dc…` |
| `STA_VC.md` | historical record (`sram_vC`, TopMetal1) | Standalone routed-SPEF OpenSTA on superseded `sram_vC`: setup WNS +5.147/+8.092/+9.838 ns, hold +0.172/+0.100/+0.037 ns |
| `SDF_G38.md` | current report | Post-layout SDF for `sram_g38`: OSS CVC full-SDF smoke PASS at slow/typ/fast (local CVC-compatible PDK models; SRAM macro paths/checks and `dfrbpq_1` recovery/removal unannotated; reset-window timing warnings slow/typ), Icarus full-SDF annotation stall and reduced cell-delay smoke PASS, scope/limits/reproduce commands |
| `SDF_VC.md` | historical record (`sram_vC`, TopMetal1) | CVC full-SDF smoke for superseded `sram_vC`: slow/typ/fast PASS with documented annotation gaps and limits |
| `GPU_G39_EXPERIMENT.md` | record (2026-12-17) | GPU DREAMPlace detailed-placement trial: legal/GRT-clean local improvement on F1 placement (HPWL −3.66 %, wirelength −2.50 %, demand −2.72 %); not adopted in final sram_g39 netlist; full GPU metrics and decision |
| `TESTBENCH_QUALIFICATION.md` | current method + audit | Formal way to trust the testbenches themselves: static audit + manifest + negative controls, baseline validation, mutation qualification (35 mutants / 7 scripts), shell-runner false-positive controls (0 shell testcases under `verif/`), independent oracles, formal invariants, GL scope binding; fixes and results from the 2026-12-17 audit |
| `MANUAL_TESTING.md` | current | Step-by-step runs, expected outputs, GTKWave layouts, per-signal checks |
| `VIEWING_LAYOUT.md` | current guide (dated examples) | OpenROAD web viewer, headless screenshots, what layout artefacts exist when; examples captured from `sram_g8` |
| `EXTERNAL_CROSSCHECK.md` | current | Breaking the self-consistency circle: sigrok on existing dumps, third-party cocotb VIP, real hardware; three clock domains |
| `DRC_FORMULA_SHEET.md` | current reference | Distilled PnR/signoff formulas and triage rules from `sram_g12`…`sram_g38` (floorplan, GRT, DRT, antenna, hold/slew/cap, LVS, KLayout, GL rules); measured numbers are calibration points |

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

### Proposals and design records (status per row)

| Document | Status | Contents |
|---|---|---|
| `ARCHITECTURE_PROPOSAL.md` | draft (superseded) | The original v0 proposal and fixed-function UART smoke design; kept for history |
| `USB_LS_PAIR_MODE.md` | **implemented 2026-12-17** (post-`sram_g38` RTL) | USB low-speed D+/D− pair mode: `CODEC_CFG[14]`, pair complement, `usb_tx_pair.asm`, engine/top tests |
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
| How do I know a test is not vacuous / trust the testbenches? | `TESTBENCH_QUALIFICATION.md`; `VERIFICATION.md` §9 (mutants and refusals); `tools/verify/verify_testbenches.py` |
| Can the chip infer an unknown protocol from edge capture? | Host-side yes: `PROTOCOL_INFERENCE.md`, `EDGE_CAPTURE.md` §6; on-chip no (capture records, host infers) |
| Does USB drive a real D+/D− pair? | `USB_LS_PAIR_MODE.md` (implemented 2026-12-17); `EXTERNAL_CROSSCHECK.md` Tier 1 (sigrok / USB signalling) |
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
| **Engine / slice** | One microsequencer with its own 256-word store, pin maps and FIFOs |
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
src/            RTL: pe_engine (core), pe_top (chip top), pe_sram_256x32,
                pe_sync, spi_slave, project.v (TT wrapper), config.json (flow),
                post_synth_eco.py, synthesize_opts.py, tcl repair/PDN options
programs/       microcode: UART, I2C, SPI modes 0..3 master/slave, USB-LS reflex
                + D+/D- pair + Manchester pair, CPU port, made-up protocols
                (42 .asm files; largest cpu_port 54 words)
verif/engine/   one engine + synchroniser, co-sim against tools/golden.py
verif/top/      whole chip: host SPI, register file, 3 engines, bridge, capture, capture inference
verif/rustdv_tb/  rustdv 0.3.0 UVM-analog testbench (Icarus VPI: components, scoreboard, coverage)
verif/marlin_stress/ Marlin 0.21.1 direct-Verilator stress layer (7 tests, 4,932 cases + 19 sticky checks)
verif/formal/   SymbiYosys harnesses/proofs (capture, FIFO, config/CRC, bridge)
verif/README.md map of verification layers, suites, commands and counts
test/           pointer README only (stale template smoke bench removed)
tools/          asm.py, golden.py, sysgen.py, capture_infer.py (core toolbench + host protocol inference)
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
