#!/usr/bin/env bash
# Zero-delay functional gate-level simulation of a hardened tt_um_protoemu
# netlist (IHP sg13cmos5l standard-cell functional models + SRAM behavioral
# models). Default: the signed-off 3-engine SRAM netlist sram_g38. Timing proof
# is separate routed-SPEF STA; post-layout SDF simulation is descoped (F48).
#
# Usage:
#   bash run_gl_test.sh [path/to/tt_um_protoemu.nl.v]
#   NETLIST=path/to/netlist.nl.v bash run_gl_test.sh
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$REPO/env.sh"
export PDK_ROOT="$CIEL_PDK_ROOT"

TOP_MODULE="${TOP_MODULE:-tt_um_protoemu}"
NETLIST_IN="${1:-${NETLIST:-$REPO/runs/sram_g38/final/nl/$TOP_MODULE.nl.v}}"
if [ ! -f "$NETLIST_IN" ]; then
  echo "run_gl_test.sh: netlist not found: $NETLIST_IN" >&2
  exit 1
fi
NETLIST_ABS=$(cd "$(dirname "$NETLIST_IN")" && pwd)/$(basename "$NETLIST_IN")

echo "TOP_MODULE=$TOP_MODULE"
echo "NETLIST=$NETLIST_ABS"
sha256sum "$NETLIST_ABS" | tee "$REPO/verif/top/gate_level_netlist.sha256"
cp "$NETLIST_ABS" "$REPO/verif/top/gate_level_netlist.v"

cd "$REPO/verif/top"
make -B GATES=yes SIM=icarus
echo GL_TEST_DONE
