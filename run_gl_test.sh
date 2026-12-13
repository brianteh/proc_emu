#!/usr/bin/env bash
# Gate-level simulation of the hardened tt_um_protoemu netlist.
# Copies runs/wokwi/final/nl/<top>.nl.v into verif/top and runs the top suite
# against the IHP CMOS5L standard-cell models.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$REPO/env.sh"
export PDK_ROOT="$CIEL_PDK_ROOT"

TOP_MODULE=$(./tt/tt_tool.py --pdk "$PDK" --print-top-module)
echo "TOP_MODULE=$TOP_MODULE"
cp "runs/wokwi/final/nl/$TOP_MODULE.nl.v" verif/top/gate_level_netlist.v

cd verif/top
make -B GATES=yes SIM=icarus 2>&1 | tail -18
echo GL_TEST_DONE
