#!/usr/bin/env bash
# Gate-level simulation on the hardened netlist (IHP: unpowered nl netlist).
set -euo pipefail
source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh
export PDK_ROOT="$CIEL_PDK_ROOT"   # GL sim reads PDK files directly

TOP_MODULE=$(./tt/tt_tool.py --pdk "$PDK" --print-top-module)
echo "TOP_MODULE=$TOP_MODULE"
cp "runs/wokwi/final/nl/$TOP_MODULE.nl.v" test/gate_level_netlist.v
cd test
make -B GATES=yes 2>&1 | tail -15
echo GL_TEST_DONE
