#!/usr/bin/env bash
# w3_build.sh — one-command Week-3 verification.
#
#   1. assemble every program (including usb_rx_chain)
#   2. generate the SPI-UART bridge manifest and self-test the toolchain
#   3. engine suite (9 tests) on Icarus and Verilator
#   4. chip-top suite (5 tests) on Icarus and Verilator
#   5. mutation checks: the four 2b engine mutants + four W3 mutants
#   6. synthesis probes: engine core and the three-engine top
#
# Usage:
#   bash tools/w3_build.sh
#   bash tools/w3_build.sh --no-synth
#   bash tools/w3_build.sh --no-mutants
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
RUN_SYNTH=1
RUN_MUTANTS=1
for arg in "$@"; do
  case "$arg" in
    --no-synth)   RUN_SYNTH=0 ;;
    --no-mutants) RUN_MUTANTS=0 ;;
    -h|--help)    sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

source "$REPO/env.sh" >/dev/null

# env.sh sets PROTOEMU_REPO from its own location; an inherited value wins,
# else the root computed above is used. No hard-coded absolute path
# (AGENTS.md section 6): a root that does not exist is a named failure.
ROOT=${PROTOEMU_REPO:-$REPO}
if [ ! -d "$ROOT" ]; then
  echo "$(basename "$0"): repo root not found: $ROOT" >&2
  echo "  set PROTOEMU_REPO to the checkout to verify, or unset it to use $REPO" >&2
  exit 1
fi
export PROTOEMU_REPO=$ROOT
cd "$ROOT" || exit 1
bash "$REPO/sync_wsl.sh" >/dev/null || exit 1
mkdir -p build/logs
LOG=build/logs/verify_w3.log
: > "$LOG"
FAILED=0

section() {
  { echo ""
    echo "=================================================================="
    echo " $1"
    echo "=================================================================="
  } | tee -a "$LOG"
  shift
  "$@" 2>&1 | tee -a "$LOG"
  local rc=${PIPESTATUS[0]}
  if [ "$rc" -ne 0 ]; then
    echo "!! section failed (rc=$rc)" | tee -a "$LOG"
    FAILED=1
  fi
}

assemble_all() {
  cd "$ROOT" || return 1
  local p
  for p in uart_tx uart_rx spi_master i2c_master usb_tx usb_rx usb_rx_chain; do
    python3 tools/asm.py "programs/$p.asm" -o "build/$p" || return 1
  done
}

sysgen_demo() {
  cd "$ROOT" || return 1
  python3 tools/sysgen.py systems/spi_uart_bridge.sys \
      -o build/spi_uart_bridge || return 1
  python3 tools/sysgen_selftest.py
}

engine_icarus() {
  bash "$REPO/tools/w1_build.sh"
}

engine_verilator() {
  ( cd "$ROOT/verif/engine" && \
    bash "$REPO/tools/with_lock.sh" verif-engine \
      sh -c 'rm -rf sim_build results.xml && make -B SIM=verilator' )
}

top_icarus() {
  ( cd "$ROOT/verif/top" && \
    bash "$REPO/tools/with_lock.sh" verif-top \
      sh -c 'rm -rf sim_build results.xml && make -B SIM=icarus' )
}

top_verilator() {
  ( cd "$ROOT/verif/top" && \
    bash "$REPO/tools/with_lock.sh" verif-top \
      sh -c 'rm -rf sim_build results.xml && make -B SIM=verilator' )
}

synth_top() {
  cd "$ROOT" || return 1
  local lib="$CIEL_PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_slow_1p08V_125C.lib"
  [ -f "$lib" ] || lib=$(find "$CIEL_PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib" -name '*slow*.lib' 2>/dev/null | head -1 || true)
  # Same rule as tools/w1_build.sh --synth: without the PDK liberty this probe
  # cannot run. It is a named skip, never a silent pass.
  if [ ! -f "$lib" ]; then
    echo "TOP_SYNTH_SKIPPED_NO_PDK"
    return 0
  fi
  yosys -p "read_verilog -DPE_SRAM_BEHAV src/pe_sram_64x32.v src/pe_engine.v src/pe_sync.v src/spi_slave.v src/pe_top.v; synth -top pe_top -flatten; dfflibmap -liberty $lib; abc -liberty $lib; stat -liberty $lib" \
      > build/synth_top.log 2>&1 || { tail -30 build/synth_top.log; return 1; }
  grep -E "Chip area|sequential elements" build/synth_top.log | tail -2
}

step_summary() {
  grep -oE 'TESTS=[0-9]+ PASS=[0-9]+ FAIL=[0-9]+' "$LOG" | tail -1
}

# ------------------------------------------------------------------- build
section "1/6  ASSEMBLE + SYSTEM TOOLCHAIN" assemble_all
section "      SYSTEM MANIFEST + ADMISSION SELF-TEST" sysgen_demo
SYSGEN=$(grep -c 'SYSGEN_SELFTEST_OK' "$LOG")
[ "${SYSGEN:-0}" -ge 1 ] || FAILED=1

section "2/6  ENGINE SUITE (ICARUS, 9 TESTS)" engine_icarus
ENG_I=$(step_summary)

section "3/6  ENGINE SUITE (VERILATOR)" engine_verilator
ENG_V=$(step_summary)

section "4/6  CHIP-TOP SUITE (ICARUS, 5 TESTS)" top_icarus
TOP_I=$(step_summary)

section "5/6  CHIP-TOP SUITE (VERILATOR)" top_verilator
TOP_V=$(step_summary)

if [ "$RUN_MUTANTS" -eq 1 ]; then
  section "6/6a  ENGINE MUTANTS (2b)" bash "$REPO/tools/w2_mutants.sh"
  grep -q 'ALL_MUTANTS_KILLED' "$LOG" || FAILED=1
  section "6/6b  WEEK-3 MUTANTS (chain + top)" bash "$REPO/tools/w3_mutants.sh"
  grep -q 'ALL_W3_MUTANTS_KILLED' "$LOG" || FAILED=1
else
  echo "(mutation checks skipped)" | tee -a "$LOG"
fi

if [ "$RUN_SYNTH" -eq 1 ]; then
  section "6/6c  ENGINE SYNTHESIS PROBE" bash "$REPO/tools/w1_build.sh" --synth
  if grep -q 'SYNTH_PROBE_SKIPPED_NO_PDK' "$LOG"; then
    echo "(synthesis probe skipped: no PDK)" | tee -a "$LOG"
  elif ! grep -q 'SYNTH_PROBE_OK' "$LOG"; then
    FAILED=1
  fi
  section "6/6d  TOP SYNTHESIS PROBE (three flop stores; SRAM is W4)" synth_top
else
  echo "(synthesis probes skipped)" | tee -a "$LOG"
fi

# ----------------------------------------------------------------- verdict
echo ""
echo "=================================================================="
{
echo " WEEK-3 VERDICT"
echo "=================================================================="
echo "  engine (Icarus)    ${ENG_I:-?}"
echo "  engine (Verilator) ${ENG_V:-?}"
echo "  top    (Icarus)    ${TOP_I:-?}"
echo "  top    (Verilator) ${TOP_V:-?}"
if [ "$RUN_MUTANTS" -eq 1 ]; then
  M2=$(sed -n '/ENGINE MUTANTS (2b)/,/WEEK-3 MUTANTS/p' "$LOG" | grep -c 'MUTANT KILLED')
  M3=$(sed -n '/WEEK-3 MUTANTS/,$p' "$LOG" | grep -c 'MUTANT KILLED')
  echo "  mutants            2b: ${M2} killed; W3: ${M3} killed"
fi
SYNTH_SKIP=0
if [ "$RUN_SYNTH" -eq 1 ]; then
  if grep -q 'TOP_SYNTH_SKIPPED_NO_PDK' "$LOG"; then
    SYNTH_SKIP=1
    echo "  top synth          SKIPPED (no PDK)"
  else
    echo "  top synth          $(grep 'Chip area' build/synth_top.log | tail -1 | sed 's/^ *//')"
  fi
fi
echo "  log                $ROOT/$LOG"
if [ "$FAILED" -eq 0 ]; then
  if [ "$SYNTH_SKIP" -eq 1 ]; then
    echo "  RESULT             ALL GREEN (synthesis skipped: no PDK)"
  else
    echo "  RESULT             ALL GREEN"
  fi
else
  echo "  RESULT             FAILURES PRESENT (see log)"
fi
} | tee -a "$LOG"
exit "$FAILED"
