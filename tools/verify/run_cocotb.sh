#!/usr/bin/env bash
# Assemble all programs and run the cocotb suites on Icarus and/or Verilator.
#   bash tools/verify/run_cocotb.sh                 # engine+top, both sims
#   bash tools/verify/run_cocotb.sh engine icarus
#   bash tools/verify/run_cocotb.sh top verilator
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || { echo "cocotb: missing $HOME/asic/protoemu" >&2; exit 1; }
bash "$REPO/sync_wsl.sh" >/dev/null || true
mkdir -p build/logs

WHICH=${1:-all}
SIMARG=${2:-both}
if [ "$SIMARG" = "both" ]; then
  SIMS="icarus verilator"
else
  SIMS="$SIMARG"
fi

echo "=== assembling programs ==="
for p in programs/*.asm; do
  python3 tools/asm.py "$p" -o "build/$(basename "$p" .asm)" >/dev/null || exit 1
done
echo "programs assembled: $(ls build/*.bin | wc -l)"

run_suite() {
  local layer="$1" sim="$2"
  local dir="verif/$layer"
  local log="build/logs/cocotb_${layer}_${sim}.log"
  echo "=== cocotb $layer ($sim) ==="
  ( cd "$dir" && rm -rf sim_build results.xml && make -B SIM="$sim" ) >"$log" 2>&1
  local rc=$?
  local summary
  summary=$(grep -oE 'TESTS=[0-9]+ PASS=[0-9]+ FAIL=[0-9]+ SKIP=[0-9]+' "$log" | tail -1)
  if [ "$rc" -eq 0 ] && echo "$summary" | grep -q 'FAIL=0'; then
    echo "COCOTB PASS $layer/$sim $summary"
  else
    echo "COCOTB FAIL $layer/$sim rc=$rc ${summary:-no-summary} (see $HOME/asic/protoemu/$log)"
    tail -25 "$log"
    return 1
  fi
}

FAIL=0
for sim in $SIMS; do
  if [ "$WHICH" = "engine" ] || [ "$WHICH" = "all" ]; then
    run_suite engine "$sim" || FAIL=1
  fi
  if [ "$WHICH" = "top" ] || [ "$WHICH" = "all" ]; then
    run_suite top "$sim" || FAIL=1
  fi
done
exit "$FAIL"
