# Setup and toolchain — overview

> 2026-12-13. Pick the guide for your machine, then come back here for the
> shared facts: the directory layout, what to install, the first run, and the
> failures people actually hit. Verification architecture:
> `docs/VERIFICATION.md`. Reading map: `docs/INDEX.md`.

## 1. Pick your platform

| Host | Step-by-step guide | What runs where |
|---|---|---|
| **Windows 10/11** (no Linux/macOS machine) | `SETUP_WINDOWS.md` | flow and simulators in **WSL 2**; editing, dump decoding, Vivado on Windows |
| **Linux** (Ubuntu/Debian/Fedora/Arch) | `SETUP_LINUX.md` | everything natively, one clone |
| **Nix / NixOS** (any machine with flakes) | `SETUP_NIX.md` | everything natively from `nix develop` (cocotb 2.1.0, iverilog/verilator/yosys at pinned versions, no venv and no OSS CAD Suite); the flow needs a container or a pinned venv; Vivado through an FHS wrapper |
| macOS | — | **untested.** The simulators and LibreLane are Linux tools; Docker Desktop + Homebrew may work, but nothing here was validated on it. Use a Linux VM or a Linux machine for the flow. |

Both guides end in the same layout, so the commands below are identical
afterwards. Nix/`SETUP_NIX.md` is the exception: `flake.nix` supplies the
tools and `env.sh` derives the repo root from its own location, so there is
nothing to install and no fixed clone path. The layout below is what the
flow and the `tt_tool.py` stages expect, not what the RTL loop needs.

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

`sync_wsl.sh` mirrors a Windows checkout into `~/asic/protoemu` with
`rsync --delete`. On native Linux there is no `/mnt/d`, so it exits 0 and the
clone itself is the working copy; set `PROTOEMU_SRC` only if you keep a Windows
mirror as well.

## 3. What you need

| Tool | Used for | Required? |
|---|---|---|
| git, Python 3.10+ | repo, assembler, golden model, cocotb | yes |
| OSS CAD Suite (`iverilog`, `verilator`, `gtkwave`) | the suites, waveforms | yes (distro packages work but drift) |
| cocotb 2.1.0 + pytest | the suites | yes — `test/requirements.txt` |
| LibreLane + PDK + Docker/podman | harden, GL sim, precheck | only for `src/` changes |
| sigrok-cli | external decode of UART/SPI/I²C dumps | recommended |
| cocotbext-* | third-party VIP peers | optional |
| Vivado | FPGA bench bitstream | optional |

Not needed: a commercial simulator, UVM, a board, or a chip.

## 4. First run — what "working" looks like

```bash
cd ~/asic/protoemu
source env.sh                  # prints "env ready: PDK=... librelane=..."

bash tools/verify_w1w2.sh      # engine suites, then 4 mutants
bash run_rtl_test.sh           # assembles every programs/*.asm, top suite
bash tools/w3_build.sh         # both simulators, Week-3 mutants, synth probes
bash tools/wave.sh uart_tx     # build/waves/uart_tx.icarus.fst + GTKWave
python3 tools/fst_to_vcd.py build/waves/uart_tx.icarus.fst
```

| Command | Pass looks like |
|---|---|
| `verify_w1w2.sh` | suite PASS lines, `MUTANT KILLED` ×4, `ALL_MUTANTS_KILLED` |
| `run_rtl_test.sh` | top suite PASS (host SPI, loader, bridge, translation, CPU port) |
| `w3_build.sh` | both simulators PASS, `ALL_W3_MUTANTS_KILLED`, synth probes report |
| `fst_to_vcd.py` | `... (dropped 59 parameter decls, 59 ids)` |

Times: suites are minutes, mutants a few more, the harden is hours.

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
cd /path/to/proc_emu && source env.sh      # or `nix develop` / `direnv allow`
python3 tools/asm.py programs/my_proto.asm -o build/my_proto
cd verif/engine && make SIM=icarus COCOTB_TEST_MODULES=test_my_new_module
```

Use your own checkout path, not `~/asic/protoemu` — AGENTS.md §6 forbids an
assumption about where the repo lives, and `env.sh` exports `PROTOEMU_REPO`
from its own location. `COCOTB_TEST_MODULES` takes the **module** name (the
`test_*.py` stem), not a test function; narrow with `COCOTB_TEST_FILTER=<name>`.

Keep the new test on `load_and_start` + `CoSim` so all 17 observables are
compared; see `docs/VERIFICATION.md` §11.

## 9. State of this machine (2026-12-13)

Checked, so nobody re-diagnoses it:

- **Windows**: git, Python 3.14, `sigrok-cli` 0.8.0-git on the user `PATH`;
  no iverilog, no GTKWave.
- **WSL Ubuntu 22.04**: `gtkwave`/`fst2vcd` installed; **no iverilog,
  verilator or cocotb**, no `~/asic/protoemu` working copy yet.
- **WSL Kali**: bare.

So the suites cannot run here until §3 of `SETUP_WINDOWS.md` is done; the
decoders already work. On a Linux machine, follow `SETUP_LINUX.md` from §1.
