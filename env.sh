#!/usr/bin/env bash
# Environment for the Tiny Tapeout IHP CMOS5L flow (WSL or native Linux).
# Source this before any tt_tool.py / make / cocotb command:
#   source env.sh          (from the repo root; every script does this itself)

export PDK_ROOT="$HOME/ttsetup/pdk"
export PDK=ihp-sg13cmos5l
export LIBRELANE_TAG=3.1.0.dev8

# ciel stores the actual PDK files in a versioned directory; this hash matches
# the one pinned by the tt-gds-action precheck (ttihp27a). Point PDK_ROOT here
# for anything that reads the PDK files directly (GL sim, precheck).
export CIEL_PDK_ROOT="$HOME/ttsetup/pdk/ciel/ihp-sg13/versions/e73adb4045731ddec21634146d536380057f6a26"

source "$HOME/ttsetup/venv/bin/activate"

# OSS CAD Suite: iverilog, verilator, yosys, ...
if [ -d "$HOME/tools/oss-cad-suite/bin" ]; then
  export PATH="$HOME/tools/oss-cad-suite/bin:$PATH"
fi

# ... but the venv's cocotb must win the PATH lookup: OSS CAD Suite also ships
# cocotb-config, and its prebuilt libs want a newer glibc than Ubuntu 22.04
# (libgpilog.so: __isoc23_strtoul@GLIBC_2.38 at link time, F67). Re-prepend
# the venv bin after the OSS block so `cocotb-config --makefiles` is the
# venv's, while `verilator`/`iverilog` still come from OSS CAD Suite.
if [ -n "${VIRTUAL_ENV:-}" ]; then
  export PATH="$VIRTUAL_ENV/bin:$PATH"
fi

if [ -d "$HOME/asic/protoemu" ]; then
  cd "$HOME/asic/protoemu"
else
  echo "env: no working copy at $HOME/asic/protoemu" >&2
  echo "env:  Windows -> run sync_wsl.sh;  native Linux -> clone there" >&2
fi
echo "env ready: PDK=$PDK PDK_ROOT=$PDK_ROOT librelane=$LIBRELANE_TAG"
