#!/usr/bin/env bash
# Stop the harden when detailed routing STOPS IMPROVING.
#
# Policy: a fixed pass number is the wrong gate -- this design read
# 16,197 -> 15,177 -> 5,507 over three passes, so "halved by pass 10" would
# have judged a layout that was still collapsing.  The gate watches the trend:
#
#   passes > LOOKBACK and count(latest) >= count(latest - LOOKBACK)
#       -> not declining: stop and say so
#
# Liveness is checked with pgrep on the flow process, NOT by querying the
# Docker API every minute: the daemon was already dying mid-run six times, and
# the last thing in its log before each death was a stream of API calls from
# this watchdog.  A watchdog that only speaks to Docker when it has to kill
# something cannot be the thing that kills it.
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
ENGINE=${ENGINE:-docker}

say() { echo "$(date -u +%H:%M:%S) $*" | tee -a "$VERDICT"; }

flow_alive() {
  pgrep -f 'librelane' > /dev/null 2>&1
}

halt() {
  say "GATE: $1"
  say "GATE: flow stopped -- routing is not declining"
  for c in $($ENGINE ps -q --filter "ancestor=$IMG" 2>/dev/null); do
    $ENGINE kill "$c" >/dev/null 2>&1
  done
  pkill -f "librelane" >/dev/null 2>&1
  exit 3
}

say "watching $RUN: stop only if the count has not fallen over $LOOKBACK passes"

while :; do
  sleep 60
  C=$(python3 "$HERE/drt_counts.py" "$RUN" 2>/dev/null)
  N=$(echo "${C:-}" | wc -w)
  if [ "$N" -gt 0 ]; then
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
  if ! flow_alive; then
    say "the flow process is gone; watchdog exits"
    exit 4
  fi
done
