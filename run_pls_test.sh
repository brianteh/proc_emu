#!/usr/bin/env bash
# OPTIONAL, EXPERIMENTAL — not part of the sign-off chain.
#
# Timing is signed off by STA at three corners, and the competition asks for a
# clean TT flow + precheck plus the (strongly recommended) gate-level sim. The
# SDF run below is a spot check that only covers the vectors it executes, so it
# adds nothing over STA for this design (single clock, one async reset,
# synchronised CDC).
#
# What was measured before descoping: `-gspecify` compiles an 118 MB sim.vvp for
# the 51 k-cell netlist, and a single 16.7 us test (register ID) had still not
# finished after 18 minutes with wave dumping off; an SDF annotation of the
# 25 MB slow-corner file on this netlist is the dominant cost. No test has been
# completed end to end, so treat this script as plumbing, not evidence.
#
# Post-layout timing simulation: the same top suite, run against the hardened
# netlist with the layout's SDF back-annotated, so every cell and net carries
# its extracted delay and the library's specify checks are active.
#
#   bash run_pls_test.sh                     # slow corner, all five tests
#   PLS_CORNER=nom_fast_1p32V_m40C bash run_pls_test.sh
#   PLS_TEST=test_top.test_top_id_and_registers bash run_pls_test.sh   # one test
#
# This is a spot check, not a sign-off gate: STA at three corners remains the
# timing sign-off, and an SDF run only covers the vectors it executes.
set -euo pipefail
source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh
export PDK_ROOT="$CIEL_PDK_ROOT"

TOP_MODULE=$(./tt/tt_tool.py --pdk "$PDK" --print-top-module)
CORNER="${PLS_CORNER:-nom_slow_1p08V_125C}"
SDF="$PWD/runs/wokwi/final/sdf/$CORNER/${TOP_MODULE}__${CORNER}.sdf"

echo "TOP_MODULE=$TOP_MODULE"
echo "CORNER=$CORNER"
if [ ! -f "$SDF" ]; then
  echo "missing SDF: $SDF" >&2
  echo "available:" >&2
  ls "$PWD"/runs/wokwi/final/sdf/*/*.sdf >&2
  exit 2
fi

cp "runs/wokwi/final/nl/$TOP_MODULE.nl.v" verif/top/gate_level_netlist.v

# tb_top.v includes this file when compiled with -DSDF_ANNOTATE. Writing the
# call out here keeps all path quoting in one place (no -D string escaping).
cat > verif/top/sdf_annotate.vh <<EOF
initial begin
  \$sdf_annotate("$SDF", dut, , "sdf_annotate.log", "TYPICAL");
end
EOF

cd verif/top
rm -rf sim_build/pls results.xml
make -B GATES=yes SDF_ANNOTATE=yes SIM=icarus \
  ${PLS_TEST:+COCOTB_TEST_FILTER=$PLS_TEST} 2>&1 | tail -25
echo PLS_TEST_DONE
