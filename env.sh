#!/usr/bin/env bash
# Environment for the Tiny Tapeout IHP CMOS5L flow (WSL kali-linux).
# Source this before any tt_tool.py / make / cocotb command:
#   source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh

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

cd "$HOME/asic/protoemu"
echo "env ready: PDK=$PDK PDK_ROOT=$PDK_ROOT librelane=$LIBRELANE_TAG"
