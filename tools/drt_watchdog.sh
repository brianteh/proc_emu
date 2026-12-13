#!/usr/bin/env bash
# Stop the harden when detailed routing STOPS IMPROVING.
#
# Policy (2026-12-13, revised): a fixed pass number is the wrong gate -- this
# design went 16,197 -> 15,177 -> 5,507 over three passes, so "halved by pass
# 10" would have passed a layout that was still collapsing.  The gate now
# watches the trend and acts only when the router has stopped making progress:
#
#   passes >= LOOKBACK and count(latest) >= count(latest - LOOKBACK)
#       -> not declining: stop and say so
#
# Anything still falling, at any pass number, is left alone (up to
# DRT_OPT_ITERS = 64).  Counts come from the router's own per-pass reports
# (DRT_SAVE_DRC_REPORT_ITERS=1), never from the block-buffered step log.
#
# usage: tools/drt_watchdog.sh <run_dir> <flow_log> [lookback]
# exit:  0 the flow finished or routing reached zero / 3 halted / 4 not running
set -uo pipefail
RUN=${1:?usage: drt_watchdog.sh <run_dir> <flow_log> [lookback]}
LOG=${2:?usage: drt_watchdog.sh <run_dir> <flow_log> [lookback]}
LOOKBACK=${3:-5}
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
  say "GATE: flow stopped -- routing is not declining"
  exit 3
}

say "watching $RUN: stop only if the count has not fallen over $LOOKBACK passes"

while :; do
  sleep 60
  C=$(python3 "$HERE/drt_counts.py" "$RUN" 2>/dev/null)
  N=$(echo "${C:-}" | wc -w)
  if [ "$N" -gt 0 ]; then
    say "passes so far ($N): $C"
    LAST=$(echo "$C" | awk '{print $NF}')
    [ "$LAST" -eq 0 ] && { say "routing reached 0 violations; watchdog exits"; exit 0; }
    if [ "$N" -gt "$LOOKBACK" ]; then
      PREV=$(echo "$C" | awk -v k="$LOOKBACK" '{print $(NF-k)}')
      if [ "$LAST" -ge "$PREV" ]; then
        halt "pass $((N-1)) = $LAST violations, pass $((N-1-LOOKBACK)) = $PREV: no decline over $LOOKBACK passes"
      fi
      say "declining: $PREV -> $LAST over $LOOKBACK passes; flow continues"
    fi
  fi
  # The flow is gone (finished, crashed, or its container died): stop watching.
  if ! grep -q "EXIT=" "$LOG" 2>/dev/null && [ -z "$(docker ps -q --filter "ancestor=$IMG" 2>/dev/null)" ]; then
    say "flow is no longer running; watchdog exits"
    exit 4
  fi
done
