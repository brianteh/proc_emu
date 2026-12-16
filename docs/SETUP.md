# Setup and toolchain — overview

> **Status:** current guide (2026-12-13; updated 2026-12-17 for the current
> three-engine SRAM tree). Pick the guide for your machine, then come back here
> for the shared facts: the directory layout, what to install, the first run,
> and the failures people actually hit. Verification architecture:
> `docs/VERIFICATION.md`. Reading map: `docs/INDEX.md`.

## 1. Pick your platform

| Host | Step-by-step guide | What runs where |
|---|---|---|
| **Windows 10/11** (no Linux/macOS machine) | `SETUP_WINDOWS.md` | flow and simulators in **WSL 2**; editing, dump decoding, Vivado on Windows |
| **Linux** (Ubuntu/Debian/Fedora/Arch) | `SETUP_LINUX.md` | everything natively, one clone |
| macOS | — | **untested.** The simulators and LibreLane are Linux tools; Docker Desktop + Homebrew may work, but nothing here was validated on it. Use a Linux VM or a Linux machine for the flow. |

Both guides end in the same layout, so the commands below are identical
afterwards.

## 2. The layout every script assumes

| Path | Role | Set by |
|---|---|---|
| `~/asic/protoemu` | working copy where every script runs (`cd`s here) | `sync_wsl.sh` (Windows) or your clone (Linux) |
| `~/ttsetup/venv` | Python venv, activated by `env.sh` | you |
| `~/ttsetup/pdk` | IHP PDK (`PDK_ROOT`, pinned `CIEL_PDK_ROOT`) | the TT tool |
| `~/tools/oss-cad-suite/bin` | `iverilog`, `verilator`, `yosys`, `gtkwave` | you |
| `ghcr.io/librelane/librelane:3.1.0.dev8` | the harden image | Docker/podman |

`env.sh` is the single place these are defined; source it (every script does)
and do not duplicate the paths elsewhere.

The CIEL version is pinned (`…/versions/e73adb4045731ddec21634146d536380057f6a26`):
`CIEL_PDK_ROOT` must point at that exact directory or the synthesis probe and
the gate-level sim will not find their liberty files. On this workspace the
PDK (3.1 GB) is installed at that path in WSL Ubuntu-22.04 (the earlier Kali
distro also had it — see §9), so the synth probe runs natively; otherwise it is
fetched by the TT tool on first use.

`sync_wsl.sh` mirrors a Windows checkout into `~/asic/protoemu` with
`rsync --delete`. On native Linux there is no `/mnt/d`, so it exits 0 and the
clone itself is the working copy; set `PROTOEMU_SRC` only if you keep a Windows
mirror as well.

## 3. What you need

| Tool | Used for | Required? |
|---|---|---|
| git, Python 3.10+ | repo, assembler, golden model, cocotb | yes |
| OSS CAD Suite (`iverilog`, `verilator`, `yosys`, `sby`, `z3`, `gtkwave`) | cocotb suites, SymbiYosys formal proofs, lint, waveforms | yes (distro packages work but drift; `sby`/z3 come from OSS CAD Suite) |
| cocotb 2.1.0 + pytest | the suites | yes — `verif/requirements.txt` |
| Rust toolchain (`rustc`, `cargo`, in `~/.cargo/bin`) + `g++`/`make` | rustdv 0.3 UVM-analog testbench (`run_rustdv.sh`) and Marlin 0.21.1 stress layer (`run_marlin_stress.sh`) | optional for general RTL work, required for those layers |
| LibreLane + PDK + Docker/podman | harden, GL sim, precheck | only for `src/` changes |
| sigrok-cli | external decode of UART/SPI/I²C dumps | recommended |
| cocotbext-* | third-party VIP peers | optional |
| Vivado | FPGA bench bitstream | optional |

Not needed: a commercial simulator, an IEEE SystemVerilog UVM library, a board,
or a chip. The Rust layers use external frameworks: rustdv 0.3 (UVM-analog
testbench, Icarus VPI) and Marlin 0.21.1 (fast typed Verilator stress layer);
neither is IEEE 1800.2 UVM.

## 4. First run — what "working" looks like

```bash
cd ~/asic/protoemu
source env.sh                  # prints "env ready: PDK=... librelane=..."

bash tools/verify/run_all.sh   # all layers (use --no-mutants --no-synth for quick pass)
bash tools/verify/run_lint.sh
bash tools/verify/run_cocotb.sh all both   # engine + top, Icarus + Verilator
bash tools/verify/run_rustdv.sh            # rustdv 0.3 UVM-analog testbench on Icarus VPI
bash tools/verify/run_marlin_stress.sh     # Marlin 0.21.1 direct-Verilator stress (cargo test --release)
bash tools/verify/run_formal.sh            # 4 SymbiYosys proofs
bash tools/verify/run_mutants.sh           # 6 mutation suites (26 mutants)
bash tools/wave.sh uart_tx                 # build/waves/uart_tx.icarus.fst + GTKWave
python3 tools/fst_to_vcd.py build/waves/uart_tx.icarus.fst
```

| Command | Pass looks like |
|---|---|
| `tools/verify/run_all.sh` | `VERILATOR_LINT_PASS`, `COCOTB PASS ... FAIL=0`, `RUSTDV_TB_ALL_PASS`, `MARLIN_STRESS_ALL_PASS`, `FORMAL_ALL_PASS`, `ALL_MUTATION_SUITES_PASS`, `RESULT: ALL GREEN` |
| `tools/verify/run_cocotb.sh all both` | `engine/icarus 44/44`, `engine/verilator 44/44`, `top/icarus 49/49`, `top/verilator 49/49` |
| `tools/verify/run_rustdv.sh` | `REGRESSION: PASS` in `build/logs/rustdv_tb.log`, `RUSTDV_TB_ALL_PASS` (4/4 components, 85 transactions) |
| `tools/verify/run_marlin_stress.sh` | 5 tests pass; `HOST_STRESS cases=4864 checks=4864`, `MARLIN_STRESS_ALL_PASS` |
| `tools/verify/run_formal.sh` | `FORMAL PASS capture/fifo/config_crc/bridge`, `FORMAL_ALL_PASS` |
| `tools/verify/run_mutants.sh` | every planted defect prints `MUTANT KILLED`; `ALL_MUTATION_SUITES_PASS` |
| `fst_to_vcd.py` | `... (dropped 59 parameter decls, 59 ids)` |

Times: cocotb suites are minutes, mutants a few more, the rustdv build/run and
Marlin release tests a few minutes after crates are cached, formal proofs
seconds, the harden hours.
Legacy Week-1/2/3 commands (`tools/verify_w1w2.sh`, `tools/w3_build.sh`,
`run_rtl_test.sh`) remain for old records; they print historical counts.

## 5. The flow (only when RTL or constraints change)

```bash
bash run_rtl_test.sh        # must be green first
bash run_harden.sh          # LibreLane in Docker; HARDEN_RESUME=1 resumes
bash run_gl_test.sh         # gate level, IHP cell models
bash run_precheck.sh        # KLayout checks, pinned venv
```

Podman instead of Docker Desktop: `ENGINE=podman bash tools/run_sram_harden.sh`.
The image is `ghcr.io/librelane/librelane:3.1.0.dev8`; pull it once.

## 6. Decoding dumps

`sigrok-cli` is a Windows install with its directory on the user `PATH`, or a
distro package (`apt install sigrok-cli`) / AppImage on Linux. `fst2vcd` comes
with GTKWave (WSL package or OSS CAD Suite) and `tools/fst_to_vcd.py` wraps it
because raw `fst2vcd` output contains `$var parameter`, which sigrok rejects.

```bash
python3 tools/fst_to_vcd.py build/waves/uart_tx.icarus.fst
sigrok-cli -i build/waves/uart_tx.icarus.vcd -I vcd --show
```

Decoder commands, channel names and the three clocks: `docs/EXTERNAL_CROSSCHECK.md`.

## 7. Troubleshooting (shared)

| Symptom | Cause / fix |
|---|---|
| `iverilog: command not found` | OSS CAD Suite missing, or `env.sh` not sourced |
| `ModuleNotFoundError: cocotb` | venv not active; `source ~/ttsetup/venv/bin/activate` |
| `ImportError: cannot import name 'BaseClock'` | cocotb 2.x with old `cocotbext-spi`; use `>=0.6.2` or add the shim |
| `cocotb requires Verilator 5.036 or later, but using 4.038` | distro Verilator is too old (Ubuntu 22.04 ships 4.038). Icarus suites still run; for `SIM=verilator` use OSS CAD Suite's `verilator` (5.055 here) |
| `libgpilog.so: undefined reference to __isoc23_strtoul@GLIBC_2.38` | the makefiles picked up OSS CAD Suite's bundled cocotb instead of the venv's. Source `env.sh` (it re-prepends `$VIRTUAL_ENV/bin`) or put the venv first in `PATH` |
| `undefined symbol: XML_SetHashSalt16Bytes` when `vvp` starts | OSS CAD Suite's wrapped `vvp` forces its own libexpat on cocotb's libpython. `env.sh` shims `iverilog`/`vvp` to the distro build; source it |
| `fst2vcd: command not found` | `apt install gtkwave`, or use OSS CAD Suite's copy |
| `env.sh: .../venv/bin/activate: No such file` | venv not created, or `HOME` differs from setup (sudo, container) |
| `cd: .../asic/protoemu: No such file` | clone it there, or run `sync_wsl.sh` on Windows |
| `LD_LIBRARY_PATH`/tool mismatch after an upgrade | re-extract OSS CAD Suite; do not mix distro and Suite binaries |
| `docker: permission denied` | `usermod -aG docker` then a fresh login |
| `sigrok` decodes nothing from a dump | raw `fst2vcd` output; use `tools/fst_to_vcd.py` |
| Scripts fail with `\r` | CRLF checkout; `.gitattributes` pins `eol=lf` — clean re-checkout |

Platform-specific traps (WSL mounts, Docker Desktop wedging, Wayland, disk)
are in `SETUP_WINDOWS.md` §9 and `SETUP_LINUX.md` §9.

## 8. Minimal setup for protocol work

Python, OSS CAD Suite (`iverilog`), cocotb, the repo. No PDK, Docker or
harden:

```bash
cd ~/asic/protoemu && source env.sh
python3 tools/asm.py programs/my_proto.asm -o build/my_proto
cd verif/engine && make SIM=icarus COCOTB_TEST_MODULES=test_mine
```

Keep the new test on `load_and_start` + `CoSim` so all 17 observables are
compared; see `docs/VERIFICATION.md` §11.

## 9. State of this machine (historical note 2026-12-13)

The original setup log recorded Windows tools, a bare WSL Ubuntu and a bare
Kali distro. The active verification environment is now WSL Ubuntu-22.04 with
OSS CAD Suite, cocotb venv, Rust in `~/.cargo/bin`, and the synced
`~/asic/protoemu` working copy; the Kali distro was used for the parallel
hardening flow. Verify your own machine with `which verilator sby cargo
cocotb-config` after `source env.sh`; the original note follows only for
history:

- **Windows**: git, Python 3.14, `sigrok-cli` 0.8.0-git on the user `PATH`;
  no iverilog, no GTKWave.
- **WSL Ubuntu 22.04**: `gtkwave`/`fst2vcd` installed; no iverilog,
  verilator or cocotb, no `~/asic/protoemu` working copy yet.
- **WSL Kali**: bare.

The suites required §3 of `SETUP_WINDOWS.md` at that time; the
decoders already work. On a Linux machine, follow `SETUP_LINUX.md` from §1.
