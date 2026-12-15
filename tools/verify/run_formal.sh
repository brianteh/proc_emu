#!/usr/bin/env bash
# Run all SymbiYosys formal proofs (k-induction via smtbmc/z3).
#   bash tools/verify/run_formal.sh
# Logs: build/logs/formal/<name>.log (inside the WSL working copy).
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || { echo "formal: missing $HOME/asic/protoemu" >&2; exit 1; }
bash "$REPO/sync_wsl.sh" >/dev/null || true
mkdir -p build/logs/formal

FAIL=0
for NAME in capture fifo config_crc bridge; do
  LOG="build/logs/formal/$NAME.log"
  echo "=== formal: $NAME ==="
  ( cd verif/formal && rm -rf "$NAME" && sby -f "$NAME.sby" ) >"$LOG" 2>&1
  RC=$?
  if [ "$RC" -eq 0 ] && grep -q 'DONE (PASS' "$LOG"; then
    echo "FORMAL PASS $NAME ($(grep -m1 'Elapsed clock time' "$LOG" | sed 's/^.*Elapsed clock time //'))"
  else
    echo "FORMAL FAIL $NAME rc=$RC (see $HOME/asic/protoemu/$LOG)"
    tail -25 "$LOG"
    FAIL=1
  fi
done

if [ "$FAIL" -eq 0 ]; then
  echo "FORMAL_ALL_PASS (4/4 harnesses: capture, fifo, config_crc, bridge)"
else
  echo "FORMAL_FAILURES_PRESENT"
fi
exit "$FAIL"
