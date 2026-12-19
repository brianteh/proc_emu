#!/usr/bin/env bash
# Verilator lint gate for the synthesizable RTL (behavioural SRAM model).
#
# Runs `verilator --lint-only -Wall` over the complete chip top and fails on
# any error or on the dangerous structural/width warnings.  The remaining
# style/unused notices are reported as a summary so regressions are visible.
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || { echo "lint: missing $HOME/asic/protoemu" >&2; exit 1; }
bash "$REPO/sync_wsl.sh" >/dev/null || true
mkdir -p build/logs

LOG="build/logs/verilator_lint.log"
verilator --lint-only -Wall -Wno-fatal -Wno-TIMESCALEMOD -Wno-DECLFILENAME \
  -DPE_SRAM_BEHAV --top-module tt_um_protoemu \
  src/project.v src/pe_top.v src/pe_engine.v src/pe_sram_256x32.v \
  src/pe_sync.v src/spi_slave.v >"$LOG" 2>&1
RC=$?

echo "=== Verilator lint ($(verilator --version)) ==="
if [ -s "$LOG" ]; then
  echo "-- warning classes --"
  grep -oE '%Warning-[A-Z0-9_]+' "$LOG" | sort | uniq -c | sort -nr
  echo "-- errors --"
  grep -E '^%Error' "$LOG" || true
else
  echo "no warnings"
fi

if grep -qE '^%Error|%Warning-(WIDTH|WIDTHEXPAND|WIDTHTRUNC|LATCH|MULTIDRIVEN|UNOPTFLAT|CASEINCOMPLETE)' "$LOG"; then
  echo "VERILATOR_LINT_FAIL (error or width/latch/loop class present; see $LOG)"
  exit 1
fi
if [ "$RC" -ne 0 ]; then
  echo "VERILATOR_LINT_FAIL (verilator rc=$RC; see $LOG)"
  exit "$RC"
fi
echo "VERILATOR_LINT_PASS"
