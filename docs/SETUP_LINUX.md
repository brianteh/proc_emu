# Setup — Linux only

> **Status:** current guide (2026-12-13). Native Linux, no Windows and no WSL.
> Everything runs in one directory: **`~/asic/protoemu`**. Shared facts (tool
> matrix, first run, troubleshooting): `docs/SETUP.md`. Windows:
> `docs/SETUP_WINDOWS.md`. Verification architecture: `docs/VERIFICATION.md`.

Tested shape: Ubuntu 22.04/Debian 12, Fedora 38+, Arch. Any modern glibc
distro should work; the one hard requirement is the clone path below.

## 1. Packages

```bash
# Debian / Ubuntu
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip rsync build-essential

# Fedora
sudo dnf install -y git python3 python3-pip rsync gcc make

# Arch
sudo pacman -S --needed git python python-pip rsync base-devel
```

## 2. Clone to the one path everything assumes

```bash
mkdir -p ~/asic
git clone https://github.com/brianteh/proc_emu.git ~/asic/protoemu
cd ~/asic/protoemu
```

(Use the SSH URL if you have a private fork; the public one clones without
credentials.)

`env.sh` and every script `cd "$HOME/asic/protoemu"`. If you must clone
elsewhere, change that one line in `env.sh` — but the tool scripts
(`tools/wave.sh`, `tools/verify_w1w2.sh`, `tools/w3_build.sh`, …) also assume
`$HOME/asic/protoemu`, so the default is the path of least resistance.

You do **not** need a Windows mirror. `sync_wsl.sh` detects the missing
`/mnt/d` source and exits 0; the clone is the working copy. If you keep a
Windows checkout as well, point it explicitly:
`PROTOEMU_SRC=/mnt/d/... bash sync_wsl.sh`.

## 3. Simulators and waveform tools

**Recommended: OSS CAD Suite** (known-good versions of `iverilog`, `verilator`,
`yosys`, `gtkwave`/`fst2vcd`):

```bash
mkdir -p ~/tools && cd ~/tools
# current linux-x64 nightly from
# https://github.com/YosysHQ/oss-cad-suite-build/releases
tar xzf oss-cad-suite-linux-x64-*.tgz
ls ~/tools/oss-cad-suite/bin | head
```

`env.sh` adds `~/tools/oss-cad-suite/bin` to `PATH` when present.

Distro packages (`sudo apt install iverilog verilator gtkwave yosys`) work for
the RTL suites but drift in version and occasionally in `always @*`
sensitivity, which matters here — the suites run on **both** simulators. In
particular, **cocotb 2.1 refuses Verilator older than 5.036**, and Ubuntu
22.04 ships 4.038, so the distro package is enough for `SIM=icarus` only. Use
OSS CAD Suite for `SIM=verilator`.

## 4. Python environment

```bash
python3 -m venv ~/ttsetup/venv
source ~/ttsetup/venv/bin/activate
cd ~/asic/protoemu
pip install -r verif/requirements.txt         # cocotb==2.1.0, pytest
pip install "cocotbext-spi>=0.6.2" cocotbext-uart cocotbext-i2c   # optional

# Rust toolchain for the Rust layers (run_rustdv.sh, run_marlin_stress.sh):
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
# SymbiYosys (`sby`), z3, bitwuzla, yosys come with OSS CAD Suite above.
```

`env.sh` activates `~/ttsetup/venv`; if it lives elsewhere, edit that line too.

## 5. PDK and LibreLane (only for the GDS flow)

```bash
cd ~/asic/protoemu
source ~/ttsetup/venv/bin/activate
pip install -r verif/requirements.txt librelane==3.1.0.dev8   # uv works too
# (verif/requirements.txt covers cocotb/pytest; `tt/` itself is fetched by the
#  Tiny Tapeout actions/runner, not committed in this repository)
```

`env.sh` exports `PDK_ROOT=~/ttsetup/pdk`, `PDK=ihp-sg13cmos5l`, and a pinned
`CIEL_PDK_ROOT`. The PDK is fetched on the first tool invocation; expect a
couple of GB.

## 6. Container runtime for the harden

```bash
# Docker
sudo usermod -aG docker "$USER"     # then log out and back in
docker run --rm hello-world
docker pull ghcr.io/librelane/librelane:3.1.0.dev8

# or rootless podman, no daemon
sudo apt install -y podman
```

`run_harden.sh` uses LibreLane's `--dockerized` path (Docker). With podman,
use the direct-run wrapper:

```bash
cd ~/asic/protoemu
ENGINE=podman bash tools/run_sram_harden.sh my_tag
```

## 7. Externals: decode and waveforms

```bash
# decoders + GUI from the distro (or use the sigrok AppImage)
sudo apt install -y sigrok-cli gtkwave
sigrok-cli -L | grep -E '^(uart|spi|i2c)'     # sanity check

# FST -> VCD for sigrok
python3 tools/fst_to_vcd.py build/waves/uart_tx.icarus.fst
sigrok-cli -i build/waves/uart_tx.icarus.vcd -I vcd --show
```

A real logic analyser needs the sigrok udev rules (the distro package installs
them); cheap FX2 analyzers also need the vendor driver replaced — see the
sigrok wiki. Dump decoding needs none of that.

## 8. First run

```bash
cd ~/asic/protoemu
source env.sh                 # prints "env ready: ..."
bash tools/verify/run_all.sh  # all layers
PATH="$HOME/.cargo/bin:$PATH" bash tools/verify/run_rustdv.sh
PATH="$HOME/.cargo/bin:$PATH" bash tools/verify/run_marlin_stress.sh
bash tools/verify/run_cocotb.sh all both
bash tools/wave.sh uart_tx    # FST + GTKWave
```

Expected outputs and what each suite proves: `docs/SETUP.md` §4 and
`docs/VERIFICATION.md`. The harden (`run_harden.sh`) is hours and only needed
when `src/` or `src/config.json` changes.

## 9. Traps specific to Linux

| Symptom | Cause / fix |
|---|---|
| `env.sh: .../venv/bin/activate: No such file` | venv not created, or `HOME` differs from the one used at setup (sudo, containers) |
| `cd: /home/u/asic/protoemu: No such file` | cloned elsewhere; clone to that path or edit `env.sh` |
| `iverilog` behaves differently than CI | distro version; use OSS CAD Suite |
| GTKWave will not open a window | Wayland session; `GDK_BACKEND=x11 gtkwave file.fst` |
| `docker: permission denied` | `usermod -aG docker` needs a fresh login (or `newgrp docker`) |
| `Permission denied` on scripts | `bash script.sh` does not need the bit; if you call `./script.sh`, `chmod +x` |
| Out of disk during the harden | `runs/` and the PDK are GB-scale; keep >10 GB free |
| `/tmp` too small for gate-level sim | the SDF/GL build is large; set `TMPDIR` to a real disk |
| Analysis of a dump decodes nothing | raw `fst2vcd` output has `$var parameter`; use `tools/fst_to_vcd.py` |

## 10. Verify

- `which iverilog verilator` → OSS CAD Suite paths
- `source env.sh` → `env ready:` and `pwd` = `~/asic/protoemu`
- `bash tools/verify/run_all.sh --no-synth` → `RESULT: ALL GREEN`
- `which sby cargo` → OSS CAD Suite `sby` and `~/.cargo/bin/cargo`
- `docker run --rm hello-world` (or `podman run --rm hello-world`) if hardening
- `sigrok-cli -L | grep uart` if you will decode dumps
