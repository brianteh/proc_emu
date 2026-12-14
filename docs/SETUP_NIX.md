# Setup — Nix / NixOS

> 2026-12-13. For a NixOS (or any machine with flakes) host. Everything the
> repository needs to *develop and verify* comes from `flake.nix`; the ASIC
> flow and Vivado are the two things that still come from outside, and both
> are covered below. Shared facts: `docs/SETUP.md`. Verification
> architecture: `docs/VERIFICATION.md`.

Why this guide exists: the WSL/Linux guides assume one hand-built layout
(`~/tools/oss-cad-suite`, `~/ttsetup/venv`, a clone at `~/asic/protoemu`,
Docker Desktop). On NixOS none of that holds — and none of it is needed for
the RTL loop. `flake.nix` provides the simulators, cocotb and the waveform
tools at the exact versions the suites were written against, and `env.sh` now
derives the repo root from its own location, so a checkout anywhere works.

## 1. Quick start

```bash
cd /path/to/proc_emu
direnv allow            # once; .envrc runs `use flake`
# or, without direnv:
nix develop
```

You are now in the dev shell: `iverilog`, `verilator`, `yosys`, `gtkwave`,
`surfer`, `sigrok-cli`, `verible` and a Python with **cocotb 2.1.0** on
`PATH`, plus `PROTOEMU_REPO` exported. `env.sh` still works and is what the
shell script suites source; under nix it only sets the PDK paths, because
there is no venv to activate and no OSS CAD Suite to prepend.

```bash
make help               # the fast loop
make engine             # assemble + one-engine co-simulation  (Icarus)
make top                # assemble + whole-chip suite           (Icarus)
make test               # both
```

## 2. What the shell pins

| Tool | Version | Used for |
|---|---|---|
| `python3` + `cocotb` | 3.14 / **2.1.0** | the suites (`test/requirements.txt` pins 2.1.0) |
| `pytest` | 9.1.1 | cocotb's runner |
| `iverilog` | 13.0 | the primary simulator |
| `verilator` | 5.054 | the second simulator (`SIM=verilator`) |
| `yosys` | 0.71 | synthesis probes |
| `gtkwave` (+ `fst2vcd`) | 3.3.128 | FST viewing, `tools/fst_to_vcd.py` |
| `surfer` | 0.7.0 | long-trace viewer (faster than GTKWave) |
| `sigrok-cli` | 0.8.x | external decode of dumps (`EXTERNAL_CROSSCHECK.md`) |
| `verible` | 0.0.4298 | Verilog formatting/lint (advisory) |

`pytest` is one major version ahead of `test/requirements.txt`; cocotb 2.1.0
does not care, and nothing in the tree imports pytest directly.

## 3. The fast loop

| Target | What it does | Order of magnitude |
|---|---|---|
| `make asm` | assemble all 24 `programs/*.asm` into `build/` | ~1 s |
| `make engine` | one engine + sync, co-sim vs `tools/golden.py`, Icarus | ~1–2 min |
| `make engine SIM=verilator` | same suite, Verilator | ~1–2 min |
| `make top` | whole chip: host SPI, loader, 3 engines, bridge | ~2–4 min |
| `make one MODULE=test_top TEST=test_uart_tx_from_engine_fifo` | one test, one module | seconds after build |
| `make lint` | `verilator --lint-only -Wall` on the RTL | ~5 s |
| `make synth` | yosys elaboration + generic cell count | ~20 s |
| `make emu …` | scripted chip emulation (below) | seconds |
| `make board` | FPGA self-test build, simulated | ~10 s |
| `make wave CASE=uart_tx` | FST for one case (`build/waves/`) | ~1 min |
| `make mutants` | the planted-defect suites | minutes |
| `make verify` / `make w3` | the Week-1/2 and Week-3 one-command builds | minutes |
| `make clean` | drop `build/` and every `sim_build/` | — |

`make one` is the recursion knob: it rebuilds the design and runs only the
named test, so an agent iterating on one program does not pay for the other
16.

Editing the RTL and re-running is the only slow step (~20 s per
`verilator`/`iverilog` compile); there is no incremental elaboration cache in
either simulator, so batch your RTL edits rather than your test runs.

## 4. Local chip emulation — `make emu`

`verif/top/test_emu.py` loads a system into the **whole chip model** (the
same `tt_um_protoemu` the flow hardens), drives the real host SPI port,
optionally jumpers a line back on itself, runs N cycles and reports what
appeared on the 19 virtual pins as JSON. It never asserts, so it is a bench,
not a proof — the proofs stay in `verif/`.

```bash
# one program on engine 0, push two bytes into its TX FIFO, decode the wire
make emu PROG=uart_tx PUSH=A7,53 BP=16

# a whole system: host SPI -> E0 UART TX -> wire -> E1 UART RX -> host SPI
make emu SYS=systems/spi_uart_bridge.sys HOST=5A,A5,00 LOOPBACK=1 BP=16

# drive 8N1 bytes onto a receive pin instead of loopback (BP >= 32, see below)
make emu SYS=systems/spi_uart_bridge.sys DRIVE=3,3C,C3 BP=64

# make the bench a check: fail unless the decoded frames match
make emu PROG=uart_tx PUSH=A7,53 EXPECT_FRAMES=A7,53
```

| Variable | Meaning |
|---|---|
| `SYS=` | a `.sys` manifest (`systems/*.sys`); assembles and loads every engine, applies the `.bridge` routes |
| `PROG=` / `ENG=` | one program stem and engine index |
| `BP=` | bit period in clk cycles for every engine (default 16); `BP=` empty uses each program's own `.bit_period` |
| `HOST=` | bytes for `HOST_TX`; needs a `.bridge 3 <dst>` route |
| `PUSH=` | bytes for the engine TX FIFO (`reg base+0x9`) |
| `DRIVE=<vpin>,<hex>…` | inject 8N1 frames on a vpin (0–12) |
| `LOOPBACK=1` | jumper vpin 8 (`uio[3]`) to vpin 3 (`ui_in[6]`) |
| `CYCLES=` | cycles after start (default `70 × BP`) |
| `EXPECT_FRAMES=` | decoded TX bytes must equal this list, or the run fails |
| `EXT_IN=` / `EXT_UIO=` | override the idle pull-up masks (hex) |
| `EMU_OUT=` | also write the report JSON here |
| `OUT=` | also write the report JSON here |

The report carries `verdict` (`observed-only` unless `EXPECT_FRAMES` was
given), `warnings` (e.g. a TX pin with no edges — the usual "engine idle,
halted or mis-mapped"), `tx_frames` (decoded 8N1 per TX pin), `host_rx`,
per-pin transition counts and every engine's pin map.

**`DRIVE` needs `BP >= 32`.** The receive path samples through `pe_sync`'s
2–3 cycle latency, which at small bit periods is most of a bit: at `BP=16`
`0x3C` arrives as `0x9E`, at `BP=64` it is correct — the chip-top suite drives
receive lines at `BP=64` for exactly this reason. The bench warns when a
driven pin is below that. The same run leaves
`verif/top/tb_top.fst` for `surfer`/`gtkwave`.

Byte lists are hex (`A7,53,00`, `0xA7` also accepted).

## 5. Local board emulation — `make board`

`fpga/z7010_tb_selftest.v` is the **3-pin Z7-Lite self-test build** with the
on-chip host SPI master: it reads the ID register, writes and reads back
engine 0's `IN_MAP`, and writes/reads `BIT_PERIOD`. On the board that is
LED1 (heartbeat) and LED2 (steady = pass). Here it is one `vvp` run, so the
board bench — wrapper, reset, clock, host SPI, register file, engine
load/read path — is testable without Vivado or hardware.

```bash
make board            # -> BOARD_SELFTEST_OK
make board ARGS=--debug   # per-cycle stage trace
```

`fpga/host_spi.py --transport dry …` prints the same host transactions the
Pico/FT232H transports would send, so the PC-side framing is exercisable
with no wiring.

## 6. The ASIC flow (only for `src/` or `src/config.json` changes)

The flow is the one part nix does not package at the pinned version
(`nixpkgs` has `librelane` 3.0.17 and `ihp-sg13cmos5l` work needs
**3.1.0.dev8**). Two paths, both fine:

**A. LibreLane's own container (recommended, matches CI).** Docker is
already on this host:

```bash
docker pull ghcr.io/librelane/librelane:3.1.0.dev8   # once, ~GBs
nix develop .#flow                                   # + klayout/openroad/magic/netgen/uv
bash run_rtl_test.sh                                 # must be green first
bash run_harden.sh                                   # hours
```

**B. A pinned venv on the host** (what `docs/SETUP_LINUX.md` §5 does).
Use **Python 3.12**: `tt/requirements.txt` was pip-compiled for 3.13 and
several pins have no 3.14 wheels. Verified on this host:

```bash
uv venv --python 3.12 ~/ttsetup/venv
uv pip install --python ~/ttsetup/venv/bin/python \
    -r tt/requirements.txt "librelane==3.1.0.dev8"
```

`env.sh` activates `~/ttsetup/venv` automatically when it exists, so both
paths keep working without edits. The venv is needed even under path A:
`run_harden.sh` starts with `tt_tool.py --create-user-config`, which imports
`tt/librelane_utils.py` (via `klayout`) and resolves the flow version, so
`librelane` must be importable *outside* the container even when the harden
itself runs in one.

### The PDK (one time, ~GBs, pinned commit)

`env.sh` points `CIEL_PDK_ROOT` at the version dir the tt-gds-action
precheck uses (commit `e73adb40`), and ciel stores by commit hash, so fetch
**that** commit or the paths will not resolve:

```bash
~/ttsetup/venv/bin/ciel fetch --pdk ihp-sg13cmos5l \
    --pdk-root "$HOME/ttsetup/pdk" e73adb4045731ddec21634146d536380057f6a26
```

`ciel fetch` installs without enabling; nothing needs `ciel enable`. The
SRAM macro this variant instantiates is inside that tree
(`libs.ref/sg13cmos5l_sram`), which is why a PDK fetched for a non-SRAM
project is not enough.

### Verify before you spend hours

```bash
make flow-check        # -> FLOW_READY, or names exactly what is absent
make flow-check JSON=1 # {"ok": true, "checks": [...]}
```

It checks the four things that otherwise fail *late*: the venv's
`librelane` version (must equal `LIBRELANE_TAG`), the PDK **and** the SRAM
`.lib` under `CIEL_PDK_ROOT`, the container runtime plus the pinned image,
and (informational only) the native tools for the `ENGINE=podman` path.

### Measured on this host (nixos 26.11, Ryzen 7 5800H, 15 GB)

Reference numbers, so a run that disagrees is a run to investigate:

| Command | Result |
|---|---|
| `nix develop .#flow` | openroad 26Q3, yosys 0.71, klayout 0.30.14, magic 8.3.703, netgen 6.2.2605, uv 0.13.10 |
| `ciel fetch …` | 1.0 GB at `~/ttsetup/pdk/ciel/ihp-sg13/versions/e73adb40…/` |
| `docker run --rm ghcr.io/librelane/librelane:3.1.0.dev8 …` | LibreLane **v3.1.0.dev8** (7.6 GB image) with openroad 26Q4, yosys 0.70+plugins, klayout 0.30.13, magic 8.3.706, netgen 1.5.331, iverilog 13.0 — these are the versions the harden actually uses; the `.#flow` shell is for inspection and for `ENGINE=podman`-less runs |
| `make verify` | engine 25/25 Icarus, 25/25 Verilator, 4 mutants killed, `SYNTH_PROBE_OK` — **recorded before the protocol batch; the engine suite is 41 and the mutant set 22 today** — `pe_engine` **271,624 µm²** (49.74 % sequential) |
| `make synth PDK=1` | `tt_um_protoemu` **860,889 µm²** (50.66 % sequential), IHP slow corner, SRAM behavioural |

`make synth PDK=1` maps to the PDK's standard cells instead of generic ones —
a sanity check that the RTL maps at all, **not** an area prediction:

- `PE_SRAM_BEHAV` turns the 64×32 macro into flops, so this is the
  *flop-store* configuration, and the macro's real area (3 × 52,621 µm²) plus
  its Metal4 obstruction (`docs/DRT_CONVERGENCE.md`) are absent.
- Plain `yosys synth` + `abc` is also **~30 % optimistic**: LibreLane's own
  synthesis of the same 3-engine flop store is **1,226,966 µm²**
  (`docs/SRAM_VARIANT.md`), against 860,889 µm² here — buffering, upsizing and
  the flow's abc script are what the difference buys.
- The harden record for *this* tree (3 engines, SRAM) is **604,531 µm²** =
  446,668 logic + 157,863 macro, which is neither number below.

So: 271 k / 861 k answer "did it map, and roughly how big" — do not compare
them to 604 k, and do not conclude a fourth engine fits (or doesn't) from them.

### What the flow still needs from outside the tree

A fresh clone **cannot** run `run_harden.sh`, `run_gl_test.sh`,
`run_precheck.sh` or `run_pls_test.sh`. This is not a nix problem — those
scripts depend on files that are not in the repository:

| Missing | Needed by | How to get it |
|---|---|---|
| `tt/` (Tiny Tapeout support tools) | all four scripts, `run_harden.sh` first thing | `git clone https://github.com/TinyTapeout/tt-support-tools tt` |
| PDK `ihp-sg13cmos5l` at `~/ttsetup/pdk` | harden, GL cell models, precheck | `ciel fetch` the pinned commit (§6 above), ~GBs |
| `runs/wokwi/final/nl/<top>.nl.v` | `run_gl_test.sh` (gate level) | produced by a completed harden |
| `harden_artifacts/` | cited by `W4_PROGRESS.md` / `INDEX.md` | produced by a completed harden (`runs/` is gitignored) |

So the GL/PLS/precheck stages are reproducible only *after* one harden on the
same machine. Nothing in the RTL loop depends on any of it.

## 7. Vivado (only for the FPGA bitstream)

`fpga/build.tcl` targets `xc7z010clg400-1` (Z7-Lite). Vivado is not
installed and not packaged in nixpkgs; the build is optional and the board
bench above already covers the logic. To produce a bitstream:

1. **Get the installer.** AMD account required. Vivado ML **Standard**
   2024.1 (or 2023.2 — `build.tcl` is plain Tcl and part-agnostic for
   7-series), Linux self-extracting `.bin`. ML Standard is free for
   Zynq-7000; no licence file is needed for the 7010 (WebPACK part).
   Expect ~20 GB installed, ~15 GB of installer/download.
2. **Install into an FHS.** Vivado's binaries assume
   `/lib64/ld-linux-x86-64.so.2` and a normal FHS layout, which NixOS does
   not have. `nix/vivado.nix` is a `buildFHSEnv` wrapper:

   ```bash
   mkdir -p ~/opt && cd ~/opt
   chmod +x Xilinx_Unified_2024.1_*_Lin64.bin
   nix-build /path/to/proc_emu/nix/vivado.nix \
       --argstr vivadoDir "$PWD/Xilinx/Vivado/2024.1" -o vivado-fhs
   # install first, inside the same FHS if the installer itself misbehaves:
   #   nix-shell -p pkgs.buildFHSEnv ...  (see nix/vivado.nix header)
   ./vivado-fhs/bin/vivado -mode batch -source fpga/build.tcl
   ```

   The wrapper points at `VIVADO_DIR` (default
   `/opt/Xilinx/Vivado/2024.1`); set it to wherever the installer landed
   (the AMD installer's default is `~/Xilinx`).
3. **Run the builds.**

   ```bash
   ./vivado-fhs/bin/vivado -mode batch -source fpga/build.tcl              # self-test, 3 pins
   ./vivado-fhs/bin/vivado -mode batch -source fpga/build.tcl -tclargs full # 24-pin header bench
   ```

   Reports and bitstreams land in `fpga/build/`.

Vivado on NixOS is the one item here that was not exercised on this machine
(no installer present); the wrapper is written to the standard FHS recipe.
If you would rather not install it at all, the two useful checks on this host
are `make board` (self-test logic) and `fish`/`python fpga/host_spi.py
--transport dry` (host framing); only the bitstream needs Vivado.

## 8. What was verified here (2026-12-13, NixOS 26.11, x86_64)

| Check | Result |
|---|---|
| `make asm` | 24/24 programs |
| `make engine` (Icarus) | **25/25 PASS** |
| `make engine SIM=verilator` | **25/25 PASS** |
| `make top` (Icarus) | **22/22 PASS** |
| `make top SIM=verilator` | **22/22 PASS** — 23.5 s sim time vs 58.2 s on Icarus |
| `make board` | `BOARD_SELFTEST_OK` |
| `make emu … DRIVE=3,3C,C3 BP=64` | `host_rx` `[0x3C,0xC3]` through the bridge |
| `make synth` | prints `54472 cells` (generic, no PDK); fails loudly on a yosys error |
| `make emu PROG=uart_tx PUSH=A7,53` | frames `[0xA7, 0x53]` on vpin 8 |
| `make emu SYS=systems/spi_uart_bridge.sys HOST=5A,A5,00 LOOPBACK=1` | TX `[0x5A,0xA5,0x00]`, `HOST_RX` `[0x5A,0xA5,0x00]` |
| `make -C test` (TT repository gate) | **2/2 PASS** — it could not compile before this branch |
| `make lint` | no errors, warnings only |
| `make synth` | generic (no PDK) elaboration + cell count |
| `make w3` (both sims, mutants, sysgen) | see `build/logs/verify_w3.log` |

The exact test totals move between records (`docs/INDEX.md` §"Which
configuration"); quote the count the run prints.

## 9. Traps specific to nix

| Symptom | Cause / fix |
|---|---|
| `git tree is dirty` on every `nix develop` | flake inputs are evaluated from the git tree; `git add` new files, or accept the warning |
| `nix develop` is slow the first time | one-time substitution of the shell closure (~1 GB with `surfer`); afterwards it is a symlink |
| `cocotb-config: command not found` | you are not in the shell (or `env.sh` prepended a non-nix venv — check `which python3`) |
| A second run seems to hang | it is waiting on `.locks/verif-<suite>.lock`: suite runs are serialized on purpose (shared `sim_build`/`results.xml`). `LOCK_WAIT=<seconds>` bounds the wait |
| Two cocotb versions | `~/ttsetup/venv` still on `PATH`: `PROTOEMU_SKIP_VENV=1 source env.sh`, or leave the shell and re-enter |
| `iverilog` warnings differ from CI | CI uses `apt` iverilog 11/12, nix has 13.0; the suites run on both here |
| `klayout` will not start | on nix use `nix develop .#flow` (KLayout 0.30.13, inside the precheck's pin); the `fix_klayout_*.sh` scripts are for the WSL deb-extracted binary and are not needed |
| `docker: permission denied` | NixOS: add the user to `docker` group, then re-login |
| `run_harden.sh: tt/tt_tool.py: No such file` | see §6: the support tools are not vendored |

## 10. Verify

```bash
nix develop -c make asm && nix develop -c make engine
nix develop -c make top
nix develop -c make board          # BOARD_SELFTEST_OK
nix develop -c make verify         # Week-1/2 one-command re-verification
```
