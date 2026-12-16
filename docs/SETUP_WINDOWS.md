# Setup — Windows (no Linux or macOS machine)

> **Status:** current guide (2026-12-13). For Windows 10/11. The flow and the
> simulators are Linux tools, so they run in **WSL 2**; Windows is used for
> editing, decoding dumps and Vivado. Everything ends in the same layout as
> the other platforms — see `docs/SETUP.md` for the shared parts and
> `docs/SETUP_LINUX.md` if you have a Linux box. Verification architecture:
> `docs/VERIFICATION.md`.

## 0. Check the basics

```powershell
wsl --status            # WSL 2, default version 2
wsl -l -v               # installed distros and their state
```

Virtualisation must be enabled in the firmware (Task Manager → Performance →
Virtualisation: **Enabled**). If `wsl --status` reports version 1, run
`wsl --set-default-version 2` before installing anything.

## 1. WSL 2 and a distro

```powershell
wsl --install -d Ubuntu-22.04
# reboot if prompted, then set a UNIX username/password
wsl -d Ubuntu-22.04
```

Ubuntu 22.04 is what the workspace was validated on. Debian 12 and Ubuntu
24.04 work the same way. Do not install the flow in a Windows path.

## 2. Base packages inside WSL

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip rsync build-essential
```

## 3. OSS CAD Suite (simulators and waveform tools)

```bash
mkdir -p ~/tools && cd ~/tools
# take the current linux-x64 nightly tarball from
# https://github.com/YosysHQ/oss-cad-suite-build/releases
tar xzf oss-cad-suite-linux-x64-*.tgz
ls ~/tools/oss-cad-suite/bin | head     # iverilog, verilator, yosys, gtkwave
```

`env.sh` prepends that `bin` to `PATH` when it exists, so no shell profile edit
is needed.

## 4. Python environment

```bash
python3 -m venv ~/ttsetup/venv
source ~/ttsetup/venv/bin/activate
cd /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template
pip install -r verif/requirements.txt         # cocotb==2.1.0, pytest
pip install "cocotbext-spi>=0.6.2" cocotbext-uart cocotbext-i2c   # optional

# Rust toolchain for the Rust layers (run_rustdv.sh, run_marlin_stress.sh):
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
# SymbiYosys (`sby`), z3, bitwuzla, yosys come with OSS CAD Suite above.
```

## 5. The repo: Windows tree, WSL working copy

Two locations, by design:

| Location | Role |
|---|---|
| `D:\...\ttihp-verilog-template` | canonical Git checkout, edited on Windows |
| `~/asic/protoemu` (inside WSL) | working copy where every script runs (`ext4`, fast) |

```bash
cd /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template
bash sync_wsl.sh          # rsync --delete -> ~/asic/protoemu (excludes .git, runs/, tt/, build/)
source env.sh             # PDK vars, venv, OSS PATH, cd to ~/asic/protoemu
```

Re-run `sync_wsl.sh` after every Windows-side edit. It deletes files that are
gone from the Windows tree, so never edit only in WSL and sync back.

Line endings: `.gitattributes` pins `eol=lf`, so a fresh clone checks out
scripts with LF and they run in WSL unchanged. If an older clone still has
CRLF, `git rm --cached -r . && git reset --hard` with a clean tree.

## 6. Hardening container (Docker Desktop or podman)

The RTL suites need nothing here; the GDS flow does.

**Docker Desktop (default for `run_harden.sh`)**

1. Install Docker Desktop with the **WSL 2 backend**.
2. Settings → Resources → WSL integration → enable for `Ubuntu-22.04`.
3. In WSL: `docker run --rm hello-world`, then pull the image once:
   `docker pull ghcr.io/librelane/librelane:3.1.0.dev8`.

**Podman (fallback, no VM)**

```bash
sudo apt install -y podman
cd ~/asic/protoemu
ENGINE=podman bash tools/run_sram_harden.sh my_tag
```

The Docker Desktop VM has wedged mid-flow on this project (seven times, memory
and disk ruled out); the podman path exists for that reason and runs the same
image on the WSL 2 kernel.

## 7. Windows-side tools

| Tool | Why | Notes |
|---|---|---|
| **sigrok-cli** | decode converted dumps | installer from sigrok.org; on `PATH` in new shells |
| GTKWave (optional) | eyeball FSTs on Windows | WSL already has `gtkwave`/`fst2vcd`; Windows copy is convenience |
| **Vivado** | FPGA bench bitstream only | the ASIC flow does not use it |
| Zadig | WinUSB for a real logic analyser | not needed for dump decoding |

Do **not** try to pass USB devices into WSL for this project. Decode on
Windows (sigrok) and keep the analyser on the Windows side; WSL only produces
the VCD (`tools/fst_to_vcd.py`).

## 8. First run

```bash
cd ~/asic/protoemu
bash tools/verify/run_all.sh   # all layers; needs OSS CAD Suite + venv (+ Rust for that layer)
PATH="$HOME/.cargo/bin:$PATH" bash tools/verify/run_rustdv.sh
PATH="$HOME/.cargo/bin:$PATH" bash tools/verify/run_marlin_stress.sh
bash tools/verify/run_cocotb.sh all both
bash tools/wave.sh uart_tx     # FST + GTKWave
python3 tools/fst_to_vcd.py build/waves/uart_tx.icarus.fst
```

Then on Windows:

```powershell
sigrok-cli -i <path>\uart_tx.icarus.vcd -I vcd --show
```

Expected outcomes and the decoder commands are in `docs/SETUP.md` §4 and
`docs/EXTERNAL_CROSSCHECK.md`.

## 9. Traps specific to this host

| Symptom | Cause / fix |
|---|---|
| Every command is slow | working inside `/mnt/c` or `/mnt/d`; run from `~/asic/protoemu` (the 9p mount is ~10× slower) |
| Scripts fail with `\r` | CRLF checkout; see §5 |
| Docker VM wedges (`unexpected EOF`) | use `ENGINE=podman`, or `wsl --shutdown` and restart Docker Desktop |
| WSL eats all RAM during the harden | `%UserProfile%\.wslconfig` → `[wsl2] memory=12GB, swap=2GB`, then `wsl --shutdown` |
| `git` reports dubious ownership | the WSL user differs from the Windows owner; clone inside WSL or `git config --global --add safe.directory /mnt/d/...` |
| Vivado cannot see the build outputs | they live in WSL (`runs/`); copy the bitstream/XSA out, or run the FPGA build on Windows from `fpga/` |
| Antivirus scans the WSL virtual disk | exclude `%LocalAppData%\Packages\...\LocalState\ext4.vhdx` for speed |

## 10. Verify

- `wsl -l -v` → version 2
- `which iverilog verilator` → under `~/tools/oss-cad-suite/bin`
- `source env.sh` → prints `env ready: ...` and lands in `~/asic/protoemu`
- `bash tools/verify/run_all.sh --no-synth` → `RESULT: ALL GREEN`
- `which sby cargo` → OSS CAD Suite `sby` and `~/.cargo/bin/cargo`
- `docker run --rm hello-world` (if hardening)
