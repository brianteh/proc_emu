# Setup and toolchain

> 2026-12-13. What a new collaborator installs to run the suites, the flow and
> the external decoders — and the honest state of this machine. Verification
> architecture (what each suite proves): `docs/VERIFICATION.md`. Map:
> `docs/INDEX.md`.

## 1. The split: Windows and WSL

| Where | What runs |
|---|---|
| **Windows** | git, editor, `sigrok-cli` (decode converted dumps), optional GTKWave/PulseView, Vivado (FPGA bench only) |
| **WSL (bash)** | Icarus/Verilator + cocotb suites, the assembler, golden model, LibreLane harden, GTKWave/fst2vcd |

The repo scripts assume the WSL layout that `env.sh` encodes:

```bash
PDK_ROOT          = ~/ttsetup/pdk              # ihp-sg13cmos5l
CIEL_PDK_ROOT     = ~/ttsetup/pdk/ciel/ihp-sg13/versions/<pinned hash>
LIBRELANE_TAG     = 3.1.0.dev8
venv              = ~/ttsetup/venv             # activated by env.sh
OSS CAD Suite     = ~/tools/oss-cad-suite/bin   # iverilog, verilator, yosys, gtkwave
working copy      = ~/asic/protoemu            # sync_wsl.sh target
```

`sync_wsl.sh` rsyncs `D:\asic_workspace\protocol_emulator_janestreet\ttihp-verilog-template`
into `~/asic/protoemu`, excluding `.git`, `runs/`, `tt/`, `build/`. It uses
`--delete`, so the Windows tree is the source of truth. If you move the repo,
edit the two hard-coded paths in `sync_wsl.sh` and `tools/wave.sh`.

## 2. What you need

| Tool | Used for | Comes from |
|---|---|---|
| Git for Windows | clone/commit | git-scm.com |
| WSL 2 + a distro | everything below | `wsl --install -d Ubuntu` |
| Python 3.10+ | assembler, golden model, cocotb | distro package |
| **OSS CAD Suite** | `iverilog`, `verilator`, `yosys`, `gtkwave` (`fst2vcd`) | YosysHQ `oss-cad-suite-build` release, linux-x64 tarball |
| **cocotb 2.1.0** + pytest | the suites | `test/requirements.txt` |
| **LibreLane + PDK** | harden, GL sim, precheck | `tt/` bootstrap + Docker/podman |
| Docker Desktop *or* podman | the LibreLane container | image `ghcr.io/librelane/librelane:3.1.0.dev8` |
| `sigrok-cli` | external decode (UART/SPI/I²C) | sigrok nightly installer (already on this Windows box) |
| cocotbext-* (optional) | third-party VIP peers | `cocotbext-spi>=0.6.2`, `cocotbext-uart`, `cocotbext-i2c` |
| Vivado (optional) | FPGA bench bitstream only | AMD |

You do **not** need: a commercial simulator, UVM, a board, or a chip. A
protocol-only change needs none of the flow tools.

## 3. One-time setup (WSL)

```bash
# 0. work from the canonical tree on the Windows mount
cd /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template

# 1. base packages
sudo apt update && sudo apt install -y python3 python3-venv python3-pip rsync

# 2. OSS CAD Suite (pick the current linux-x64 nightly)
mkdir -p ~/tools && cd ~/tools
#   download oss-cad-suite-linux-x64-<date>.tgz from
#   https://github.com/YosysHQ/oss-cad-suite-build/releases  then:
tar xzf oss-cad-suite-linux-x64-*.tgz
#   env.sh adds ~/tools/oss-cad-suite/bin to PATH when it exists

# 3. Python environment (the one env.sh activates)
python3 -m venv ~/ttsetup/venv
source ~/ttsetup/venv/bin/activate
pip install -r test/requirements.txt          # cocotb==2.1.0, pytest

# 4. optional: third-party VIP for the external cross-check
pip install "cocotbext-spi>=0.6.2" cocotbext-uart cocotbext-i2c

# 5. create the WSL working copy, then the flow packages
bash sync_wsl.sh                              # -> ~/asic/protoemu
cd ~/asic/protoemu
uv pip install -r tt/requirements.txt librelane==3.1.0.dev8   # uv or pip
```

Then, for every session and after every sync:

```bash
bash sync_wsl.sh          # Windows tree -> ~/asic/protoemu (rsync --delete)
source env.sh             # PDK, venv, OSS CAD Suite PATH, cd to the work copy
```

`env.sh` assumes the WSL working copy already exists; create it once with
`bash sync_wsl.sh` before the first `source`.

## 4. First run — what "working" looks like

| Command | Expected |
|---|---|
| `bash tools/verify_w1w2.sh` | engine suites PASS, then `MUTANT KILLED` for each of the 4 datapath mutants, ending `ALL_MUTANTS_KILLED` |
| `bash run_rtl_test.sh` | assembles every `programs/*.asm`, then the top suite PASS |
| `bash tools/w3_build.sh` | both simulators, Week-3 mutants, synthesis probes |
| `bash tools/wave.sh uart_tx` | `build/waves/uart_tx.icarus.fst`, opens GTKWave |
| `python3 tools/fst_to_vcd.py build/waves/uart_tx.icarus.fst` | a VCD a decoder can read |
| `sigrok-cli -i build/waves/uart_tx.icarus.vcd -I vcd --show` | channel list (run this on Windows, or install sigrok in WSL) |

Times: the two suites are minutes; mutants add a few more; the harden is hours
and only needed when `src/` or `config.json` changes.

## 5. The flow (only when RTL or constraints change)

```bash
bash run_rtl_test.sh        # must be green first
bash run_harden.sh          # LibreLane in Docker; HARDEN_RESUME=1 resumes
bash run_gl_test.sh         # gate level, IHP cell models
bash run_precheck.sh        # KLayout checks, pinned venv
```

`run_sram_harden.sh` runs the same image directly under podman
(`ENGINE=podman`) if Docker Desktop is unstable; `ENGINE=docker` is the
default. The image is `ghcr.io/librelane/librelane:3.1.0.dev8`; pull it once.
`HARDEN_RESUME=1 HARDEN_FROM=<step>` restarts from a named step instead of
repeating PnP.

## 6. Decoding dumps on Windows

`sigrok-cli` is installed at `C:\Program Files\sigrok\sigrok-cli\sigrok-cli.exe`
and on the user `PATH` (new shells). `fst2vcd` lives in WSL
(`apt install gtkwave`) and `tools/fst_to_vcd.py` wraps it. The exact decoder
commands, the three clocks and the parameter-stripping trap are in
`docs/EXTERNAL_CROSSCHECK.md`.

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `iverilog: command not found` | OSS CAD Suite missing, or `env.sh` not sourced; check `~/tools/oss-cad-suite/bin` |
| `ModuleNotFoundError: cocotb` | venv not active; `source ~/ttsetup/venv/bin/activate` |
| `ImportError: cannot import name 'BaseClock'` | cocotb 2.x with old `cocotbext-spi`; use `>=0.6.2` or add the shim |
| `fst2vcd: command not found` | `sudo apt install gtkwave` (or use OSS CAD Suite's copy) |
| `env.sh: .../venv/bin/activate: No such file` | step 3 not done, or venv lives elsewhere — `env.sh` is the single place to change |
| `rsync: No such file or directory` for `~/asic/protoemu` | run `bash sync_wsl.sh` once to create it |
| Hardening hangs at 0 % CPU | Docker Desktop VM wedged; use `tools/run_sram_harden.sh` with `ENGINE=podman` |
| `PDK_ROOT` / `CIEL_PDK_ROOT` mismatch | `run_gl_test.sh` exports the pinned CIEL path; do not override it with the raw `PDK_ROOT` for GL |
| Shell scripts fail with `\r` | the checkout has CRLF; `.gitattributes` sets `eol=lf`, so `git rm --cached -r . && git reset --hard` (clean tree) — or `git config core.autocrlf false` and re-clone |
| `sigrok` decodes nothing from a dump | raw `fst2vcd` output contains `$var parameter`; use `tools/fst_to_vcd.py` |

## 8. Minimal setup for protocol work

To write and test a new protocol you need only: Python, OSS CAD Suite
(`iverilog`), cocotb, and the repo. No PDK, no Docker, no harden.

```bash
bash sync_wsl.sh && source env.sh
python3 tools/asm.py programs/my_proto.asm -o build/my_proto
cd verif/engine && make SIM=icarus COCOTB_TEST_MODULES=test_mine
```

Add the program to `programs/`, keep the test on `load_and_start` + `CoSim`
(so all 17 observables are compared), and see `docs/VERIFICATION.md` §11.

## 9. State of this machine (2026-12-13)

Checked, so nobody re-diagnoses it:

- **Windows**: git, Python 3.14, `sigrok-cli` 0.8.0-git installed and on the
  user `PATH`; no iverilog, no GTKWave.
- **WSL Ubuntu 22.04**: `gtkwave`/`fst2vcd` installed; **no iverilog,
  verilator or cocotb**, and no `~/asic/protoemu` working copy.
- **WSL Kali**: bare.

So the suites cannot run on this machine yet. Steps 2-4 in §3 (OSS CAD Suite,
venv + `requirements.txt`, sync) are the whole gap; the decoders already work.
