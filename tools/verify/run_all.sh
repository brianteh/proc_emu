#!/usr/bin/env bash
# One-command verification entry point for judges.
#
#   bash tools/verify/run_all.sh
#   bash tools/verify/run_all.sh --no-mutants --no-synth
#
# Runs, in order:
#   1. Verilator lint gate
#   2. cocotb engine suite on Icarus + Verilator
#   3. cocotb chip-top suite (incl. SPI modes 0..3 and bridge) on both sims
#   4. rustdv UVM-analog testbench (Icarus VPI, crate pe_rustdv_tb)
#   5. Marlin stress layer (many randomized cases, direct Verilator via Rust)
#   6. SymbiYosys formal proofs (capture/FIFO/config-CRC/bridge)
#   7. mutation suites (unless --no-mutants)
#   8. synthesis probes (unless --no-synth; toolchain/PDK dependent)
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
RUN_MUTANTS=1
RUN_SYNTH=1
for arg in "$@"; do
  case "$arg" in
    --no-mutants) RUN_MUTANTS=0 ;;
    --no-synth)   RUN_SYNTH=0 ;;
    --no-rust)    RUN_RUST=0 ;;
    --no-marlin)  RUN_MARLIN=0 ;;
    --no-formal)  RUN_FORMAL=0 ;;
    -h|--help)    sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
RUN_RUST=${RUN_RUST:-1}
RUN_MARLIN=${RUN_MARLIN:-1}
RUN_FORMAL=${RUN_FORMAL:-1}
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || { echo "verify: missing $HOME/asic/protoemu" >&2; exit 1; }
bash "$REPO/sync_wsl.sh" >/dev/null || true
mkdir -p build/logs
LOG=build/logs/verify_all.log
: > "$LOG"
FAILED=0

section() {
  echo ""
  echo "==================================================================" | tee -a "$LOG"
  echo " $1" | tee -a "$LOG"
  echo "==================================================================" | tee -a "$LOG"
  shift
  "$@" 2>&1 | tee -a "$LOG"
  local rc=${PIPESTATUS[0]}
  if [ "$rc" -ne 0 ]; then
    echo "!! section failed (rc=$rc)" | tee -a "$LOG"
    FAILED=1
  fi
}

section "1/8  VERILATOR LINT" bash "$REPO/tools/verify/run_lint.sh"
section "2/8  COCOTB SUITES (ICARUS + VERILATOR)" bash "$REPO/tools/verify/run_cocotb.sh" all both
if [ "$RUN_RUST" -eq 1 ]; then
  section "3/8  RUSTDV UVM-ANALOG TESTBENCH" bash "$REPO/tools/verify/run_rustdv.sh"
else
  echo "(rustdv testbench skipped)" | tee -a "$LOG"
fi
if [ "$RUN_MARLIN" -eq 1 ]; then
  section "4/8  MARLIN STRESS LAYER" bash "$REPO/tools/verify/run_marlin_stress.sh"
else
  echo "(Marlin stress skipped)" | tee -a "$LOG"
fi
if [ "$RUN_FORMAL" -eq 1 ]; then
  section "5/8  SYMBIYOSYS FORMAL PROOFS" bash "$REPO/tools/verify/run_formal.sh"
else
  echo "(formal proofs skipped)" | tee -a "$LOG"
fi
if [ "$RUN_MUTANTS" -eq 1 ]; then
  section "6/8  MUTATION SUITES" bash "$REPO/tools/verify/run_mutants.sh"
else
  echo "(mutation checks skipped)" | tee -a "$LOG"
fi
top_synth() {
  cd "$HOME/asic/protoemu" || return 1
  local lib="$CIEL_PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_slow_1p08V_125C.lib"
  [ -f "$lib" ] || lib=$(find "$CIEL_PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib" -name '*slow*.lib' | head -1)
  [ -n "$lib" ] || { echo "no PDK liberty library found"; return 1; }
  yosys -p "read_verilog src/pe_engine.v src/pe_sync.v src/spi_slave.v src/pe_top.v; synth -top pe_top -flatten; dfflibmap -liberty $lib; abc -liberty $lib; stat -liberty $lib" \
      > build/synth_top.log 2>&1 || { tail -30 build/synth_top.log; return 1; }
  grep -E "Chip area|sequential elements" build/synth_top.log | tail -2
  echo TOP_SYNTH_PROBE_OK
}

if [ "$RUN_SYNTH" -eq 1 ]; then
  section "7/8  ENGINE SYNTHESIS PROBE" bash "$REPO/tools/w1_build.sh" --synth
  grep -q 'SYNTH_PROBE_OK' "$LOG" || FAILED=1
  section "8/8  TOP SYNTHESIS PROBE" top_synth
  grep -q 'TOP_SYNTH_PROBE_OK' "$LOG" || FAILED=1
else
  echo "(synthesis probes skipped)" | tee -a "$LOG"
fi

echo ""
echo "=================================================================="
echo " VERIFICATION VERDICT"
echo "=================================================================="
grep -E 'VERILATOR_LINT_PASS|COCOTB PASS|RUSTDV_TB_ALL_PASS|REGRESSION: PASS|MARLIN_STRESS_ALL_PASS|HOST_STRESS|SPI_MODE_STRESS|BRIDGE_STRESS|FORMAL_ALL_PASS|ALL_MUTATION_SUITES_PASS|SYNTH_PROBE_OK|test result: ok' "$LOG" | tail -35 || true
echo " full log: $HOME/asic/protoemu/$LOG"
if [ "$FAILED" -eq 0 ]; then
  echo " RESULT: ALL GREEN"
else
  echo " RESULT: FAILURES PRESENT (see log)"
fi
exit "$FAILED"
