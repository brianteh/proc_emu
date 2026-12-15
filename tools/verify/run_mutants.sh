#!/usr/bin/env bash
# Run every mutation script (planted RTL defects must turn a suite red).
#   bash tools/verify/run_mutants.sh
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || { echo "mutants: missing $HOME/asic/protoemu" >&2; exit 1; }
bash "$REPO/sync_wsl.sh" >/dev/null || true
mkdir -p build/logs/mutants
FAIL=0
TOTAL=0

for SCRIPT in w2_mutants.sh w3_mutants.sh crc32_mutants.sh stuff_thr_mutants.sh misc_mutants.sh capture_mutants.sh; do
  DEST="tools/$SCRIPT"
  # Scripts edit the synced copy and restore from .orig in a trap; each run
  # starts from a fresh sync so a failed mutant cannot leak into the next.
  bash "$REPO/sync_wsl.sh" >/dev/null || true
  LOG="build/logs/mutants/${SCRIPT%.sh}.log"
  echo "=== mutants: $SCRIPT ==="
  bash "$REPO/$DEST" >"$LOG" 2>&1
  RC=$?
  KILLED=$(grep -c 'MUTANT KILLED' "$LOG" || true)
  TOTAL=$((TOTAL + KILLED))
  if [ "$RC" -eq 0 ] && [ "$KILLED" -ge 1 ] && ! grep -q 'MUTANT SURVIVED' "$LOG"; then
    echo "MUTANTS PASS $SCRIPT ($KILLED killed)"
  else
    echo "MUTANTS FAIL $SCRIPT rc=$RC killed=$KILLED (see $HOME/asic/protoemu/$LOG)"
    tail -20 "$LOG"
    FAIL=1
  fi
done

if [ "$FAIL" -eq 0 ]; then
  echo "ALL_MUTATION_SUITES_PASS ($TOTAL mutants killed across 6 scripts)"
else
  echo "MUTATION_FAILURES_PRESENT"
fi
exit "$FAIL"
