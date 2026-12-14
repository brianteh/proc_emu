# Triage — what this tree is, what works, what was broken

> 2026-12-13. First pass on a NixOS host, branch `nix`. Every claim below was
> run on this machine unless marked otherwise. Numbers move between records —
> this page quotes the run it saw, not the week documents.
>
> **Snapshot, not current state.** Since this page was written the protocol
> batch landed: 45 programs (not 24), the engine suite is 41/41, the top suite
> 105 tests, and the mutant count is 22 (4 in `w2`, 18 in `w3`). For current
> numbers read `results.xml` (`make results`) and `docs/VERIFICATION.md`.

## 1. What the repository is

One microcoded protocol emulator for Tiny Tapeout IHP CMOS5L: three engine
slices (`src/pe_engine.v`) sharing 19 virtual pins, a 4×4 byte bridge and a
host SPI register file/loader (`src/pe_top.v`), wrapped as
`tt_um_protoemu` (`src/project.v`). Protocols are 64-word programs
(`programs/*.asm`) assembled by `tools/asm.py`; `tools/golden.py` is the
cycle-accurate reference model; `verif/engine` and `verif/top` are the cocotb
co-simulation suites; `fpga/` is a Z7-Lite bench vehicle; the harden is
LibreLane in a container.

Three configurations exist in the documents on purpose (2-engine flop record,
3-engine SRAM tree, 4-engine estimate). The tree builds the **3-engine SRAM**
variant; `docs/INDEX.md` §"Which configuration are you reading about?" is
authoritative.

## 2. Verified on this machine (branch `nix`)

| Check | Command | Result |
|---|---|---|
| Assembly | `make asm` | 24/24 programs |
| Engine co-sim, Icarus | `make engine` | **25/25 PASS** |
| Engine co-sim, Verilator | `make engine SIM=verilator` | **25/25 PASS** |
| Chip top, Icarus | `make top` | **22/22 PASS** |
| Chip top, Verilator | `make top SIM=verilator` | **22/22 PASS** (2.5× faster than Icarus) |
| Chip emulation, one program | `make emu PROG=uart_tx PUSH=A7,53` | frames `[0xA7, 0x53]` decoded off vpin 8 |
| Chip emulation, whole system | `make emu SYS=systems/spi_uart_bridge.sys HOST=5A,A5,00 LOOPBACK=1` | TX `[0x5A,0xA5,0x00]`, `HOST_RX` `[0x5A,0xA5,0x00]` |
| FPGA self-test build (simulated) | `make board` | `BOARD_SELFTEST_OK` |
| TT repository gate | `make -C test` | **2/2 PASS** (was: could not compile) |
| RTL lint | `make lint` | no errors, warnings only |
| Generic synthesis | `make synth` | elaborates; cell count in output |
| Mutants (Week-2 + Week-3) | `make mutants` | 4 + 18 killed; per-mutant logs in `build/logs/mutant_*.log`, `w3_mutant_*.log` |

Not run here, and why: the harden/GL/precheck chain (§4), SDF/PLS, and the
synthesised-cell probe against the real IHP liberty (`tools/w1_build.sh
--synth`), which needs the PDK.

## 3. Defects found and fixed on this branch

| # | Defect | Effect | Fix |
|---|---|---|---|
| T1 | `verif/*/Makefile` used `COMPILE_ARGS := --timing` in the Verilator branch | the `:=` dropped `-DPE_SRAM_BEHAV`, so Verilator tried to instantiate the PDK SRAM macro (`RM_IHPSG13_2P_64x32_c2`) and both Verilator suites failed at elaboration | `+=` in both suites; the suites are green on both simulators again |
| T2 | `test/tb.v` instantiated `tt_um_protoemu_smoke`, a module that no longer exists, and `test/Makefile` listed only `project.v` | the repository gate (`make -C test`, and the `test` GitHub workflow) could not compile — a stale template bench pointing at the Week-1 smoke design | `test/tb.v` retargeted at `tt_um_protoemu`; `test/Makefile` lists every `info.yaml` source file and defines `PE_SRAM_BEHAV`; `test/test.py` drives the real host SPI and checks the ID + control/route registers |
| T3 | `env.sh` hard-coded `~/asic/protoemu`, unconditionally sourced `~/ttsetup/venv`, and `~/tools/oss-cad-suite` | every entry point failed on any machine that is not the WSL layout; no way to run the suites from this checkout | `env.sh` derives the repo root from its own path (`PROTOEMU_REPO` overrides), activates the venv only if it exists, prepends OSS CAD Suite only if present; the nine scripts that re-`cd`ed to the hard-coded path now use the same variable |
| T4 | `tools/verify_w1w2.sh` and `tools/w3_build.sh` treated "no PDK" as a failed synthesis probe | a machine that runs only the RTL loop could never report green, and the reason was a yosys log rather than a sentence | the probe prints `SYNTH_PROBE_SKIPPED_NO_PDK`; the drivers report `Synth SKIPPED (no PDK)` and keep it out of the pass/fail verdict |
| T5 | `programs/*.asm` count (24) vs the number quoted while writing this setup (22) | docs drift | corrected in `SETUP_NIX.md` |

## 4. What a fresh clone still cannot do (not a nix problem)

These are missing *inputs*, not missing tooling. `SETUP_NIX.md` §6 lists the
commands.

| Missing | Needed by | Notes |
|---|---|---|
| PDK `ihp-sg13cmos5l` at `~/ttsetup/pdk` | harden, GL cell models, precheck, the IHP-liberty synth probe | multi-GB, fetched by the TT tool / `ciel` on first use |
| `tt/` (Tiny Tapeout support tools) | `run_harden.sh`, `run_gl_test.sh`, `run_precheck.sh`, `run_config.sh` | **cloned on this machine** (`git clone --depth 1 …/tt-support-tools tt`, gitignored) |
| a venv with `librelane==3.1.0.dev8` | `tt/tt_tool.py --create-user-config`, via the local `tt/librelane_utils.py` (which imports `klayout`) | `nix develop .#flow` has the tools, not that Python package |
| `runs/wokwi/final/nl/<top>.nl.v` | `run_gl_test.sh` | produced by a completed harden |
| `harden_artifacts/` | cited by `W4_PROGRESS.md` and `INDEX.md` | not in the tree; produced by a harden (`runs/` is gitignored) |
| Vivado + a bitstream | `fpga/build.tcl` | optional: `make board` covers the self-test logic in sim |
| `cocotbext-{spi,uart,i2c}` | the optional third-party-VIP path in `EXTERNAL_CROSSCHECK.md` | not in nixpkgs; install into a uv venv |

So the RTL→co-sim→check loop is complete and hermetic; the ASIC sign-off
chain is reproducible only after one harden on the same machine.

**Read `docs/DRT_CONVERGENCE.md` before assuming a harden produces a GDS.**
As of 2026-12-14 the SRAM variant this tree instantiates is *plateaued*, not
slow: DRT stalls at ~2,300 violations (98.2 % Metal4 shorts against `VPWR`),
iteration 64 extrapolates to 2,200–2,600, `47-checker-trdrc` fails and no GDS
is written. More iterations are not the fix, and one experiment (D4+D3) was
run and made it worse (23,738 at iteration 2). The signed-off record
(`9b9062f`) is the **2-engine flop variant**, not this one. A harden today
therefore costs 2–4 h *to a verdict* — a routing experiment, not a deliverable.
None of the routing experiments change the netlist, so RTL work and routing
work can be scheduled together.

## 5. Documentation inconsistencies worth knowing

| Where | Says | Reality |
|---|---|---|
| `fpga/build.tcl` header | "Vivado 2024.1 batch build for the **A7-Lite**", "self-test needs only **J19/M18/N18**" | the board is a **Z7-Lite** (`XC7Z010-1CLG400C`), and `z7010_selftest.xdc` uses `N18`/`P15`/`U12`; `fpga/README.md` documents the A7-Lite correction itself. The header comment is stale, the constraints are right |
| `test/README.md`, `docs/SETUP.md` §3 | `test/` is the template's cocotb bench | it was the *old smoke design's* bench; retargeted here (T2) |
| `docs/LIMITATIONS.md` | "two engines, no third engine" | true of the 2-engine harden of record; the tree instantiates `u_e2` (SRAM variant). `INDEX.md` explains this — read it before quoting |
| `test/requirements.txt` | `pytest==8.4.2` | nixpkgs ships 9.1.1; cocotb 2.1.0 is unaffected (nothing imports pytest directly) |
| `fix_klayout_*.sh` (8 scripts at the root) | workarounds for a deb-extracted KLayout on WSL | unnecessary on nix: `nix develop .#flow` provides `klayout` 0.30.13, the version the precheck pin (`>=0.30.8,<0.31`) accepts. The shell was evaluated, not exercised, here |
| `.devcontainer/` | Ubuntu 24.04 + pip LibreLane | superseded by `flake.nix` for this host; kept for GitHub Codespaces users |

## 5.1 Findings from the two read-only reviews, and what was done

An independent roast and a code review of the branch were run after the
first commit. Everything below was reproduced before changing anything.

| # | Finding | Action |
|---|---|---|
| R1 | `test_emu.py` `_mask_for` returned the *value* where the caller needed a *mask*, so a `0` level could not clear a line: `EMU_DRIVE` never produced a start bit | fixed (mask + value); verified: driving `3C,C3` on vpin 3 now reaches `HOST_RX` as `0x3C,0xC3` |
| R2 | the synthesis probes read `pe_engine.v` without `pe_sram_64x32.v` or `-DPE_SRAM_BEHAV`, so they could only pass on a machine *without* the PDK | fixed in `w1_build.sh` and `w3_build.sh` |
| R3 | `w2_mutants.sh`/`w3_mutants.sh` passed `COCOTB_TEST_MODULES=test_usb` as an environment prefix, which the Makefile's own assignment overrides — so each mutant ran all 25 tests, not the 5 it targets | passed as a command-line assignment; the USB mutant now runs `TESTS=5` (5× faster) and the "which test kills it" claim is real |
| R4 | `w3_mutants.sh` had no restore trap; an interrupt left mutated RTL in `src/` | trap + pre-run snapshot + byte-compare restore check in both mutant scripts |
| R5 | a missing `results.xml` was scored as a *kill*, and there was no green baseline — a broken environment would report `ALL_MUTANTS_KILLED` | baseline run first; 99 = `MUTANT ERROR`, never a kill |
| R6 | `make synth` piped yosys into `tail`, so its exit status was `tail`'s: it could not fail, and printed no count | writes `build/synth.log`, fails on yosys rc, prints the cell count (54472 today) |
| R7 | `make w3` had no `asm` prerequisite while the chip-top suite loads programs `w3_build.sh` does not assemble | `w3: asm` |
| R8 | test modules were a hard-coded list, so a new `test_*.py` was silently never run | discovered from `test_*.py` (excluding `test_emu` at the top) |
| R9 | `make emu` forced `BP=16` on every engine and reported the program's `521` as the bit period | per-pin effective BP, `bp_forced` in the report, `BP=` empty means "native" |
| R10 | `.sys` `pin_class` (open-drain) was never written to `PIN_CLASS` (0x0C) | applied from the manifest |
| R11 | `EMU_DRIVE`/`EXT_IN`/`EXT_UIO`/`ARGS` documented but not forwarded by the Makefile | forwarded |
| R12 | `nix/vivado.nix` named the wrapper `vivado-fhs`, so the documented `result/bin/vivado` did not exist | `name = "vivado"` |
| R13 | the verdict block was not `tee`'d into the log, so `build/logs/verify_w3.log` ended at the last section with no result | verdict wrapped in `tee -a`; `ALL GREEN (synthesis skipped: no PDK)` when applicable |
| R14 | `$(PWD)` in the suites does not follow `make -C`, so `make -C test` compiled the wrong tree | `$(CURDIR)` in `test/`, `verif/engine`, `verif/top`; `make -C test` now works |
| R16 | concurrent runs share one `sim_build`/`results.xml`, and one run deletes the other's verdict | `tools/with_lock.sh` flock in every caller (make targets, `w1_build`, `verify_w1w2`, mutant scripts, `w3_build`, `wave.sh`), and `make emu` |
| R17 | CI installed cocotb + iverilog and ran only the two-register gate — the design's suites never ran in CI | `test.yaml` now runs `make asm && make smoke` |
| R18 | 21 line-code helpers existed in up to three copies each, and **two different NRZI decoders shared the name `nrzi_decode_dpll`** (one segment-anchored, one re-arming counter: they disagree, 1 vs 2 ones for a held segment) | all models moved to `tools/linecode.py`, still cocotb-free and RTL-free (the F9 independence rule survives the move); the two decoders kept separate as `nrzi_decode_segment` / `nrzi_decode_counter`; dead `nrzi_decode_levels` deleted; `tools/linecode_selftest.py` pins the 8N1 `+2`, the 8N1-vs-8N2 asymmetry and the segment-vs-counter divergence |
| R15 | tool version was unchecked; under cocotb 1.x the module/filter variables are ignored and every test runs | `check-tools` greps the installed `Makefile.inc` for `COCOTB_TEST_MODULES` (a version *string* check is unreliable: this packaging reports `0.0.0`) |

Known and not addressed (deliberately, they are structural):

- the root-level WSL/KLayout archaeology (8 `fix_klayout_*.sh`, `wsl_setup.sh`,
  `sync_wsl.sh`, `.devcontainer/`) is still in place; on nix it is dead weight.
  `sync_wsl.sh` remains a no-op unless `/mnt/d` exists.
- `tools/asm.py` now refuses a program longer than the 64-word store, but
  nothing checks the per-engine FIFO depth or the 19-pin map at assembly time.

## 6. Where the development loop stands after this pass

- `nix develop` (or `direnv allow`) → cocotb **2.1.0** (the pinned version),
  iverilog 13, verilator 5.054, yosys 0.71, gtkwave, surfer, sigrok-cli,
  verible, ccache. No venv, no OSS CAD Suite, no fixed clone path.
- `make` facade: `engine`/`top` (co-sim), `one` (single test), `emu`
  (whole-chip bench on a `.sys`), `board`, `lint`, `synth`, `mutants`, `w3`,
  `verify`, `wave`, `clean`.
- The chip is emulated locally *including its host interface* (`make emu`),
  and the FPGA build is emulated locally (`make board`) — the two things
  hardware would otherwise be needed for.
- Still hardware/flow-bound: bitstream (Vivado), GDS/STA/GL/precheck (PDK +
  `tt/` + a harden), and SDF/PLS (descoped in `run_pls_test.sh` anyway).
