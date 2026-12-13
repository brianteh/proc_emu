#!/usr/bin/env bash
# Stop the harden when detailed routing is not converging.
#
# Policy (2026-12-13): give DRT its first optimisation passes, but do not let it
# grind 64 of them on a layout that is not improving.  When pass HALT_PASS ends,
# compare its violation count with pass 0:
#
#   count(pass) <= FRAC * count(0)   -> converging, let the flow run on
#   otherwise                        -> stop the flow and say so, so the next
#                                       fallback (narrower macro) can be tried
#
# The counts come from the router's own per-pass reports (tools/drt_counts.py),
# not from the step log, which is block-buffered and can lag by an hour.
#
# usage: tools/drt_watchdog.sh <run_dir> <flow_log> [halt_pass] [frac]
# exit:  0 continuing / 3 halted on the gate / 4 the flow ended first
set -uo pipefail
RUN=${1:?usage: drt_watchdog.sh <run_dir> <flow_log> [halt_pass] [frac]}
LOG=${2:?usage: drt_watchdog.sh <run_dir> <flow_log> [halt_pass] [frac]}
HALT_PASS=${3:-10}
FRAC=${4:-0.5}
HERE=$(cd "$(dirname "$0")" && pwd)
VERDICT="$RUN/drt_gate.txt"
IMG=ghcr.io/librelane/librelane:3.1.0.dev8

say() { echo "$(date -u +%H:%M:%S) $*" | tee -a "$VERDICT"; }

halt() {
  say "GATE: $1"
  for c in $(docker ps -q --filter "ancestor=$IMG" 2>/dev/null); do
    docker kill "$c" >/dev/null 2>&1
  done
  pkill -f "librelane" >/dev/null 2>&1
  say "GATE: flow stopped at pass $HALT_PASS"
  exit 3
}

say "watching $RUN: halt after pass $HALT_PASS unless count <= ${FRAC} x count(0)"

while :; do
  sleep 60
  C=$(python3 "$HERE/drt_counts.py" "$RUN" 2>/dev/null)
  if [ -n "$C" ]; then
    N=$(echo "$C" | wc -w)
    say "passes so far ($N): $C"
    if [ "$N" -gt "$HALT_PASS" ]; then
      C0=$(echo "$C" | cut -d' ' -f1)
      CN=$(echo "$C" | cut -d' ' -f$((HALT_PASS + 1)))
      LIMIT=$(python3 -c "print(int($FRAC * $C0))")
      if [ "$CN" -gt "$LIMIT" ]; then
        halt "pass $HALT_PASS = $CN violations, above the $LIMIT line ($FRAC x pass 0 = $C0)"
      fi
      say "GATE PASSED: pass $HALT_PASS = $CN <= $LIMIT ($FRAC x pass 0 = $C0); flow continues"
      exit 0
    fi
  fi
  # The flow is gone (finished, crashed, or its container died): stop watching.
  if ! grep -q "EXIT=" "$LOG" 2>/dev/null && [ -z "$(docker ps -q --filter "ancestor=$IMG" 2>/dev/null)" ]; then
    say "flow is no longer running; watchdog exits"
    exit 4
  fi
done
