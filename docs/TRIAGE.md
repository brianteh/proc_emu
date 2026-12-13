# Triage — what this tree is, what works, what was broken

> 2026-12-13. First pass on a NixOS host, branch `nix`. Every claim below was
> run on this machine unless marked otherwise. Numbers move between records —
> this page quotes the run it saw, not the week documents.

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
| Mutants (Week-2 + Week-3) | `make mutants` | see `build/logs/verify_w3.log` |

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
| a venv with `librelane==3.1.0.dev8` | `tt/tt_tool.py` (it imports `librelane_utils`) | `nix develop .#flow` has the tools, not that Python package |
| `runs/wokwi/final/nl/<top>.nl.v` | `run_gl_test.sh` | produced by a completed harden |
| `harden_artifacts/` | cited by `W4_PROGRESS.md` and `INDEX.md` | not in the tree; produced by a harden (`runs/` is gitignored) |
| Vivado + a bitstream | `fpga/build.tcl` | optional: `make board` covers the self-test logic in sim |
| `cocotbext-{spi,uart,i2c}` | the optional third-party-VIP path in `EXTERNAL_CROSSCHECK.md` | not in nixpkgs; install into a uv venv |

So the RTL→co-sim→check loop is complete and hermetic; the ASIC sign-off
chain is reproducible only after one harden on the same machine.

## 5. Documentation inconsistencies worth knowing

| Where | Says | Reality |
|---|---|---|
| `fpga/build.tcl` header | "Vivado 2024.1 batch build for the **A7-Lite**", "self-test needs only **J19/M18/N18**" | the board is a **Z7-Lite** (`XC7Z010-1CLG400C`), and `z7010_selftest.xdc` uses `N18`/`P15`/`U12`; `fpga/README.md` documents the A7-Lite correction itself. The header comment is stale, the constraints are right |
| `test/README.md`, `docs/SETUP.md` §3 | `test/` is the template's cocotb bench | it was the *old smoke design's* bench; retargeted here (T2) |
| `docs/LIMITATIONS.md` | "two engines, no third engine" | true of the 2-engine harden of record; the tree instantiates `u_e2` (SRAM variant). `INDEX.md` explains this — read it before quoting |
| `test/requirements.txt` | `pytest==8.4.2` | nixpkgs ships 9.1.1; cocotb 2.1.0 is unaffected (nothing imports pytest directly) |
| `fix_klayout_*.sh` (9 scripts at the root) | workarounds for a deb-extracted KLayout on WSL | unnecessary on nix: `nix develop .#flow` provides `klayout` 0.30.13, the version the precheck pin (`>=0.30.8,<0.31`) accepts. The shell was evaluated, not exercised, here |
| `.devcontainer/` | Ubuntu 24.04 + pip LibreLane | superseded by `flake.nix` for this host; kept for GitHub Codespaces users |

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
